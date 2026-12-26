"""Scenarios (FMS-DEV-05): YAML files in scenarios/, each a simulated world made of parts defined elsewhere and
named here: a floor of the Sites page (`floor: Site / Floor`, CONVENTIONS 160; a library floor,
scenarios/floors/<key>.yaml, by its key) and robot models (the Robot models page, by key: how they move and use
energy, CONVENTIONS 159). The scenario itself says where the robots
start and what happens when: orders, instant actions, faults, obstacles and the workload.

    name: smoke
    description: Two robots cross the floor; one bumps something.
    seed: 1                  # default seed; a run may give another
    duration_min: 2          # simulated minutes
    speed: 10                # default speed for live runs (times real time)
    site: Sim smoke
    floor: small_loop        # or Site / Floor: here the library floor small_loop
    robots:                  # each names its model: scenarios/robot_models/tug.yaml
      - {serial: SIM01, model: tug, node: A, battery_pct: 90}
      - {count: 5, serial: 'SIM{:02d}', first: 2, model: tug, nodes: [B, C, D, A, B]}
    script:
      - {at: 5, robot: SIM01, order: [A, C, D, B], actions: {B: [{type: drop}]}}
      - {at: 30, robot: SIM02, fault: bumper, duration_s: 10}
      - {at: 40, obstacle: {name: trolley, x: 7, y: 8, radius: 0.4}, until: 200}
      - {at: 50, robot: SIM01, instant: startIrradiation, params: {duration_s: 60}}
    missions:                # the workload, for live runs: asked of the FMS through mission intake
      - {at: 10, source: Pharmacy, destination: Ward 3, priority: high, window_s: 300}
      - {every_s: 12, stations: [Pharmacy, Ward 3], priorities: {normal: 4, high: 1}}
        # A generator: a mission every every_s simulated seconds, from at (default 0) until the scenario ends
        # (duration_min), or until until if that comes first. Each mission's source and destination are taken
        # at random from stations (two different ones), and its priority at random by the weights in priorities.
      - {every_s: 80, paths: [[Pharmacy, Ward 3], [Ward 3, Kitchen]], priorities: {normal: 7, high: 2, low: 1}}
        # Directional: each mission takes one of the paths at random, always from its first station to its second.
        # (Pharmacy, Ward 3) may be written for a pair too.

A floor file:

    name: Ground             # as the FMS shows it
    level: 0
    map: {width_m: 20, height_m: 10, resolution_m: 0.1, walls: [[10, 0, 10, 6]]}
    nodes: {A: [1, 1], B: [19, 1], C: [1, 8], D: [19, 8]}
    edges: [[A, C, 1.5], [C, D, 1.5, {max_speed: 1.0}], [D, B, 1.5]]
    stations: [{name: Pharmacy, node: A, kind: pickup}]

A robot model file:

    name: Sim tug            # as the FMS shows it; no two models share one
    footprint_length_m: 1.0
    footprint_width_m: 0.6
    max_speed_mps: 1.2
    min_run_width_m: 0.9
    battery: {capacity_wh: 1200, idle_w: 25, drive_w: 180, lamp_w: 0, charge_w: 600}

Parts are named by key (the file's name); a scenario made on the site may also name parts made there. A
ScenarioFile is what the text says; combined with its parts it is a Scenario, the whole world that runs (and
is stored with each run). Times in the script are simulated seconds from the start of the run. Everything is
checked when it is loaded, so a mistake is found before a run starts."""
import hashlib
import math
import random
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from django.conf import settings
from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, ValidationError, field_validator, model_validator

SCENARIOS_DIR = Path(settings.BASE_DIR) / 'scenarios'
# The parts a scenario is made of, each kind in its own folder of the library.
PART_DIRS = {'floor': SCENARIOS_DIR / 'floors', 'robot_model': SCENARIOS_DIR / 'robot_models'}
PART_LABELS = {'floor': 'floor', 'robot_model': 'robot model'}
KEY_PATTERN = r'^[a-z0-9_]+$'

