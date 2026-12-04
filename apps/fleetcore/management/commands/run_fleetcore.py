from django.core.management.base import BaseCommand

from apps.core.asyncrun import run_service
from apps.fleetcore import service


class Command(BaseCommand):
    help = 'Runs fleetcore: one active instance (advisory lock), heartbeat and watchdog (build spec section 3).'

    def handle(self, *args, **options):
        run_service(lambda stop: service.run(stop))
