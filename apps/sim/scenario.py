"""Scenarios: YAML files in scenarios/ (FMS-DEV-05), each a whole simulated world: a floor (its walls, route
graph and stations), robot models with how they move and use energy, the robots and where they start, and
a script of what happens when: orders, instant actions, faults and obstacles.

    name: smoke
    description: Two robots cross the floor; one bumps something.
    seed: 1                  # default seed; a run may give another
    duration_s: 120          # simulated seconds
    speed: 10                # default speed for live runs (times real time)
    site: Sim smoke
    floor:
      name: Ground
      level: 0
      map: {width_m: 20, height_m: 10, resolution_m: 0.1, walls: [[10, 0, 10, 6]]}
      nodes: {A: [1, 1], B: [19, 1], C: [1, 8], D: [19, 8]}
      edges: [[A, C, 1.5], [C, D, 1.5, {max_speed: 1.0}], [D, B, 1.5]]
      stations: [{name: Pharmacy, node: A, kind: pickup}]
    robot_models:
      - name: Sim tug
        footprint_length_m: 1.0
        footprint_width_m: 0.6
        max_speed_mps: 1.2
        min_run_width_m: 0.9
        battery: {capacity_wh: 1200, idle_w: 25, drive_w: 180, lamp_w: 0, charge_w: 600}
    robots:
      - {serial: SIM01, model: Sim tug, node: A, battery_pct: 90}
      - {count: 5, serial: 'SIM{:02d}', first: 2, model: Sim tug, nodes: [B, C, D, A, B]}
    script:
      - {at: 5, robot: SIM01, order: [A, C, D, B], actions: {B: [{type: drop}]}}
      - {at: 30, robot: SIM02, fault: bumper, duration_s: 10}
      - {at: 40, obstacle: {name: trolley, x: 7, y: 8, radius: 0.4}, until: 200}
      - {at: 50, robot: SIM01, instant: startIrradiation, params: {duration_s: 60}}
    missions:                # the workload, for live runs: asked of the FMS through mission intake
      - {at: 10, source: Pharmacy, destination: Ward 3, priority: high, window_s: 300}
      - {generate: 50, every_s: 12, stations: [Pharmacy, Ward 3], priorities: {normal: 4, high: 1}}

Times in the script are simulated seconds from the start of the run. A scenario is checked whole when it is
loaded, so a mistake is found before a run starts."""
import hashlib
import math
import random
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from django.conf import settings
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SCENARIOS_DIR = Path(settings.BASE_DIR) / 'scenarios'

FAULTS = ('comms_loss', 'bumper', 'localisation_lost', 'estop', 'lamp_failure', 'person', 'stuck', 'battery')
STATION_KINDS = ('pickup', 'dropoff', 'charger', 'parking', 'swap')
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
NonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ScenarioError(ValueError):
    pass


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


class Battery(Strict):
    capacity_wh: Positive = 1000
    idle_w: NonNegative = 20
    drive_w: NonNegative = 150        # extra at full speed, in proportion to speed
    lamp_w: NonNegative = 0
    charge_w: Positive = 500


class ChargeLevels(Strict):
    """The FMS's charge thresholds for the model (FMS-NRG-03), as % of full. Defaults are the spec's."""
    opportunistic_pct: Annotated[float, Field(ge=0, le=100)] = 60
    must_pct: Annotated[float, Field(ge=0, le=100)] = 25
    critical_pct: Annotated[float, Field(ge=0, le=100)] = 15
    reserve_pct: Annotated[float, Field(ge=0, le=100)] = 15

    @model_validator(mode='after')
    def in_order(self):
        if not self.critical_pct <= self.must_pct <= self.opportunistic_pct:
            raise ValueError('charge levels must go critical <= must <= opportunistic')
        return self


class RobotModelSpec(Strict):
    name: str
    footprint_length_m: Positive
    footprint_width_m: Positive
    max_speed_mps: Positive
    min_run_width_m: Positive
    payload_kg: NonNegative = 0
    docking_precision_m: NonNegative = 0.01
    capabilities: list[str] = ['transport']
    accel_mps2: Positive = 0.5
    turn_rate_rps: Positive = 1.0
    sensor_range_m: Positive = 3.0
    lamp_irradiance_w_m2: NonNegative = 0
    battery: Battery = Battery()
    charge: ChargeLevels = ChargeLevels()

    def charge_thresholds(self):
        c = self.charge
        return {'charge_opportunistic_pct': c.opportunistic_pct, 'charge_must_pct': c.must_pct,
                'charge_critical_pct': c.critical_pct, 'charge_reserve_pct': c.reserve_pct}


class MapSpec(Strict):
    width_m: Positive
    height_m: Positive
    resolution_m: Annotated[float, Field(gt=0, le=1)] = 0.1
    border: bool = True
    walls: list[tuple[float, float, float, float]] = []


class StationSpec(Strict):
    name: str
    node: str
    kind: Literal['pickup', 'dropoff', 'charger', 'parking', 'swap']


class ZoneSpec(Strict):
    name: str
    kind: str
    polygon: list[tuple[float, float]]
    parameters: dict[str, Any] = {}