FAULTS = ('comms_loss', 'bumper', 'localisation_lost', 'estop', 'lamp_failure', 'person', 'stuck', 'battery',
          'navigation_down')
STATION_KINDS = ('pickup', 'dropoff', 'charger', 'parking', 'swap')
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
NonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ScenarioError(ValueError):
    """problems: [(message, path)], where path leads into the YAML (('floor', 'edges', 3)) or is () when the
    problem has no one place. The message joins them all."""

    def __init__(self, message, problems=None):
        super().__init__(message)
        self.problems = problems if problems is not None else [(message, ())]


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
    compartments: int = Field(1, ge=1, le=12)
    compartments_lock: bool = False
    max_gap_m: NonNegative = 0
    max_step_m: NonNegative = 0
    max_slope_deg: NonNegative = 0
    docking_precision_m: NonNegative = 0.01
    capabilities: list[str] = ['transport']
    accel_mps2: Positive = 0.5
    turn_rate_rps: Positive = 1.0
    sensor_range_m: Positive = 3.0
    lamp_irradiance_w_m2: NonNegative = 0
    battery: Battery = Battery()
    charge: ChargeLevels = ChargeLevels()

    def problems(self):
        """[(message, path within the model)]."""
        from apps.robot.models import CAPABILITIES
        known = {k for k, _ in CAPABILITIES}
        if set(self.capabilities) - known:
            return [(f'The capabilities may be {", ".join(sorted(known))}.', ('capabilities',))]
        return []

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
    # The Sites page map version this floor was read from (apps.sim.floors): a run copies its grid, not walls.
    map_version: int | None = None

    def problems(self):
        """Cross-references a schema cannot check: [(message, path within the floor)]."""
        problems = []

        def problem(message, *path):
            problems.append((message, path))

        nodes = self.nodes
        edges = []
        for i, e in enumerate(self.edges):
            try:
                edges.append((i,) + FloorSpec.edge(e))
            except ScenarioError as exc:
                problem(str(exc), 'edges', i)
        for i, a, b, width, _ in edges:
            if a not in nodes or b not in nodes:
                problem(f'Edge {a}-{b} joins a node that is not in nodes.', 'edges', i)
            if width <= 0:
                problem(f'Edge {a}-{b} needs a width above zero.', 'edges', i)
        for i, key in enumerate(self.passing):
            if key not in nodes:
                problem(f'Passing place {key} is not a node.', 'passing', i)
        for i, st in enumerate(self.stations):
            if st.node not in nodes:
                problem(f'Station {st.name} is at node {st.node}, which is not in nodes.', 'stations', i)
        w, h = self.map.width_m, self.map.height_m
        for key, (x, y) in nodes.items():
            if not (0 < x < w and 0 < y < h):
                problem(f'Node {key} at ({x}, {y}) is outside the {w} x {h} m map.', 'nodes', key)
        return problems

    def edge_list(self):
        """[(from, to, width, {max_speed, one_way})]."""
        return [self.edge(e) for e in self.edges]

    @staticmethod
    def edge(e):
        if len(e) not in (3, 4) or not isinstance(e[0], str) or not isinstance(e[1], str):
            raise ScenarioError(f'An edge is [from, to, width] or [from, to, width, {{options}}], not {e}.')
        options = e[3] if len(e) == 4 else {}
        if not isinstance(options, dict) or set(options) - {'max_speed', 'one_way'}:
            raise ScenarioError(f'Edge {e[0]}-{e[1]}: options may be max_speed and one_way.')
        try:
            width = float(e[2])
        except (TypeError, ValueError):
            raise ScenarioError(f'Edge {e[0]}-{e[1]}: the width must be a number, not {e[2]!r}.')
        return (e[0], e[1], width, options)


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


class Route(Strict):
    """A route a generator picks, with how likely it is against the others (weight)."""
    source: str
    destination: str
    weight: Positive = 1


