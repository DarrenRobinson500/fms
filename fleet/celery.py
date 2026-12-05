import os

from celery import Celery, signals

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'fleet.settings')

app = Celery('fleet')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()


# Liveness for the overview page: each worker says it is alive every few seconds from a thread of its own,
# so a long task (a simulator run holds the solo pool) does not make it look down.
WORKER_ALIVE_EVERY_S = 10


@signals.worker_ready.connect
def _start_alive(sender=None, **kwargs):
    import threading
    import time

    hostname = getattr(sender, 'hostname', None) or 'worker'

    def beat():
        from apps.robot.live import WORKERS, sync_client
        while True:
            try:
                sync_client().hset(WORKERS, hostname, time.time())
            except Exception:   # Redis down: try again next time; never stop the worker
                pass
            time.sleep(WORKER_ALIVE_EVERY_S)

    threading.Thread(target=beat, name='fleet-alive', daemon=True).start()
