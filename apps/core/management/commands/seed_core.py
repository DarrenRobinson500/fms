"""Seeds the FMS's functions (FMS spec 13.1) and the first administrator, as blue's seed_core does.

    python manage.py seed_core

Safe to run again: functions that exist are left as they are (an administrator may have changed what they
may do), and so is an existing administrator. The administrator comes from ADMIN_EMAIL and ADMIN_PASSWORD;
without them only the functions are seeded."""
from decouple import config
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core import audit
from apps.core.models import Function, FunctionAppAccess, FunctionCapability, User

# code, name, description, apps, capabilities ('app.resource'). Permissions are added to these as their slices
# arrive.
FUNCTIONS = [
    ('REQUESTER', 'Requester',
     'Asks for transport and UV cleans, and follows them (ward, store and lab staff).',
     ['operator', 'docs'], ['operator.missions']),
    ('OPERATOR', 'Fleet operator',
     'Watches and directs the fleet from the live map: priorities, cancellations, map changes, fleet stop.',
     ['operator', 'site', 'docs'], ['site.map_publish', 'operator.robot_status', 'operator.missions',
                                   'operator.mission_control', 'operator.traffic', 'operator.fleet_stop',
                                   'operator.fleet_resume', 'operator.robot_camera', 'docs.documents']),
    ('INFECTION_CONTROL', 'Infection control',
     'Sets dose policy, schedules UV and reviews dose maps and coverage.',
     ['operator', 'docs'], ['operator.missions', 'operator.fleet_stop', 'docs.documents']),
    ('SITE_ADMIN', 'Site admin',
     'Sets up the site: floors, stations, zones, chargers, integrations, and people and their functions.',
     ['operator', 'site', 'people', 'docs'], ['site.sites', 'site.robot_models', 'site.robots', 'site.maps', 'site.map_publish',
                                   'site.simulations', 'operator.robot_status', 'operator.missions',
                                   'operator.mission_control', 'operator.traffic', 'operator.fleet_stop',
                                   'operator.fleet_resume', 'operator.robot_camera', 'people.users',
                                   'docs.documents']),
    ('MAINTENANCE', 'Maintenance',
     'Looks after robot health: batteries, lamps, faults and maintenance state.',
     ['operator', 'docs'], ['operator.robot_status', 'operator.fleet_stop', 'docs.documents']),
]


def seed_functions():
    """Creates any of FUNCTIONS not yet there, with their apps and permissions; returns the names created."""
    created_names = []
    with transaction.atomic():
        for code, name, description, apps, capabilities in FUNCTIONS:
            fn, created = Function.objects.get_or_create(
                code=code, defaults={'name': name, 'description': description})
            if not created:
                continue
            for app in apps:
                FunctionAppAccess.objects.create(function=fn, app=app)
            for cap in capabilities:
                app, resource = cap.split('.', 1)
                FunctionCapability.objects.create(function=fn, app=app, resource=resource)
            audit.record(None, 'create', fn, None, {'code': code, 'name': name, 'app_access': apps,
                                                     'capabilities': capabilities}, reason='seed_core')
            created_names.append(name)
    return created_names


class Command(BaseCommand):
    help = "Seeds the FMS's functions and the first administrator (ADMIN_EMAIL, ADMIN_PASSWORD)."

    def handle(self, *args, **options):
        for name in seed_functions():
            self.stdout.write(f'Created function {name}.')

        email = config('ADMIN_EMAIL', default='').strip().lower()
        password = config('ADMIN_PASSWORD', default='')
        if not email or not password:
            self.stdout.write('ADMIN_EMAIL and ADMIN_PASSWORD not set: no administrator created.')
            return
        if User.objects.filter(email__iexact=email).exists():
            self.stdout.write(f'{email} already exists; left as it is.')
            return
        with transaction.atomic():
            user = User.objects.create_superuser(email=email, password=password, first_name='Fleet', last_name='Admin')
            user.staff_profile.functions.set(Function.objects.filter(code='SITE_ADMIN'))
            audit.record(None, 'create', user, None, {'email': email, 'role': 'admin'}, reason='seed_core')
        self.stdout.write(self.style.SUCCESS(f'Created administrator {email}.'))
