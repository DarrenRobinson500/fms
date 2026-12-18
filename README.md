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

It first closes any of this project's dev servers still holding ports 5277 to 5281 or 8100 (`scripts/free_dev_ports.mjs`), including a `pnpm dev` running in another terminal. If another program holds one, it stops and names it.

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
| http://localhost:5281/docs/ | Documents: procedures and instructions, their versions and comments |
| http://localhost:8100/admin/ | Django admin |
| http://localhost:8100/health/ | Health, with the latest migration per app |

Ports are chosen so the FMS runs alongside blue: Postgres on 5434, Django on 8100, Vite on 5277 to 5281. Redis is on 6379 and Mosquitto on 1883.

`pnpm services:stop` stops the containers; `pnpm services:reset` also deletes the database.

## Testing

```bash
python manage.py test             # Django (needs Postgres, Redis and Mosquitto: pnpm services)
pnpm test                         # front ends (Vitest)
pnpm lint                         # front ends (ESLint)
```

The pre-push hook runs all three, plus a check for missing migrations, and blocks the push if any fail.

The traffic acceptance runs (8 simulated hours each of `crossing_paths` and `narrow_corridor`, about 15 minutes) are skipped unless asked for. Give them their own test database so they can run beside the normal suite:

```bash
DB_NAME=fleet_soak FLEET_SOAK=1 python manage.py test apps.traffic.tests.test_scenarios --noinput
```

The four-floor week (Gate A) runs the same way, about 5.5 hours; keep the laptop awake and Docker running. How often to run it: decision 139 in CONVENTIONS.md.

```bash
DB_NAME=fleet_week FLEET_SOAK=1 python manage.py test apps.sim.tests.test_week.WeekTest.test_seven_days --noinput
```

## Layout

| Folder | What |
| --- | --- |
| `fleet/` | Project package: settings, URLs, ASGI, Celery |
| `apps/` | Django apps, one per area: `core` (people, functions, audit log), `site` (sites, floors, stations), `robot` (robot models, robots, events, live state), `map` (map versions, route graph, zones, checks), `bridge` (VDA 5050 and MQTT), `fleetcore` (the control service), `sim` (the robot simulator), `mission` (missions, intake, allocation, dispatch), `telemetry` (event log, KPIs, export), `docs` (documents); the rest as their slices arrive |
| `frontend/` | pnpm workspace: `auth` (sign in), `operatorcore` (operator screen), `sitecore` (site setup), `coreadmin` (people), `docscore` (documents), `shared` (sign-in, the shared header, colours) |
| `scenarios/` | Simulator scenarios (YAML) |
| `docs/` | The FMS specification and the build spec |

## Who may do what

Each person holds functions (roles). A function opens apps (read their pages) and may hold permissions to change one kind of record; both are set on the People app's Functions page, by an administrator only. `apps/core/tests/test_permissions.py` holds the table of what each seeded function may do.

Every change made through the API is written to the audit log (`core_audit_log`) in the same transaction, and the log cannot be changed or deleted, even directly in the database. The Django admin is read-only for the same reason: changes there would not be audited.

## Maps

Each floor has map versions. A draft starts from a ROS map upload (the YAML and the PGM or PNG) or as a copy of another version; its route graph and zones are drawn on the Sites page or edited there as YAML, written as a simulator floor writes its graph and checked as you type (`apps/map/graph_yaml.py`), or through the API as one JSON document (`fleet-route-graph/1`) or node by node through `/api/map/versions/<id>/nodes/`, `edges/` and `zones/`. Publishing runs the checks: errors block it, and warnings must be acknowledged. A published version never changes again, and a draft identical to it is made for the next changes; the Sites page shows the last superseded version, the published one and the draft as tablets, with a Publish button beside the draft for those who may. The floor's current version is a pointer, moved by publishing and by rolling back to an earlier version. A version that changes zones must be published by someone who did not edit it. Editing drafts needs `site.maps`; publishing and rolling back need `site.map_publish` (Site admin and Fleet operator).