class MissionGenerator(Strict):
    """Transport missions, one every `every_s` simulated seconds from `at`, for as long as the scenario runs
    (its duration), or until `until` (seconds) if that comes first. Each takes its source and destination from
    one of:
    - `stations`: two different ones at random, either way round, every pair as likely;
    - `paths`: one of these [source, destination] pairs at random, always that way round (directional), each
      as likely; `(source, destination)` may be written for a pair too;
    - `routes`: one of these by its weight (the site's usual routes, as likely as they are in a day), one way.
    Its priority is picked by the `priorities` weights.

        - {every_s: 30, stations: [Pharmacy, Ward 3, Kitchen]}
        - {every_s: 80, paths: [[West 1, West 2], [West 3, South]], priorities: {normal: 7, high: 2, low: 1}}
        - {every_s: 30, until: 3600, routes: [{source: Pharmacy, destination: Ward 3, weight: 5},
                                             {source: Kitchen, destination: Ward 3, weight: 1}]}"""
    at: NonNegative = 0
    every_s: Positive
    until: Positive | None = None
    stations: list[str] | None = Field(None, min_length=2)
    paths: list[tuple[str, str]] | None = Field(None, min_length=1)
    routes: list[Route] | None = Field(None, min_length=1)
    priorities: dict[Literal['emergency', 'high', 'normal', 'low'], Positive] = {'normal': 1}
    window_s: Positive | None = None
    seed: int | None = None

    @model_validator(mode='before')
    @classmethod
    def count_to_until(cls, data):
        # Generators said how many missions (generate) until 2026-12-05. Versions published before then never
        # change, and a run's world keeps what it ran, so the old key still reads: that many, then no more.
        if isinstance(data, dict) and 'generate' in data:
            data = dict(data)
            count = data.pop('generate')
            if 'until' not in data and isinstance(count, int) and not isinstance(count, bool) \
                    and isinstance(data.get('every_s'), (int, float)) and data['every_s'] > 0:
                data['until'] = data.get('at', 0) + count * data['every_s']
        return data

    @field_validator('paths', mode='before')
    @classmethod
    def paths_in_parentheses(cls, value):
        # (West 1, West 2) reads naturally, but YAML has no parentheses: in a flow list it splits at the comma into
        # '(West 1' and 'West 2)'. Put each such pair back together; [West 1, West 2] needs no help.
        if not isinstance(value, list) or not any(isinstance(v, str) for v in value):
            return value
        out, open_ = [], None
        for item in value:
            if not isinstance(item, str):
                out.append(item)
                continue
            text = item.strip()
            if open_ is None and text.startswith('(') and text.endswith(')'):   # a quoted '(a, b)'
                out.append([part.strip() for part in text[1:-1].split(',')])
            elif open_ is None and text.startswith('('):
                open_ = [text[1:].strip()]
            elif open_ is not None and text.endswith(')'):
                out.append(open_ + [text[:-1].strip()])
                open_ = None
            elif open_ is not None:
                open_.append(text)
            else:
                out.append(item)   # not a pair: left for the type check to report
        if open_ is not None:
            out.append(open_)
        return out

    @field_validator('paths')
    @classmethod
    def paths_go_somewhere(cls, value):
        if value and any(a == b for a, b in value):
            raise ValueError('a path goes from one station to another, not to itself')
        return value

    def times(self, end_s):
        """When its missions are asked for: every every_s from at, before until and before end_s (the run's end)."""
        end = min(end_s, self.until) if self.until is not None else end_s
        n = max(0, math.ceil((end - self.at) / self.every_s - 1e-9))   # 1e-9: a rate that divides every_s inexactly
        return [self.at + i * self.every_s for i in range(n)]

    @model_validator(mode='after')
    def stations_or_routes(self):
        if sum(x is not None for x in (self.stations, self.paths, self.routes)) != 1:
            raise ValueError('a generator has one of stations (random pairs), paths (one-way pairs) or routes '
                             '(one-way pairs by weight)')
        return self

    def named(self):
        """The stations it names."""
        if self.stations is not None:
            return list(self.stations)
        if self.paths is not None:
            return [n for pair in self.paths for n in pair]
        return [n for r in self.routes for n in (r.source, r.destination)]

    def expand(self, seed, end_s):
        rng = random.Random(f'missions:{self.seed if self.seed is not None else seed}')
        names, weights = zip(*sorted(self.priorities.items()))
        out = []
        for at in self.times(end_s):
            if self.routes is not None:
                route = rng.choices(self.routes, [r.weight for r in self.routes])[0]
                source, destination = route.source, route.destination
            elif self.paths is not None:
                source, destination = rng.choice(self.paths)
            else:
                source, destination = rng.sample(self.stations, 2)
            out.append(MissionSpec(at=at, source=source, destination=destination,
                                   priority=rng.choices(names, weights)[0], window_s=self.window_s))
        return out


