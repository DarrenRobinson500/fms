from celery import shared_task


@shared_task(name='sim.run')
def run_simulation(run_id):
    """Runs a requested simulator run (one at a time per worker; a live run holds the shared clock)."""
    from .runner import execute
    run = execute(run_id)
    return {'run': run.pk, 'status': run.status}
