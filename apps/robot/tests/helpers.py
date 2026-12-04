"""Helpers for tests that use Redis (database 15, emptied before and after each test) and robots."""
import json
import pathlib

from apps.robot.live import sync_client
from apps.robot.models import Robot, RobotModel

SAMPLES = pathlib.Path(__file__).resolve().parents[2] / 'bridge' / 'samples'


class RedisMixin:
    def setUp(self):
        super().setUp()
        self.redis = sync_client()
        self.redis.flushdb()

    def tearDown(self):
        self.redis.flushdb()
        self.redis.close()
        super().tearDown()


def make_robot(name='Tug 1', manufacturer='acme', serial='R1', **extra):
    model, _ = RobotModel.objects.get_or_create(name='Tug', defaults=dict(
        footprint_length_m=1, footprint_width_m=0.6, max_speed_mps=1.2, min_run_width_m=0.9))
    return Robot.objects.create(name=name, manufacturer=manufacturer, serial=serial, model=model, **extra)


def sample(group, name):
    """(topic, payload bytes) of a recorded sample message."""
    data = json.loads((SAMPLES / group / f'{name}.json').read_text(encoding='utf-8'))
    payload = data['raw'] if 'raw' in data else json.dumps(data['payload'])
    return data['topic'], payload.encode()


def payload_of(group, name):
    return json.loads((SAMPLES / group / f'{name}.json').read_text(encoding='utf-8'))['payload']