MAX_GENERATED = 10000   # missions one generator may make over a run

Key = Annotated[str, Field(pattern=KEY_PATTERN)]
# A missions entry with every_s (or the old generate) is a generator; otherwise one mission. Judged that way, a
# mistake in either is reported as that kind's, not as both kinds'.
Missions = Annotated[Annotated[MissionGenerator, Tag('generator')] | Annotated[MissionSpec, Tag('mission')],
                     Discriminator(lambda v: 'generator' if (('every_s' in v or 'generate' in v) if isinstance(v, dict)
                                                             else isinstance(v, MissionGenerator)) else 'mission')]


class _ScenarioCommon(Strict):
    name: Key
    description: str = ''
    seed: int = 1
    duration_min: Positive = Field(description='How long a run lasts, in simulated minutes (480 is an 8-hour '
                                                       'shift); a run may ask for another length.')
    speed: Annotated[float, Field(gt=0, le=50)] = 1
    site: str
    robots: list[RobotSpec | RobotGroup] = Field(min_length=1)
    script: list[Step] = []
    missions: list[Missions] = []

    @model_validator(mode='before')
    @classmethod
    def seconds_to_minutes(cls, data):
        # Scenarios said duration_s (seconds) until 2026-12-05. Versions published before then never change, and a
        # run's world keeps what it ran, so the old key still reads, as minutes.
        if isinstance(data, dict) and 'duration_s' in data and 'duration_min' not in data:
            data = dict(data)
            seconds = data.pop('duration_s')
            data['duration_min'] = seconds / 60 if isinstance(seconds, (int, float)) and not isinstance(seconds, bool)                 else seconds
        return data

    @property
    def duration_s(self):
        """How long a run lasts by default, in simulated seconds, as the engine counts."""
        return self.duration_min * 60


FloorRef = Annotated[str, Field(pattern=r'^([a-z0-9_]+|.+ / .+)$', description=(
    'The floor it runs on, as the Sites page names it: Site / Floor (e.g. Hospital / Ground). A library '
    'floor may be named by its key (small_loop).'))]


class ScenarioFile(_ScenarioCommon):
    """What a scenario's text says: its floor (Site / Floor, CONVENTIONS 160), and each robot its model by key."""
    floor: FloorRef

    @model_validator(mode='before')
    @classmethod
    def models_from_robots(cls, data):
        # Scenarios listed robot_models: [...] as well until 2026-12-05; the robots' own model: says the same.
        # Versions published before then never change, so the old list still reads, and is left out.
        if isinstance(data, dict) and 'robot_models' in data:
            data = {k: v for k, v in data.items() if k != 'robot_models'}
        return data

    def model_keys(self):
        """[(key, index in robots:)]: each robot model the robots name, once, where it is first named."""
        seen = {}
        for i, r in enumerate(self.robots):
            seen.setdefault(r.model, i)
        return list(seen.items())

    @field_validator('floor', mode='before')
    @classmethod
    def floor_by_key(cls, value):
        if isinstance(value, dict):
            raise ValueError('names a floor of the Sites page, e.g. floor: Hospital / Ground; a scenario does not '
                             'define one')
        return value