class FloorSpec(Strict):
    name: str
    level: int = 0
    map: MapSpec
    nodes: dict[str, tuple[float, float]]
    edges: list[list[Any]]
    stations: list[StationSpec] = []
    zones: list[ZoneSpec] = []
    passing: list[str] = []           # nodes that are passing places, where traffic sends a robot to let others by

    def edge_list(self):
        """[(from, to, width, {max_speed, one_way})]."""
        out = []
        for e in self.edges:
            if len(e) not in (3, 4) or not isinstance(e[0], str) or not isinstance(e[1], str):
                raise ScenarioError(f'An edge is [from, to, width] or [from, to, width, {{options}}], not {e}.')
            options = e[3] if len(e) == 4 else {}
            if not isinstance(options, dict) or set(options) - {'max_speed', 'one_way'}:
                raise ScenarioError(f'Edge {e[0]}-{e[1]}: options may be max_speed and one_way.')
            out.append((e[0], e[1], float(e[2]), options))
        return out


class RobotSpec(Strict):
    serial: str
    model: str
    node: str
    battery_pct: Annotated[float, Field(ge=0, le=100)] = 100


class RobotGroup(Strict):
    count: Annotated[int, Field(ge=1, le=100)]
    serial: str                       # a format: 'SIM{:02d}'
    first: int = 1
    model: str
    nodes: list[str]
    battery_pct: Annotated[float, Field(ge=0, le=100)] = 100

    def expand(self):
        if len(self.nodes) < self.count:
            raise ScenarioError(f'{self.serial}: {self.count} robots need {self.count} start nodes.')
        return [RobotSpec(serial=self.serial.format(self.first + i), model=self.model, node=self.nodes[i],
                          battery_pct=self.battery_pct) for i in range(self.count)]


class ActionSpec(Strict):
    type: str
    blocking: Literal['NONE', 'SOFT', 'HARD'] = 'HARD'
    params: dict[str, Any] = {}


class ObstacleSpec(Strict):
    name: str
    x: float
    y: float
    radius: Positive = 0.3
    hazard: bool = False   # reported as a hazard (a spill, a cable on the floor), not an obstacle


class Step(Strict):
    """One scripted event. Exactly one of order, instant, fault or obstacle."""
    at: NonNegative
    robot: str | None = None
    order: list[str] | None = None
    actions: dict[str, list[ActionSpec]] = {}
    instant: str | None = None
    params: dict[str, Any] = {}
    fault: Literal[FAULTS] | None = None
    duration_s: NonNegative | None = None
    obstacle: ObstacleSpec | None = None
    until: NonNegative | None = None

    @model_validator(mode='after')
    def one_thing(self):
        things = [k for k in ('order', 'instant', 'fault', 'obstacle') if getattr(self, k) is not None]
        if len(things) != 1:
            raise ValueError('each script step does exactly one of: order, instant, fault, obstacle')
        if things[0] != 'obstacle' and not self.robot:
            raise ValueError(f'a {things[0]} step needs a robot')
        return self


class MissionSpec(Strict):
    """A mission the scenario's workload asks the FMS for, at a simulated time (live runs only: it goes
    through mission intake like any API client's request)."""
    at: NonNegative
    kind: Literal['transport', 'uv_surface'] = 'transport'
    source: str | None = None          # station names
    destination: str
    priority: Literal['emergency', 'high', 'normal', 'low'] = 'normal'
    mass_kg: NonNegative = 0
    handling: Literal['standard', 'fragile', 'temperature_controlled', 'secure', 'hazardous'] = 'standard'
    window_s: Positive | None = None   # latest delivery, seconds after `at`
    window_hard: bool = False
    duration_s: Positive | None = None  # UV lamp time


class MissionGenerator(Strict):
    """`generate` transport missions between random pairs of `stations`, one every `every_s` from `at`."""
    generate: Annotated[int, Field(ge=1, le=10000)]
    at: NonNegative = 0
    every_s: Positive
    stations: list[str] = Field(min_length=2)
    priorities: dict[Literal['emergency', 'high', 'normal', 'low'], Positive] = {'normal': 1}
    window_s: Positive | None = None
    seed: int | None = None

    def expand(self, seed):
        rng = random.Random(f'missions:{self.seed if self.seed is not None else seed}')
        names, weights = zip(*sorted(self.priorities.items()))
        out = []
        for i in range(self.generate):
            source, destination = rng.sample(self.stations, 2)
            out.append(MissionSpec(at=self.at + i * self.every_s, source=source, destination=destination,
                                   priority=rng.choices(names, weights)[0], window_s=self.window_s))
        return out


