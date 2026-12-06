#!/bin/sh
# Run once by the Postgres image when the primary's data directory is first created: a role for the standby
# to stream with, allowed in from the peer server only.
set -e
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD '$FMS_REPLICATION_PASSWORD';"
echo "host replication replicator $FMS_PEER/32 scram-sha-256" >> "$PGDATA/pg_hba.conf"