class Scenario(_ScenarioCommon):
    """A whole world, as run: a ScenarioFile with its floor and its robots' models in place."""
    floor: FloorSpec
    robot_models: list[RobotModelSpec] = Field(min_length=1)

    def mission_list(self, seed=None, end_s=None):
        """Its missions in time order, generators expanded until end_s: the run's end (the scenario's duration
        unless the run says otherwise)."""
        end = self.duration_s if end_s is None else end_s
        out = []
        for m in self.missions:
            out.extend(m.expand(self.seed if seed is None else seed, end) if isinstance(m, MissionGenerator) else [m])
        return sorted(out, key=lambda m: m.at)

    def robot_list(self):
        out = []
        for r in self.robots:
            out.extend(r.expand() if isinstance(r, RobotGroup) else [r])
        return out

    def model(self, name):
        return next(m for m in self.robot_models if m.name == name)

    def check(self):
        """Cross-references a schema cannot check. Raises ScenarioError listing every problem, each with where in
        the YAML it is (ScenarioError.problems)."""
        problems = []

        def problem(message, *path):
            problems.append((message, path))

        problems.extend((m, ('floor',) + path) for m, path in self.floor.problems())
        nodes = self.floor.nodes
        edges = [(i,) + e for i, e in enumerate(self.floor.edge_list())] if not problems else []
        model_names = [m.name for m in self.robot_models]

        def robots_of(name):   # where in robots: a model is first named (robots carry the model's name)
            return next((i for i, r in enumerate(self.robots) if r.model == name), None)

        for i, m in enumerate(self.robot_models):
            where = ('robots', robots_of(m.name), 'model') if robots_of(m.name) is not None else ('robot_models', i)
            problems.extend((f'Robot model {m.name}: {msg}', where) for msg, _ in m.problems())
            if m.name in model_names[:i]:
                problems.append((f'Robot model names must differ: two of its robot models are called {m.name}.', where))
        robots = []   # (entry in robots:, RobotSpec)
        for i, r in enumerate(self.robots):
            try:
                robots.extend((i, x) for x in (r.expand() if isinstance(r, RobotGroup) else [r]))
            except ScenarioError as exc:
                problem(str(exc), 'robots', i)
        serials = [r.serial for _, r in robots]
        for i, r in robots:
            if serials.count(r.serial) > 1:
                problem(f'Robot serials must differ: {r.serial} is used twice.', 'robots', i)
            if r.model not in model_names:
                problem(f'Robot {r.serial} is a {r.model}, which is not one of its robot models.', 'robots', i)
            if r.node not in nodes:
                problem(f'Robot {r.serial} starts at node {r.node}, which is not in nodes.', 'robots', i)
        joined = {(a, b) for _, a, b, _, o in edges} | {(b, a) for _, a, b, _, o in edges if not o.get('one_way')}
        for i, step in enumerate(self.script):
            where = f'Script step {i + 1} (at {step.at} s)'
            if step.robot and step.robot not in serials:
                problem(f'{where}: there is no robot {step.robot}.', 'script', i)
            if step.order is not None:
                if len(step.order) < 1 or any(n not in nodes for n in step.order):
                    problem(f'{where}: every order node must be in nodes.', 'script', i)
                else:
                    for a, b in zip(step.order, step.order[1:]):
                        if (a, b) not in joined:
                            problem(f'{where}: no edge from {a} to {b}.', 'script', i)
                for key in step.actions:
                    if key not in step.order:
                        problem(f'{where}: actions at {key}, which the order does not visit.', 'script', i)
            if step.fault and step.fault != 'battery' and step.duration_s is None:
                problem(f'{where}: a {step.fault} fault needs duration_s.', 'script', i)
        stations = {st.name for st in self.floor.stations}
        for i, m in enumerate(self.missions):
            where = f'Mission entry {i + 1}'
            named = m.named() if isinstance(m, MissionGenerator) else [n for n in (m.source, m.destination) if n]
            for name in named:
                if name not in stations:
                    problem(f'{where}: there is no station {name}.', 'missions', i)
            if isinstance(m, MissionGenerator) and len(m.times(self.duration_s)) > MAX_GENERATED:
                problem(f'{where}: one every {m.every_s:g} s makes {len(m.times(self.duration_s))} missions over the '
                        f'run; at most {MAX_GENERATED}. Make every_s longer, or set until.', 'missions', i)
            if isinstance(m, MissionSpec) and m.kind == 'transport' and not m.source:
                problem(f'{where}: a transport mission needs a source.', 'missions', i)
        if problems:
            raise ScenarioError('; '.join(m for m, _ in problems), problems)
        return self


