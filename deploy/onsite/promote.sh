#!/bin/sh
# keepalived runs this when this server takes the virtual address (it became the active one).
# The order matters: the database and Redis must accept writes before the bridge and fleetcore lean on them.
# fleetcore needs nothing here: it is already running and takes the advisory lock once the database answers.
set -u
cd "$(dirname "$0")/../.."
log() { logger -t fms-promote "$*"; echo "fms-promote: $*"; }

if [ "$(docker compose -f docker-compose.onsite.yml exec -T db psql -U postgres -tAc 'SELECT pg_is_in_recovery()')" = t ]; then
  log "promoting the Postgres standby"
  docker compose -f docker-compose.onsite.yml exec -T -u postgres db pg_ctl promote -w -t 15 -D /var/lib/postgresql/data/pgdata
fi
log "making Redis the master"
docker compose -f docker-compose.onsite.yml exec -T redis redis-cli REPLICAOF NO ONE
log "starting the bridge and Celery beat"
docker compose -f docker-compose.onsite.yml exec -T app supervisorctl start vdabridge celery-beat
log "done"
