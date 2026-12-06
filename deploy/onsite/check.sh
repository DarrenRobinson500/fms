#!/bin/sh
# keepalived's health check: is this server fit to be the active one? Its own Postgres, Redis and web server
# must answer (not the ones at the virtual address, which are the active server's).
cd "$(dirname "$0")/../.."
c="docker compose -f docker-compose.onsite.yml exec -T"
$c db pg_isready -q -h 127.0.0.1 -U postgres -d fleet || exit 1
[ "$($c redis redis-cli -h 127.0.0.1 PING)" = PONG ] || exit 1
curl -fs --max-time 2 -o /dev/null http://127.0.0.1:8080/health/ || exit 1