def library_part(kind, key):
    """The text of a part in the library (scenarios/floors/, scenarios/robot_models/), or None."""
    path = PART_DIRS[kind] / f'{key}.yaml'
    return path.read_text(encoding='utf-8') if path.exists() else None


PART_SCHEMAS = {'floor': FloorSpec, 'robot_model': RobotModelSpec}


def _load_mapping(text, what):
    """(YAML node tree, data) or raises ScenarioError with the line."""
    try:
        tree = yaml.compose(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, 'problem_mark', None) or getattr(exc, 'context_mark', None)
        message = ' '.join(str(p) for p in (getattr(exc, 'context', None), getattr(exc, 'problem', None)) if p)
        raise ScenarioError(f'Not valid YAML: {message or exc}', [(f'Not valid YAML: {message or exc}',
                                                                  ('@line', mark.line + 1 if mark else None))])
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ScenarioError(f'A {what} is a YAML mapping.', [(f'A {what} is a YAML mapping: keys and values.', ())])
    return tree, data


def _validate(schema, data):
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        problems = [(_readable(e), tuple(e['loc'])) for e in exc.errors()]
        raise ScenarioError('; '.join(m for m, _ in problems[:8]), problems)


def _part(kind, key, part):
    """(spec, None) or (None, problem message)."""
    label = PART_LABELS[kind]
    text = part(kind, key)
    if text is None:
        return None, f'There is no {label} {key}.'
    try:
        spec = _validate(PART_SCHEMAS[kind], _load_mapping(text, label)[1])
    except ScenarioError as exc:
        return None, f'The {label} {key} does not load: {exc}'
    found = spec.problems()
    if found:
        return None, f'The {label} {key} has problems: ' + '; '.join(m for m, _ in found)
    return spec, None


def resolve(file, part=library_part):
    """(the Scenario, [(message, path)]) for a ScenarioFile: its floor and the robots' models found by key
    (part(kind, key) gives a part's text), and each robot's model key made that model's name. The Scenario is None if a
    part cannot be found or does not load; the problems are the parts' (check the Scenario for the rest)."""
    problems = []
    floor, problem = _part('floor', file.floor, part)
    if problem:
        problems.append((problem, ('floor',)))
    models = {}
    for key, i in file.model_keys():
        spec, problem = _part('robot_model', key, part)
        if problem:
            problems.append((problem, ('robots', i, 'model')))
        else:
            models[key] = spec
    if problems:
        return None, problems
    robots = [r.model_copy(update={'model': models[r.model].name}) if r.model in models else r for r in file.robots]
    data = {f: getattr(file, f) for f in _ScenarioCommon.model_fields}
    return Scenario.model_construct(**{**data, 'robots': robots, 'floor': floor,
                                       'robot_models': list(models.values())}), []


def parse(text, source='scenario', part=library_part):
    """The Scenario a scenario's text describes, its parts found by part() (the library's by default), checked
    whole. Raises ScenarioError naming source."""
    scenario, problems = diagnose(text, part)
    if problems:
        raise ScenarioError(f'{source}: ' + '; '.join(p['message'] for p in problems[:8]),
                            [(p['message'], p.get('path', ())) for p in problems])
    return scenario


def parse_world(text, source='world'):
    """A whole world (a Scenario with its floor and robot models written in, as each run stores), checked."""
    try:
        _, data = _load_mapping(text, 'world')
        return _validate(Scenario, data).check()
    except ScenarioError as exc:
        raise ScenarioError(f'{source}: {exc}', exc.problems)


