# Fleet

The Fleet Management System (FMS): plans, dispatches and supervises up to 20 autonomous mobile robots on one site, for transport and UV disinfection. It is built in slices (S0 to S11) from `docs/FMS Build Spec for Claude Code.md`, on blue's stack and conventions. `CONVENTIONS.md` says what is copied from blue, what differs and why.

## Running it

You need Python 3.12, Node 22 with pnpm, and Docker Desktop.

Once per clone:

```bash
python -m venv .venv
.venv/Scripts/activate            # or: source .venv/bin/activate
pip install -r requirements.txt
pnpm install
cp .env.example .env              # then set ADMIN_PASSWORD
git config core.hooksPath .githooks
```

Then, with the virtual environment active, one command starts everything:

```bash
pnpm dev
```

That starts Postgres, Redis and Mosquitto in Docker (`docker-compose.dev.yml`), applies migrations, and runs Django (ASGI, port 8100), the Celery worker and beat, `vdabridge`, `fleetcore`, and the front ends. After pulling new requirements, run `pip install -r requirements.txt` again (S3 added `pydantic`, `aiomqtt` and `redis`).

The first time, seed the functions (Requester, Fleet operator, Infection control, Site admin, Maintenance) and create the administrator from `ADMIN_EMAIL` and `ADMIN_PASSWORD`:

```bash
python manage.py seed_core
```

| Address | What |
| --- | --- |
| http://localhost:5277/auth/ | Sign in |
| http://localhost:5278/operator/ | Operator screen |
| http://localhost:5280/site/ | Site setup: sites, floors, stations, maps, robots (live), robot models, the simulator |
| http://localhost:5279/coreadmin/ | People: people, functions and what they may do, the audit log |
| http://localhost:8100/admin/ | Django admin |
| http://localhost:8100/health/ | Health, with the latest migration per app |

Ports are chosen so the FMS runs alongside blue: Postgres on 5434, Django on 8100, Vite on 5277 to 5280. Redis is on 6379 and Mosquitto on 1883.

`pnpm services:stop` stops the containers; `pnpm services:reset` also deletes the database.

## Testing

```bash
python manage.py test             # Django (needs Postgres, Redis and Mosquitto: pnpm services)
pnpm test                         # front ends (Vitest)
pnpm lint                         # front ends (ESLint)
```

The pre-push hook runs all three, plus a check for missing migrations, and blocks the push if any fail.

## Layout

| Folder | What |
| --- | --- |
| `fleet/` | Project package: settings, URLs, ASGI, Celery |
| `apps/` | Django apps, one per area: `core` (people, functions, audit log), `site` (sites, floors, stations), `robot` (robot models, robots, events, live state), `map` (map versions, route graph, zones, checks), `bridge` (VDA 5050 and MQTT), `fleetcore` (the control service), `sim` (the robot simulator); the rest as their slices arrive |
| `frontend/` | pnpm workspace: `auth` (sign in), `operatorcore` (operator screen), `sitecore` (site setup), `coreadmin` (people), `shared` (sign-in, the shared header, colours) |
| `scenarios/` | Simulator scenarios (YAML) |
| `docs/` | The FMS specification and the build spec |

## Who may do what

Each person holds functions (roles). A function opens apps (read their pages) and may hold permissions to change one kind of record; both are set on the People app's Functions page, by an administrator only. `apps/core/tests/test_permissions.py` holds the table of what each seeded function may do.

Every change made through the API is written to the audit log (`core_audit_log`) in the same transaction, and the log cannot be changed or deleted, even directly in the database. The Django admin is read-only for the same reason: changes there would not be audited.

## Maps

Each floor has map versions. A draft starts from a ROS map upload (the YAML and the PGM or PNG) or as a copy of another version; its route graph and zones are edited on the Maps page as one JSON document (`fleet-route-graph/1`), or node by node through `/api/map/versions/<id>/nodes/`, `edges/` and `zones/`. Publishing runs the checks: errors block it, and warnings must be acknowledged. A published version never changes again; the floor's current version is a pointer, moved by publishing and by rolling back to an earlier version. A version that changes zones must be published by someone who did not edit it. Editing drafts needs `site.maps`; publishing and rolling back need `site.map_publish` (Site admin and Fleet operator).

