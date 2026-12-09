"""The test runner: Django's, with parallel workers kept apart in Redis as Django keeps them apart in Postgres.

`manage.py test --parallel N` gives worker i its own database test_<name>_i. Tests that use Redis empty their
database before and after each test (apps.robot.tests.helpers.RedisMixin), so the workers must not share one
either: worker i uses Redis database 15 - i (15 stays the serial run's; 0 is development's). At most 14 workers.

Tests tagged 'serial' (the live ones: real fleetcore and simulator processes, MQTT and wall-clock timing) run
without --parallel: the pre-push hook runs `--exclude-tag serial --parallel` and then `--tag serial`."""
from django.conf import settings
from django.test import runner

MAX_WORKERS = 14


def _init_worker(counter, *args, **kwargs):
    runner._init_worker(counter, *args, **kwargs)
    worker = runner._worker_id   # 1, 2, ... (set by Django's _init_worker)
    if worker > MAX_WORKERS:
        raise RuntimeError(f'at most {MAX_WORKERS} parallel test workers: each needs its own Redis database')
    base, _, _ = settings.REDIS_URL.rpartition('/')
    settings.REDIS_URL = f'{base}/{15 - worker}'


class ParallelTestSuite(runner.ParallelTestSuite):
    init_worker = _init_worker   # Django passes init_worker.__func__ to the pool


class Runner(runner.DiscoverRunner):
    parallel_test_suite = ParallelTestSuite

    def __init__(self, *args, parallel=0, **kwargs):
        super().__init__(*args, parallel=parallel, **kwargs)
        self.parallel = min(self.parallel, MAX_WORKERS)