def with_options(scenario, robots=None, rate=None):
    """The Scenario as a run asked for it: only its first `robots` robots (script steps for the others left
    out), and its generated missions `rate` times as often over the same span (every_s divided by rate). Fixed
    missions keep their times. Raises ScenarioError if robots is more than the scenario has."""
    if robots is not None:
        listed = scenario.robot_list()
        if not 1 <= robots <= len(listed):
            raise ScenarioError(f'{scenario.name} has {len(listed)} robot(s): a run may use 1 to {len(listed)}.')
        kept = listed[:robots]
        serials = {r.serial for r in kept}
        scenario = scenario.model_copy(update={'robots': kept,
                                               'script': [s for s in scenario.script if not s.robot or s.robot in serials]})
    if rate is not None and rate != 1:
        missions = [m.model_copy(update={'every_s': m.every_s / rate})
                    if isinstance(m, MissionGenerator) else m for m in scenario.missions]
        scenario = scenario.model_copy(update={'missions': missions})
    return scenario


def world_text(scenario):
    """A Scenario as text that parse_world() reads back."""
    return yaml.safe_dump(scenario.model_dump(mode='json'), sort_keys=False, allow_unicode=True)


def _problems(tree, found):
    out = []
    for message, path in found:
        if path[:1] == ('@line',):
            out.append({'message': message, 'line': path[1], 'path': ()})
        else:
            out.append({'message': message, 'line': line_of(tree, path) if tree is not None else None, 'path': path})
    return out


def diagnose(text, part=library_part):
    """For the editor: (Scenario or None, [{'message', 'line', 'path'}]). line counts from 1, or is None for a
    problem with no one place. A Scenario comes back whenever its parts are found, even if its cross-references
    do not hold, so the editor can still draw it."""
    tree = None
    try:
        tree, data = _load_mapping(text, 'scenario')
        file = _validate(ScenarioFile, data)
    except ScenarioError as exc:
        return None, _problems(tree, exc.problems)
    scenario, found = resolve(file, part)
    if scenario is None:
        return None, _problems(tree, found)
    try:
        scenario.check()
    except ScenarioError as exc:
        return scenario, _problems(tree, exc.problems)
    return scenario, []


def diagnose_part(kind, text):
    """diagnose() for a floor or robot model: (spec or None, problems)."""
    tree = None
    try:
        tree, data = _load_mapping(text, PART_LABELS[kind])
        spec = _validate(PART_SCHEMAS[kind], data)
    except ScenarioError as exc:
        return None, _problems(tree, exc.problems)
    return spec, _problems(tree, spec.problems())


def _readable(error):
    where = '.'.join(str(p) for p in error['loc']
                     if not str(p)[:1].isupper() and p not in ('generator', 'mission'))   # not the union's names
    return f'{where}: {error["msg"]}' if where else error['msg']


def line_of(tree, path):
    """The line (from 1) of the deepest part of path the YAML tree has; parts it does not have (a union's type
    name, a field left out) are skipped."""
    node, line = tree, (tree.start_mark.line + 1 if tree is not None else None)
    for part in path:
        if isinstance(node, yaml.MappingNode):
            found = next(((k, v) for k, v in node.value if k.value == str(part)), None)
            if found is None:
                continue
            line, node = found[0].start_mark.line + 1, found[1]
        elif isinstance(node, yaml.SequenceNode) and isinstance(part, int):
            if part >= len(node.value):
                break
            node = node.value[part]
            line = node.start_mark.line + 1
    return line


def load(name):
    """(Scenario, its text) for a scenario in the library, with the library's parts."""
    path = SCENARIOS_DIR / f'{name}.yaml'
    if not path.exists():
        raise ScenarioError(f'There is no scenario {name} in scenarios/.')
    text = path.read_text(encoding='utf-8')
    return parse(text, path.name), text


def available(kind='scenario'):
    """[(key, yaml text, sha256)] for every library file of a kind (scenario, floor or robot_model)."""
    folder = SCENARIOS_DIR if kind == 'scenario' else PART_DIRS[kind]
    out = []
    for path in sorted(folder.glob('*.yaml')):
        text = path.read_text(encoding='utf-8')
        out.append((path.stem, text, hashlib.sha256(text.encode()).hexdigest()))
    return out


def heading(a, b):
    return math.atan2(b[1] - a[1], b[0] - a[0])