A floor can also have a floor plan: a picture (PNG or JPEG) shown behind its stations, nodes and zones. Add it on the Sites page (Floor image, under the map) and give its width or its height; the other is worked out. Only people see it; robots use their scan. A floor not scanned yet can start a draft without a scan, but it cannot be published until the scan is in. The route graph is drawn on the map on the Sites page (turn on Edit, beside the map's title): Draw places nodes and joins them, Select changes, moves and deletes them and makes a node a station, and the YAML follows. With Edit on, the buttons under the map show the YAML with the checks (YAML), a robot's scan (Scan) and a ROS map upload (Reload map), and Show all versions, beside the tablets, lists every version, with Roll back, Delete draft and Simulate this floor for the one selected.

A robot can scan a floor for a draft from the Sites page (Scan, under the draft's map with Edit on): choose a robot standing on the floor and whether it explores by itself or is driven with its joystick, and optionally mark on the map where it stands and which way it faces. A person stays with it; the FMS never steers it. The live view shows the map so far, the robot, its trail coloured by Wi-Fi signal and its progress, with Resume exploring, Finish and Throw away. On Finish the robot uploads its map into the draft, which keeps its route graph (ICD DOC-0002, Scanning a floor; CONVENTIONS 157). Simulated robots scan too, so this can be tried with any scenario running. On a floor with a published map, Scan re-scans it by default (ICD Draft 6): the robot starts from where it is on that map, so there is nothing to mark, and afterwards the changes it found are listed and drawn on the map (new walls or objects in red, ones gone in blue), each to accept or reject; the draft's grid is the map with the accepted ones (`apps/map/compare.py`). Scan from scratch is still there for a floor that has been rebuilt.

**Map changes** (FMS spec 5). Robots report what they see that the map does not have (topic `mapChanges`); fleetcore groups the reports into changes and classifies them by how long they persist: a person passing is ignored, a trolley left for a while narrows or closes the edges it stands in until a robot sees the place clear, and something there for a day, seen by two robots, is proposed on the Sites page (a floor's **Map changes** button, under its map) with its evidence and a before and after view. Approving it (`site.map_publish`) publishes a new version with the change made, after the usual checks; queued missions it makes impossible are rejected. A hazard (a spill) closes its edges at once until someone clears it (`site.maps` or `operator.mission_control`). Open changes are drawn on the operator map. Thresholds are in `FLEET_MAP_CHANGES` (see `apps/map/changes.py`).

New maps reach robots only when each is idle: `downloadMap` and `enableMap`, signed with `FLEET_MAP_SIGNING_KEY` (set it outside development; robots get the public key from `/api/map/signing-key/`). Every edge is kept observed: an idle robot patrols edges unobserved for most of `FLEET_MAP_MAX_UNOBSERVED_S` (7 days) instead of parking, and gives way to any real mission (`/api/map/floors/<id>/staleness/`).

## Robots

Robots speak VDA 5050 2.x over MQTT, on `uagv/v2/<manufacturer>/<serial>/<topic>`. A robot is registered by its manufacturer and serial, from any site's Robots row on the Sites page; messages from robots that are not registered are dropped and listed there. The Robots row, first under each site, lists the robots on its floors (the floor of the map version each runs on) with its model and floor; a click shows where it is on that floor, and Maintenance takes it out of service.

- `vdabridge` (`manage.py run_vdabridge`) checks every message against its schema, keeps each robot's live state in Redis, and writes events (coming online, going offline, state snapshots every 10 s and on every change, errors, refused messages) to `robot_event`. It also publishes what fleetcore sends.
- `fleetcore` (`manage.py run_fleetcore`) runs once: a second copy stands by until the first stops. It sends `fmsHeartbeat` to every robot once a second, and marks a robot offline after 2.5 s without a valid message.
- `/health/` shows which fleetcore is active and how long since its last tick.
- Robots must send `state` or `visualization` at least twice a second. Recorded example messages, good and bad, are in `apps/bridge/samples/`.

## Missions

A mission asks for a transport (a payload from a source station to a destination) or a simple UV clean (the lamp on at a station for a time). Ask through `POST /api/mission/missions/` with `operator.missions` (Requester, Fleet operator, Infection control, Site admin):

```json
{"kind": "transport", "source": 12, "destination": 17, "priority": "high", "mass_kg": 4,
 "latest_delivery": "2026-12-04T03:30:00Z", "window_hard": false}
```

Intake (FMS-TRN-01) records every request, then queues it (201) or rejects it with a code and a reason (422): an unknown, inactive or wrong-kind station, the same station twice, different floors, nothing on the map, no robot able to do it or carry it, unreachable, a UV station in a UV-prohibited zone, or a time window that is wrong or cannot be met. `apps/mission/intake.py` lists the codes.

fleetcore's dispatcher then, once a second: allocates queued missions to free robots (travel time, priority-weighted lateness and battery; greedy, then optimised within 2 s), hands each robot its route through traffic management, follows the mission through its lifecycle from what the robot reports, puts a mission back in the queue if its robot faults before loading, and parks robots left idle on a station. Every status change is in the append-only `mission_status_log`.

A robot with several compartments (`compartments` on its model) can carry several transport missions from one source in one trip, a mission in each compartment, dropping them in turn: the dispatcher adds queued missions from the same source to the one it allocates while that costs less than sending them separately, the windows hold and the battery will do it, and puts the drops in the cheapest order. It never waits for more work. Items are taken out by hand at each destination. If one mission of a run is cancelled or its robot faults, the rest go on (`apps/mission/runs.py`, CONVENTIONS 116 to 119).

You may cancel your own missions (`POST .../missions/<id>/cancel/` with a reason); with `operator.mission_control` (Fleet operator, Site admin) anyone's, and change priority (`.../priority/`). Cancelling a mission under way stops its robot.

## Traffic

fleetcore keeps robots apart (`apps/traffic`, FMS spec 9). Five times a second each robot with a route reserves what is ahead of it: nodes (one robot each), edge directions (one robot each), and corridors, runs of edges too narrow to pass on (one robot, whichever way it goes). It holds at least 10 s of travel and ends where it may stop: never inside a corridor, on its mouth, or in a no-stopping zone. A robot's order releases only what it has reserved, the rest is sent as horizon, and VDA 5050 order updates release more as it is reserved. Corridors go by priority, then first come, first served.

**Lanes.** A path wide enough for two robots to pass (twice the widest robot plus 0.4 m: 1.6 m for 0.6 m tugs) is driven keeping left: each robot is sent a quarter of the path's width to the left of its centre line, and where it turns, to where its two lanes meet. A waypoint along such an aisle (joined to exactly two others, both by wide two-way paths) has a lane each way, so robots going opposite ways pass there and on the paths between such points, while robots going the same way follow one another. Junctions, stations and the ends of aisles stay one robot at a time, so robots pass in aisles and take turns at crossings: an aisle needs a point along it for robots to pass on it (the grid floors have one halfway along each aisle). Maps draw each path as wide as it is.

A robot that cannot reserve waits for whoever holds what it needs. When robots wait on each other in a loop for 2 s, that is a deadlock: the lowest-priority robot that can move goes to the nearest place out of the others' way (a passing place, the end of a spur, or back along its path), waits there for them to pass, and carries on. Each is recorded in `traffic_deadlock`; one unresolved for 60 s, or a robot kept waiting 10 minutes for any reason, raises an alert on the operator screen. An idle robot in the way is asked to move aside. A robot whose link is lost keeps all it holds (FMS-TRF-07) until it is back or an operator releases it: `POST /api/traffic/robots/<id>/release/` with a reason, needing `operator.traffic` (Fleet operator, Site admin), only for an offline robot. `GET /api/traffic/reservations/` shows who holds what, the time windows and who waits for whom, mirrored by fleetcore to Redis. Corridor grants are kept in `traffic_lock`.

Not yet: room exclusion round an irradiating UV robot (FMS-TRF-08), doors and lifts, and congestion-based routing (CONVENTIONS decision 55).

## Charging

Each robot model has a battery, what it draws (standing, driving, lamp), a charging rate and its charge levels, set in its document on the Robot models page: by default charge when idle below 60%, must charge below 25%, critical below 15%, and a 15% reserve (FMS spec 10). fleetcore's dispatcher, once a second:

- gives a robot a mission only if, after it and the trip to the nearest charger, it would still have its reserve (energy is predicted from the model's draw and the travel time, on the high side);
- sends a robot below must-charge to charge as soon as it is free, and gives it no mission until then; one below critical gives back a mission it has not started and goes at once, and raises a critical alert;
- sends a robot idle for 10 s below 60% to charge rather than park; while missions are waiting, no more than half the robots in service charge for opportunity at once (`FLEET_PEAK_CHARGING_FRACTION`);
- charges to 98%, but a robot already above 60% on a charger is offered for missions, and taking one ends the charge.

A charge is a mission of kind `charge`, requested by the FMS itself, through `to_charger` and `charging`; it reserves its charger (one charge per charger, enforced by the database) and shows on the operator screen like any mission. A robot that must charge and finds every charger taken makes one charging only for opportunity give way. Idle robots that need no charge park at the free space nearest, on average, to where missions began in the last two hours.

Not yet: battery health, swap stations and quick charging (CONVENTIONS decision 74).

## Operator screen

The operator app (`frontend/operatorcore`, `/operator/`) has six pages, with a red **Stop fleet** button on every one:

- **Map**: one floor at a time (Simulation's Results view says which floor each run is on), live over the WebSocket `/ws/fleet/<floor_id>/?token=<token>`. The grid, zones, route graph and stations; each robot drawn to size on its heading, in its own colour (shown beside its name in the list; hover for the name); its route ahead (solid where released, dashed for the horizon) and what it has reserved. Beside it the floor's robots (state, battery, mission and where it goes, whom each is waiting for), its active missions (where each goes, status, robot, or waiting for one) and the open alerts.
- **Missions**: active or ended missions on the floor; ask for a transport or a UV clean; cancel with a reason.
- **Robots**: every robot's live state; resume one after a fleet stop.
- **Alerts**: open or all; acknowledge. An alert about a condition (a robot offline or faulted, kept waiting 10 minutes, a deadlock unresolved for 60 s, fleetcore halted, a fleet stop) clears itself when the condition ends; one about an event (a mission failed) clears when acknowledged.
- **Events** and **KPIs**: the event log and the daily KPIs (see Telemetry).

**Fleet stop** (FMS-SAF-08). `POST /api/fleet/stop/` sends `startPause` to every robot at once (and `stopIrradiation` to any with its lamp on), with no question asked; in tests all 20 robots report paused within a quarter of a second. fleetcore keeps them stopped: it repeats the stop each second, sends no new orders and leaves their missions and reservations where they are. While any robot is stopped a banner shows on every page. Resuming is deliberate, with a reason: per robot (`POST /api/fleet/robots/<id>/resume/`, the Robots page) or per floor (`.../floors/<id>/resume/`, the banner); work then carries on where it stopped. Fleet operators, site admins, infection control and maintenance may stop the fleet (`operator.fleet_stop`); fleet operators and site admins may resume (`operator.fleet_resume`). `GET /api/fleet/status/` shows who is stopped; every stop and resume is in `fleet_command` and the audit log.

The stop on screen is not a safety system: each robot's own emergency stop and lamp interlocks are what keep people safe (FMS spec 11.1).

## Telemetry

**Event log** (FMS spec 14.1). One timeline, newest first, read from the records the FMS already keeps: each mission status change, robots coming online and going offline, their errors and maintenance, the state changes worth reading (emergency stop, protective field, lamp, charging, pause, mode), exclusive locks and deadlocks, map changes and published versions, and what people did (the audit log, for those who work everywhere). The 10-second state snapshots in which nothing of that changed are left out. `GET /api/telemetry/events/?floor=&source=mission,robot,traffic,map,audit&robot=&mission=&before=&limit=`; the operator app's Events page.

**Daily KPIs** (FMS spec 14.2), per floor and per day of the site's own calendar, in `telemetry_kpi_daily`: deliveries, on-time %, median and 95th percentile time to deliver, deliveries per robot-hour and failed %; UV rooms completed, time per room and lamp-on time; robot-hours, availability, utilisation, charging time, distance, faults, faults per 100 km and time to recover; operator interventions; hazards raised, changes approved, proposals waiting and staleness; time waiting for locks, deadlocks resolved and the resources waited for longest. Each is worked out from the records (`apps/telemetry/kpis.py` says how) at 00:15 each night for the day before, or again on request (`POST /api/telemetry/kpis/compute/`, the KPIs page's Work out again). `GET /api/telemetry/kpis/?floor=&from=&to=`.

**Nightly export** (00:45). The day's KPIs, missions, status log, robot events, locks, deadlocks, map changes and audit log, one gzipped CSV each, with a manifest of row counts and SHA-256s, in `media/exports/<date>/`. With `SNOWFLAKE_*` set in `.env` they are loaded into Snowflake, replacing that day's rows; without, the files are still written and the export says Snowflake is not set up. Every export, and any failure with its error, is listed on the KPIs page (`GET /api/telemetry/exports/`; an administrator may run one: `POST` with a date).

The simulator keeps its own ground truth (distance, charging and fault time, every drop), so a seeded run checks the KPIs against what really happened (`apps/telemetry/tests/test_ground_truth.py`; `FLEET_SHOW_KPIS=1` prints both).

Not yet: deleting raw telemetry after 30 days, and the replay tool (FMS-AUD-02) (CONVENTIONS decision 109).

## Simulator

Virtual robots for development and tests (FMS-DEV-05). Each speaks VDA 5050 over MQTT exactly as a physical robot does, so the FMS treats it as one; it drives the route graph, uses and charges its battery, docks, runs its lamp with its own interlocks, and reports obstacles as change candidates. A scenario in `scenarios/` names its floor (`scenarios/floors/`) and robot models (`scenarios/robot_models/`), each defined in a file of its own, and sets out the robots, the workload and a script of orders, faults and obstacles; see `apps/sim/scenario.py` for the format.

**Simulation page** (Site setup), one menu item with three views: **Definition** (below), **Run** (the live run going now, on the operator map framed in the page: its Stop simulation, speed and clock work there; Run on Definition turns to it) and **Results** (each run and how it went). Old addresses `/site/scenarios` and `/site/simulator` lead to Definition and Results. Definition has one list of scenarios, by name: those made on the site and the library's (the files in `scenarios/`, the tests' own), marked "library" and read-only in the FMS. A scenario made on the site is written in the page's YAML editor, which checks it as you type (problems underlined on their lines) and draws its floor and sums up the workload beside it; each has numbered versions: a draft, which saves itself and can be run as it is, and published versions that never change (typing into a published version starts the next draft; a draft can be discarded). Its floor is a floor of the Sites page (`floor: Site / Floor`; the name in the text links to it there): a draft scenario runs on the floor's changed draft map, if it has one; a published scenario keeps the published map it was published with. Above the editor, the floor can be chosen from a list and robots added (model, how many, and where each starts, from the floor's nodes): each choice is written into the text. In the editor, the list of floors, robot models or nodes opens by itself on the value of `floor:`, `model:`, `node:` or `nodes: [...]` (Ctrl+Space opens it anywhere). Every run uses the published version of each robot model it names, keeps the whole world it ran, and the Results view marks runs that used a draft. Copy a library one to change it; download a site one to add it to the library. A scenario may only name a site of its own (the simulator never touches a real site).

**Robot models page** (Site setup): one set of robot models, the specifications real robots run on and scenarios name by key (CONVENTIONS 159). Each model is a YAML document with versions: click a model's row for its versions, YAML (checked as you type) and Publish. Publishing writes the model the fleet uses and starts an identical draft; a published version never changes. The last row of the table starts a new model as a draft. Charge levels are a quick change, published at once with a reason. The library's models (`scenarios/robot_models/`) are listed read-only. Download all gives every published model in one YAML file. A run reads models and never changes them.

**Floors for scenarios.** A scenario runs on a floor of the Sites page, named `floor: Site / Floor` (CONVENTIONS 160). A run copies that floor's map (the grid, cell for cell, its route graph, zones and stations) into the scenario's own site, so the real floor is never changed. A draft scenario runs on the floor's draft map if it has been changed, so a floor can be tried before it goes live; a published scenario keeps the published map it was published with. On the Sites page, with Show all versions on, *Try this floor in a scenario* starts a draft scenario on it. The library's floors (`scenarios/floors/`) are made into real floors the first time the library is read, on sites named `Library <key>` (the four week floors on `Library week`), and are changed on the Sites page like any other; a library scenario names one by its key (`floor: small_loop`). See `apps/sim/floors.py`.

**Workloads and run options.** A mission generator picks random pairs of `stations` or weighted `routes`. A run may use fewer robots and a mission rate multiplier; ticked runs can be compared side by side, path by path.

**Site files** (Export and Import on a site's panel of the Sites page). A site's floors, stations and route graphs export as one YAML file. Importing one is a plan, then an apply of exactly that plan; it adds and updates, never deletes, never publishes a map (a changed route graph becomes a draft) and never touches robots (`apps/site/site_file.py`).

**Run report.** Each live run's row shows its robots, time simulated, missions closed, efficiency (the loaded trips' time on an empty floor over the time they took) and time lost to congestion; choosing a run shows each path's trips with their shortest, average and longest times (`apps/sim/report.py`).

```bash
python manage.py run_sim --scenario twenty_robots --headless             # alone, as fast as it can
python manage.py run_sim --scenario twenty_robots --speed 20             # live, with pnpm dev running
python manage.py run_sim --scenario faults_and_changes --seed 3 --duration 60
python manage.py run_sim --scenario hundred_missions --duration 1800      # 100 transport missions, with pnpm dev running
python manage.py run_sim --scenario crossing_paths --duration 1800        # traffic: crossings on a grid
python manage.py run_sim --scenario narrow_corridor --duration 1800       # traffic: one corridor, both ways
```

The simulator referees: every step it checks each pair of robots for outlines that overlap, and the result gives `collisions` (with a log of where and when) and `longest_hold_s`, the longest any robot was held up by another's body. A scenario can mark passing places with `passing:` on its floor.

A scenario's `missions:` are asked of the FMS through intake during a live run, as an API client would; headless runs skip them. Live runs with the FMS in the loop are limited by the bridge: ten robots keep up at 10x, not at 20x. If live state falls more than 5 s behind, the dispatcher leaves those robots alone and logs a warning.

A live run first makes the scenario's site, floor, published map and robots (manufacturer `fleetsim`), then its robots appear in its site's Robots row on the Sites page. Faster than real time needs `FLEET_CLOCK=shared` in `.env` (it is in `.env.example`; restart `pnpm dev` after adding it), so fleetcore's heartbeat and watchdog follow the simulator's clock. On site it stays `wall`. The same seed gives the same headless run: the result's `trace_sha256` says so. Runs can also be started live with Run on the Scenarios page, and are shown, stopped and compared in Simulation's Results view (`site.simulations`), carried out by the Celery worker. A run that has ended can be deleted there (`DELETE /api/sim/runs/<id>/`, kept in the audit log); a running one must be stopped first. While a live run is going, the operator map shows **Stop simulation** and, with `FLEET_CLOCK=shared`, its **Speed** (0.5x to 50x): changing it (`POST /api/sim/runs/<id>/speed/`, audited) takes effect at once, time going on from where it is.

## Deploying

`Dockerfile` builds one image: the front ends are built with Node, then Django, Celery worker and beat, the bridge and fleetcore run under supervisord, as in blue.

On site the live fleet runs on an active/standby pair of servers (`docker-compose.onsite.yml`, with a keepalived virtual address): see `deploy/onsite/README.md` for how it fits together, setting it up and what to do after a failover. fleetcore runs on both servers and only the holder of the Postgres advisory lock acts; a standby takes over within a second if the active one dies and within about 5 s if it hangs (FMS-NFR-06: under 30 s). The AWS simulation environment comes later.

## Slice log

| Slice | What it added |
| --- | --- |
| S0 Skeleton | Project, settings and environment handling from blue; dev stack (Postgres, Redis, Mosquitto) and `pnpm dev`; Celery on blue's database broker; ASGI with Channels; users and staff profiles with token sign-in (`/api/auth/login/`, `logout/`, `me/`); `seed_core`; `/health/`; sign-in and operator shell front ends; pre-push hook; Dockerfile |
| S1 Core and site | Functions, app access and permissions from blue's CoreAdmin; the People app (people, functions, audit log); an append-only `core_audit_log` written with every change; sites, floors and stations with the sitecore front end |
| S2 Map service | Robot models with their traversability profile; map versions per floor from ROS grids; route graph and zones; checks (grid, connectivity, keep-out zones, per-model reachability); publish with acknowledged warnings and a second approver for zone changes; published versions locked by triggers; rollback by moving the current pointer; Maps and Robot models pages |
| S3 Robots and bridge | Robots with maintenance and an append-only event log; VDA 5050 2.x messages checked with pydantic; `vdabridge` (MQTT to and from Redis); live state in Redis; `fleetcore` with the one-instance lock, heartbeat and watchdog (offline within 3 s); recorded sample messages; Robots page with live state |
| S4 Simulator | Virtual VDA 5050 robots (kinematics, battery, docking, lamp and its interlocks, faults, change candidates); YAML scenarios; seeded, repeatable headless runs; live runs over MQTT faster than real time on a shared clock; `run_sim`, `/api/sim/` and the Simulation page (Definition, Run and Results; once the Scenarios and Simulator pages) |
| S5 Missions and dispatch | Missions, tasks and an append-only status log; intake with 12 rejection reasons (FMS-TRN-01); the allocator (greedy, then optimised within 2 s); VDA 5050 orders; fleetcore's dispatcher (lifecycle, faults, cancelling, parking, simple UV); `/api/mission/`; mission workloads in scenarios; 100 missions on 10 virtual robots, in tests and live |
| S6 Traffic | Reservations of nodes, edge directions and corridors with time windows; FIFO-with-priority corridor locks; release by horizon with VDA 5050 order updates; wait-for graph deadlock detection and resolution by passing place or backing off; nudging idle robots; lost-link holds and operator release (`operator.traffic`); Redis mirror and failover; `/api/traffic/`; simulator collision refereeing; crossing and corridor scenarios, 8 simulated hours each with no collisions |
| S7 Operator screen | Live map over a WebSocket feed (robots, routes, reservations, zones); missions (list, ask, cancel); robots; alerts raised by fleetcore, dispatch and traffic; fleet stop to every robot within 1 s (measured at 0.22 s for 20 robots), resume per robot or floor (`operator.fleet_stop`, `operator.fleet_resume`); `/api/fleet/` |
| S8 Charging and idle | Battery, draw and charge levels per robot model; energy prediction; charge missions reserving chargers; opportunistic, must-charge and critical levels; the assignment reserve check; staggered charging and making way; demand-weighted parking; battery alerts; an 8-hour `charging_day` with no robot below critical; run locations in the Results view and missions on the operator map |
| S9 Map changes | Change candidates from robots; clustering, passes and persistence classes; the dynamic layer narrowing and closing edges per model; approval into a new version with queued missions re-checked; signed maps sent to robots when idle; observed edges and patrols; map changes on the Sites page and on the operator map; the `moved_shelf` scenario |
| S10 Telemetry | The event log from the FMS's own records; daily KPIs per floor (transport, UV, fleet, map, traffic) in `telemetry_kpi_daily`, worked out nightly or on request; the nightly export with its manifest, loaded into Snowflake when configured; Events and KPIs pages; simulator ground truth, against which a seeded run's KPIs match |
| S11 Scale and failover | fleetcore failover with fencing (epochs) and a 5 s idle timeout on the lock, tested end to end killed (standby acting 0.05 s later) and hung (5.1 s, robots stopped at the next node); the on-site pair (`docker-compose.onsite.yml`, `deploy/onsite/`), not yet run on two servers; four floors run by one FMS (`week_level0` to `3`, 20 robots, 500 missions a day) with a 7-day soak (`FLEET_SOAK=1`), which passed in full on 11 December 2026: 3500 of 3500 missions, none failed, no deadlocks, about 5.5 hours (Gate A); charge missions followed only on change, doubling the simulated speed (decisions 110 to 114, 139) |
| D-1 and D-2 Documents | Documents with a title, reference and author; a draft saved as it is typed, saves made meanwhile merged; publish, compare versions, download as Markdown, reset; the rich-text editor (tables, cell colours, page width, rendered or Markdown); comments on the document and on words, replies, resolving, private comments and highlights, comments following reworded words, published versions' comments kept as a record; links to documents and to lines; changing a document's title, reference and author (decisions 122 to 127) |
| Runs | Robot models with compartments; several transport missions from one source in one trip, made and ordered by `apps/mission/runs.py`, the rest of a run sent again when it loses one; `pharmacy_round`: a third fewer metres a delivery and deliveries three times sooner than one compartment each (decisions 116 to 119) |