## Robots

Robots speak VDA 5050 2.x over MQTT, on `uagv/v2/<manufacturer>/<serial>/<topic>`. A robot is registered on the Robots page by its manufacturer and serial; messages from robots that are not registered are dropped and listed there.

- `vdabridge` (`manage.py run_vdabridge`) checks every message against its schema, keeps each robot's live state in Redis, and writes events (coming online, going offline, state snapshots every 10 s and on every change, errors, refused messages) to `robot_event`. It also publishes what fleetcore sends.
- `fleetcore` (`manage.py run_fleetcore`) runs once: a second copy stands by until the first stops. It sends `fmsHeartbeat` to every robot once a second, and marks a robot offline after 2.5 s without a valid message.
- `/health/` shows which fleetcore is active and how long since its last tick.
- Robots must send `state` or `visualization` at least twice a second. Recorded example messages, good and bad, are in `apps/bridge/samples/`.

## Simulator

Virtual robots for development and tests (FMS-DEV-05). Each speaks VDA 5050 over MQTT exactly as a physical robot does, so the FMS treats it as one; it drives the route graph, uses and charges its battery, docks, runs its lamp with its own interlocks, and reports obstacles as change candidates. A scenario in `scenarios/` sets out the floor, the robot models, the robots and a script of orders, faults and obstacles; see `apps/sim/scenario.py` for the format.

```bash
python manage.py run_sim --scenario twenty_robots --headless             # alone, as fast as it can
python manage.py run_sim --scenario twenty_robots --speed 20             # live, with pnpm dev running
python manage.py run_sim --scenario faults_and_changes --seed 3 --duration 60
```

A live run first makes the scenario's site, floor, published map and robots (manufacturer `fleetsim`), then its robots appear on the Robots page. Faster than real time needs `FLEET_CLOCK=shared` in `.env` (it is in `.env.example`; restart `pnpm dev` after adding it), so fleetcore's heartbeat and watchdog follow the simulator's clock. On site it stays `wall`. The same seed gives the same headless run: the result's `trace_sha256` says so. Runs can also be started and stopped on the Simulator page (`site.simulations`), carried out by the Celery worker.

## Deploying

`Dockerfile` builds one image: the front ends are built with Node, then Django, Celery worker and beat run under supervisord, as in blue. The on-site server pair and the AWS simulation environment come in later slices.

## Slice log

| Slice | What it added |
| --- | --- |
| S0 Skeleton | Project, settings and environment handling from blue; dev stack (Postgres, Redis, Mosquitto) and `pnpm dev`; Celery on blue's database broker; ASGI with Channels; users and staff profiles with token sign-in (`/api/auth/login/`, `logout/`, `me/`); `seed_core`; `/health/`; sign-in and operator shell front ends; pre-push hook; Dockerfile |
| S1 Core and site | Functions, app access and permissions from blue's CoreAdmin; the People app (people, functions, audit log); an append-only `core_audit_log` written with every change; sites, floors and stations with the sitecore front end |
| S2 Map service | Robot models with their traversability profile; map versions per floor from ROS grids; route graph and zones; checks (grid, connectivity, keep-out zones, per-model reachability); publish with acknowledged warnings and a second approver for zone changes; published versions locked by triggers; rollback by moving the current pointer; Maps and Robot models pages |
| S3 Robots and bridge | Robots with maintenance and an append-only event log; VDA 5050 2.x messages checked with pydantic; `vdabridge` (MQTT to and from Redis); live state in Redis; `fleetcore` with the one-instance lock, heartbeat and watchdog (offline within 3 s); recorded sample messages; Robots page with live state |
| S4 Simulator | Virtual VDA 5050 robots (kinematics, battery, docking, lamp and its interlocks, faults, change candidates); YAML scenarios; seeded, repeatable headless runs; live runs over MQTT faster than real time on a shared clock; `run_sim`, `/api/sim/` and the Simulator page |
