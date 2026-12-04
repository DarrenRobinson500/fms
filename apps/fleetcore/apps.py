from django.apps import AppConfig


class FleetcoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.fleetcore'
    label = 'fleetcore'
    verbose_name = 'Fleet control service'
