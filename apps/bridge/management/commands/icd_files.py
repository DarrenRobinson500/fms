from django.core.management.base import BaseCommand

from apps.bridge import icd_files


class Command(BaseCommand):
    help = 'Writes the ICD JSON Schemas and map hash test vectors under docs/icd/ (see apps/bridge/icd_files.py).'

    def handle(self, *args, **options):
        for path in icd_files.write():
            self.stdout.write(f'docs/icd/{path}')