class Scenario(Strict):
    name: Annotated[str, Field(pattern=r'^[a-z0-9_]+$')]
    description: str = ''
    seed: int = 1
    duration_s: Positive
    speed: Annotated[float, Field(gt=0, le=50)] = 1
    site: str
    floor: FloorSpec
    robot_models: list[RobotModelSpec] = Field(min_length=1)
    robots: list[RobotSpec | RobotGroup] = Field(min_length=1)
    script: list[Step] = []
    missions: list[MissionSpec | MissionGenerator] = []

    def mission_list(self, seed=None):
        out = []
        for m in self.missions:
            out.extend(m.expand(self.seed if seed is None else seed) if isinstance(m, MissionGenerator) else [m])
        return sorted(out, key=lambda m: m.at)

    def robot_list(self):
        out = []
        for r in self.robots:
            out.extend(r.expand() if isinstance(r, RobotGroup) else [r])
        return out

    def model(self, name):
        return next(m for m in self.robot_models if m.name == name)

    def check(self):
        """Cross-references a schema cannot check. Raises ScenarioError listing every problem."""
        problems = []
        nodes = self.floor.nodes
        try:
            edges = self.floor.edge_list()
        except ScenarioError as exc:
            problems.append(str(exc))
            edges = []
        for a, b, width, _ in edges:
            if a not in nodes or b not in nodes:
                problems.append(f'Edge {a}-{b} joins a node that is not in nodes.')
            if width <= 0:
                problems.append(f'Edge {a}-{b} needs a width above zero.')
        for key in self.floor.passing:
            if key not in nodes:
                problems.append(f'Passing place {key} is not a node.')
        for s in self.floor.stations:
            if s.node not in nodes:
                problems.append(f'Station {s.name} is at node {s.node}, which is not in nodes.')
        w, h = self.floor.map.width_m, self.floor.map.height_m
        for key, (x, y) in nodes.items():
            if not (0 < x < w and 0 < y < h):
                problems.append(f'Node {key} at ({x}, {y}) is outside the {w} x {h} m map.')
        model_names = [m.name for m in self.robot_models]
        from apps.robot.models import CAPABILITIES
        known = {k for k, _ in CAPABILITIES}
        for m in self.robot_models:
            if set(m.capabilities) - known:
                problems.append(f'Robot model {m.name}: capabilities may be {", ".join(sorted(known))}.')
        if len(set(model_names)) != len(model_names):
            problems.append('Robot model names must differ.')
        try:
            robots = self.robot_list()
        except ScenarioError as exc:
            problems.append(str(exc))
            robots = []
        serials = [r.serial for r in robots]
        if len(set(serials)) != len(serials):
            problems.append('Robot serials must differ.')
        for r in robots:
            if r.model not in model_names:
                problems.append(f'Robot {r.serial} is a {r.model}, which is not in robot_models.')
            if r.node not in nodes:
                problems.append(f'Robot {r.serial} starts at node {r.node}, which is not in nodes.')
        joined = {(a, b) for a, b, _, o in edges} | {(b, a) for a, b, _, o in edges if not o.get('one_way')}
        for i, step in enumerate(self.script):
            where = f'Script step {i + 1} (at {step.at} s)'
            if step.robot and step.robot not in serials:
                problems.append(f'{where}: there is no robot {step.robot}.')
            if step.order is not None:
                if len(step.order) < 1 or any(n not in nodes for n in step.order):
                    problems.append(f'{where}: every order node must be in nodes.')
                else:
                    for a, b in zip(step.order, step.order[1:]):
                        if (a, b) not in joined:
                            problems.append(f'{where}: no edge from {a} to {b}.')
                for key in step.actions:
                    if key not in step.order:
                        problems.append(f'{where}: actions at {key}, which the order does not visit.')
            if step.fault and step.fault != 'battery' and step.duration_s is None:
                problems.append(f'{where}: a {step.fault} fault needs duration_s.')
        stations = {s.name for s in self.floor.stations}
        for i, m in enumerate(self.missions):
            where = f'Mission entry {i + 1}'
            named = m.stations if isinstance(m, MissionGenerator) else [n for n in (m.source, m.destination) if n]
            for name in named:
                if name not in stations:
                    problems.append(f'{where}: there is no station {name}.')
            if isinstance(m, MissionSpec) and m.kind == 'transport' and not m.source:
                problems.append(f'{where}: a transport mission needs a source.')
        if problems:
            raise ScenarioError('; '.join(problems))
        return self


def parse(text, source='scenario'):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ScenarioError(f'{source}: not valid YAML: {exc}')
    if not isinstance(data, dict):
        raise ScenarioError(f'{source}: a scenario is a YAML mapping.')
    try:
        scenario = Scenario.model_validate(data)
    except ValidationError as exc:
        details = '; '.join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:8])
        raise ScenarioError(f'{source}: {details}')
    return scenario.check()


def load(name):
    path = SCENARIOS_DIR / f'{name}.yaml'
    if not path.exists():
        raise ScenarioError(f'There is no scenario {name} in scenarios/.')
    text = path.read_text(encoding='utf-8')
    return parse(text, path.name), text


def available():
    """[(name, yaml text, sha256)] for every scenario file."""
    out = []
    for path in sorted(SCENARIOS_DIR.glob('*.yaml')):
        text = path.read_text(encoding='utf-8')
        out.append((path.stem, text, hashlib.sha256(text.encode()).hexdigest()))
    return out


def heading(a, b):
    return math.atan2(b[1] - a[1], b[0] - a[0])
