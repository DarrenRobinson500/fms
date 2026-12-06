# The on-site server pair

The live fleet runs on two servers on site, one active and one standby, so that robots keep working if one fails
or the internet link drops (FMS-NFR-05, 06; build spec section 10). This is the runbook. One server is enough
until the first customer site.

## How it fits together

- Both servers run `docker-compose.onsite.yml`: Postgres, Redis, Mosquitto and the app (web, Celery worker,
  fleetcore; the bridge and Celery beat only on the active server).
- keepalived (`keepalived.conf`) keeps one virtual address on the active server. Robots, browsers and every
  FMS process use that address, so after a failover they reach the new active server without changing anything.
- Postgres on the standby streams from the active one. Redis on the standby is a replica of the active one.
- fleetcore runs on both servers, but only the one holding the Postgres advisory lock acts (build spec rule 5).

## What happens when the active server fails

1. keepalived on the standby hears no advert for about 3 s (or the active server's own check fails three times,
   6 s) and takes the virtual address.
2. `promote.sh` promotes the Postgres standby, makes Redis the master and starts the bridge and Celery beat.
3. fleetcore on the standby takes the advisory lock as soon as the promoted database answers (it tries every
   second), restores traffic's reservations from Redis and carries on.
4. Robots reconnect to Mosquitto at the virtual address. Meanwhile, having had no heartbeat for 3 s, each one
   finished the edge it was on and waited at the next node (ICD); they carry on once heartbeats return.

Expected: about 3 s to notice, 1 to 2 s to promote, up to 1 s for the lock, a few seconds for robots to reconnect:
well inside the 30 s of FMS-NFR-06. When only fleetcore fails (the process dies or hangs) and the server is
fine, the other server's fleetcore takes over without any of the above: within a second if it died, within
`FLEET_LOCK_IDLE_TIMEOUT_S` (5 s) and a second if it hung. Those two cases are tested end to end
(`apps/fleetcore/tests/test_failover_live.py`); the whole-server case has not been run, as development has one
machine (CONVENTIONS 112).

## Setting up the pair

On both servers: Docker with the compose plugin, keepalived, the code at `/opt/fms`, and
`deploy/onsite/env.onsite.example` copied to `/opt/fms/.env.onsite` and filled in (`FMS_ROLE=primary` on A,
`standby` on B). Put Mosquitto's `mosquitto.conf`, CA, certificate and key in `deploy/onsite/mosquitto/`.

1. Server A: `docker compose -f docker-compose.onsite.yml up -d`, then `docker compose -f docker-compose.onsite.yml
   exec app python manage.py migrate`.
2. Server B, the database: start Postgres once to create the volume, stop it, empty its data directory and
   copy A's:

   ```
   docker compose -f docker-compose.onsite.yml run --rm --entrypoint sh db -c \
     'rm -rf /var/lib/postgresql/data/pgdata && pg_basebackup -h <A> -U replicator -D /var/lib/postgresql/data/pgdata -R -X stream -P'
   ```

   `-R` makes it a standby of A. Then `docker compose -f docker-compose.onsite.yml up -d` on B.
3. Both: install `keepalived.conf` (A: `priority 150`; B: `priority 100`; set the interface, address and
   password) and start keepalived. A takes the virtual address and runs `promote.sh`.
4. Check: `SELECT client_addr, state FROM pg_stat_replication;` on A shows B streaming; `redis-cli INFO
   replication` on B shows it connected; `/health/` at the virtual address names a fleetcore instance on A.

## After a failover

The failed server must not simply come back as it was: its Postgres would take writes alongside the new primary.
keepalived will not move the address back (`nopreempt`), and `demote.sh` never touches the database. Once the
cause is fixed, rebuild it as the new standby: set `FMS_ROLE=standby` and `FMS_PEER` to the now active server,
then repeat step 2 against that server, and start keepalived. The roles have swapped; that is fine.

## Testing a failover

Out of hours, with robots parked: stop keepalived on the active server (`systemctl stop keepalived`). Watch
`/health/` at the virtual address change instance and the robots carry on. Then rebuild the stopped server as
above. Record the time from stopping to the new instance in the site log.
