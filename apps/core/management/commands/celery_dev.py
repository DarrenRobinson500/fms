"""The Celery worker for development, restarted whenever a Python file changes (as runserver is). Copied
from blue. Uses the solo pool, which also works on Windows.

    python manage.py celery_dev

Run by `pnpm dev`. Not for production: the Docker image runs the worker under supervisord.
"""
from django.core.management.base import BaseCommand
from django.utils import autoreload


def run_worker():
    from fleet.celery import app
    app.worker_main(['worker', '-l', 'info', '--pool=solo'])


class Command(BaseCommand):
    help = 'Runs the Celery worker, restarting it when Python code changes (development only).'

    def handle(self, *args, **options):
        self.stdout.write('Celery worker (development): restarts when a Python file changes.')
        autoreload.run_with_reloader(run_worker)
