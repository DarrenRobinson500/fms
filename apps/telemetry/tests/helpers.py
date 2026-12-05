"""A small world for telemetry tests: a site in Sydney with two floors, a published map on each, and robots."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from apps.map.models import MapVersion
from apps.robot.models import Robot, RobotEvent, RobotModel
from apps.site.models import Floor, Site

SYDNEY = ZoneInfo('Australia/Sydney')
DAY = date(2026, 3, 2)


def at(hour, minute=0, second=0, day=DAY):
    """A time on DAY (or another day), Sydney time."""
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=SYDNEY)


class World:

    def __init__(self):
        self.site = Site.objects.create(name='Telemetry test')
        self.floor = Floor.objects.create(site=self.site, name='Ground', level=0)
        self.other = Floor.objects.create(site=self.site, name='First', level=1)
        self.version = MapVersion.objects.create(floor=self.floor, number=1, status=MapVersion.Status.PUBLISHED,
                                                 published_at=at(1))
        self.other_version = MapVersion.objects.create(floor=self.other, number=1,
                                                       status=MapVersion.Status.PUBLISHED, published_at=at(1))
        self.model = RobotModel.objects.create(name='Telemetry tug', footprint_length_m=1, footprint_width_m=0.6,
                                               max_speed_mps=1.2, min_run_width_m=0.9)

    def robot(self, serial, version=None):
        version = version or self.version
        return Robot.objects.create(manufacturer='test', serial=serial, name=f'Tug {serial}', model=self.model,
                                    current_map_version=version)

    @staticmethod
    def state(robot, when, version, x=0.0, y=0.0, charging=False, errors=(), changed=()):
        return RobotEvent.objects.create(robot=robot, at=when, kind=RobotEvent.Kind.STATE, payload={
            'map_id': version.vda_map_id, 'x': x, 'y': y, 'charging': charging, 'errors': list(errors),
            'changed': list(changed)})

    @staticmethod
    def event(robot, when, kind, **payload):
        return RobotEvent.objects.create(robot=robot, at=when, kind=kind, payload=payload)
