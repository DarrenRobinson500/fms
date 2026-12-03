"""Creates the first administrator from ADMIN_EMAIL and ADMIN_PASSWORD (settings or .env), as blue's
seed_core does. Safe to run again: an existing account is left as it is.

    python manage.py seed_core
"""
from decouple import config
from django.core.management.base import BaseCommand, CommandError

from apps.core.models import User


class Command(BaseCommand):
    help = 'Creates the first administrator from ADMIN_EMAIL and ADMIN_PASSWORD.'

    def handle(self, *args, **options):
        email = config('ADMIN_EMAIL', default='').strip().lower()
        password = config('ADMIN_PASSWORD', default='')
        if not email or not password:
            raise CommandError('Set ADMIN_EMAIL and ADMIN_PASSWORD (in .env or the environment) first.')
        if User.objects.filter(email__iexact=email).exists():
            self.stdout.write(f'{email} already exists; left as it is.')
            return
        User.objects.create_superuser(email=email, password=password, first_name='Fleet', last_name='Admin')
        self.stdout.write(self.style.SUCCESS(f'Created administrator {email}.'))
