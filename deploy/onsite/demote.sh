#!/bin/sh
# keepalived runs this when this server gives up the virtual address. It only stops what must run once:
# the database is never demoted automatically (a former primary is rebuilt as a standby by hand, README),
# so that a server coming back can never take writes alongside the one that replaced it.
set -u
cd "$(dirname "$0")/../.."
logger -t fms-demote "stopping the bridge and Celery beat"
docker compose -f docker-compose.onsite.yml exec -T app supervisorctl stop vdabridge celery-beat
