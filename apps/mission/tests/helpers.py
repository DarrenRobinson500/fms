"""Worlds for mission tests, made from the S5 acceptance scenario (scenarios/hundred_missions.yaml): a one-way
ring round a 40 x 20 m hall with lay-bys for 8 transport stations (Pharmacy, Kitchen, Laboratory, Stores
are pickups; Ward 1, Ward 2, Ward 3, Theatres are drop-offs) and 10 parking spaces, and ten tugs."""
from datetime import datetime, timezone

import yaml

from apps.mission import routing
from apps.mission.intake import Request, submit
from apps.sim.scenario import load, parse_world
from apps.sim.setup import prepare
from apps.site.models import Station

UV_MODEL = {'name': 'Sim UV', 'footprint_length_m': 0.7, 'footprint_width_m': 0.6, 'max_speed_mps': 0.8,
            'min_run_width_m': 0.8, 'capabilities': ['uv_surface'], 'lamp_irradiance_w_m2': 1.0,
            'battery': {'capacity_wh': 800, 'idle_w': 20, 'drive_w': 120, 'lamp_w': 300, 'charge_w': 400}}


def scenario_data():
    """The acceptance world as data: the scenario with its floor and robot models written in."""
    return load('hundred_missions')[0].model_dump(mode='json')


def scenario(robots=None, missions=(), uv=False, edit_floor=None, script=()):
    """The acceptance world, with `robots` tugs (all ten by default) and optionally a UV robot (UV01), its
    own missions and script. missions=None keeps the file's workload (the 100 missions)."""
    data = scenario_data()
    group = data['robots'][0]
    if robots is not None:
        group['count'] = robots
        group['nodes'] = group['nodes'][:robots]
    data['robots'] = [group]
    if uv:
        data['robot_models'].append(UV_MODEL)
        data['robots'].append({'serial': 'UV01', 'model': 'Sim UV', 'node': 'TS8'})
    if missions is not None:
        data['missions'] = list(missions)
    data['script'] = list(script)
    if edit_floor:
        edit_floor(data['floor'])
    return parse_world(yaml.safe_dump(data, sort_keys=False), 'test')


def world(**kwargs):
    routing.forget()
    sc = scenario(**kwargs)
    version, robots = prepare(sc)
    stations = {s.name: s for s in Station.objects.filter(floor=version.floor)}
    return sc, version, robots, stations


def at(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def ask(stations, source='Pharmacy', destination='Ward 1', now=None, **fields):
    kind = fields.pop('kind', 'transport')
    return submit(None, Request(kind=kind, source=stations.get(source) if isinstance(source, str) else source,
                                destination=stations.get(destination) if isinstance(destination, str) else destination,
                                **fields), now=now)
