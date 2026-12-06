"""Running Django ORM work from the asyncio services (fleetcore, vdabridge).

The ORM is synchronous, so it cannot run on the event loop. A DbWorker runs it on one background thread,
in the order it was asked for (so a robot's events are written in the order they happened). The thread
keeps its database connection; if the connection has broken (the database restarted), it is dropped and
the work tried once more on a new one. session: SQL run on each new connection (fleetcore's limits)."""
import asyncio
from concurrent.futures import ThreadPoolExecutor

from django.db import InterfaceError, OperationalError, connection


class DbWorker:

    def __init__(self, name='db', session=()):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._session = list(session)
        self._prepared = None   # the raw connection the session SQL last ran on

    def _prepare(self):
        if not self._session or connection.in_atomic_block:
            return
        connection.ensure_connection()
        if connection.connection is not self._prepared:
            with connection.cursor() as cursor:
                for sql in self._session:
                    cursor.execute(sql)
            self._prepared = connection.connection

    async def run(self, fn, *args, **kwargs):
        def call():
            try:
                self._prepare()
                return fn(*args, **kwargs)
            except (InterfaceError, OperationalError):
                if connection.in_atomic_block:
                    raise
                connection.close()
                self._prepare()
                return fn(*args, **kwargs)
        return await asyncio.get_running_loop().run_in_executor(self._pool, call)

    def close(self):
        self._pool.submit(lambda: connection.close()).result()  # looked up on the worker thread: its own connection
        self._pool.shutdown(wait=True)
