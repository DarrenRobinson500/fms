from django.core.management.base import BaseCommand

from apps.bridge import bridge
from apps.core.asyncrun import run_service


class Command(BaseCommand):
    help = 'Runs vdabridge: VDA 5050 over MQTT between the robots and the FMS (build spec section 3).'

    def handle(self, *args, **options):
        run_service(lambda stop: bridge.run(stop))
