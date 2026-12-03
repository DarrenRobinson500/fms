# FMS Build Spec for Claude Code

4 December 2026 · Darren

This spec tells Claude Code how to build the first release of the Fleet Management System (FMS) for 20 robots by September 2027, using the same stack and conventions as blue, the life insurance platform. It is the build-ready reduction of the Robot Fleet Management System Specification: requirement IDs (FMS-xxx) refer to that document.

## 1. Instructions to Claude Code

Build the FMS in a new repository, `fleet`, as a Django project that looks and works like blue, one functional slice at a time (section 7).

**Before writing any code**

1. Read blue's repository: settings layout, environment handling, an existing app end to end (models, services, serializers, views, URLs, tests), the CoreAdmin user and function system, the React 18 front end structure and component library, the Celery setup, the Dockerfile and the CI configuration.
2. Copy those conventions into `fleet`. Where this spec and blue disagree, follow blue unless section 2 lists the difference as a deliberate deviation.
3. Summarise the conventions you found in `fleet/CONVENTIONS.md` and stop for review before slice S0.

**For every slice**

- Build only that slice. Do not start the next one until the slice's acceptance tests pass and the person has reviewed it.
- Commit migrations, tests and an updated `README.md` with the slice.
- Ask before adding any dependency not named in this spec.
- Never weaken a rule in section 8, even to make a test pass.

## 2. Stack and infrastructure

The FMS uses blue's stack for everything that is records, screens and background work; it adds three components only where a fleet needs real-time messaging, and it runs on site rather than only in AWS.

| Layer | blue | FMS | Why the FMS differs |
| --- | --- | --- | --- |
| Back end | Python, Django, Django REST Framework | Same | |
| Front end | React 18 | Same, plus a 2D canvas map component (react-konva) | The live floor map needs canvas drawing |
| Database | One shared Postgres for all apps | One Postgres for all FMS apps; geometry as GeoJSON in JSONB, computed with Shapely | |
| Analytics | Snowflake as analytical read replica | Same, for telemetry history and KPIs, loaded nightly; never on the real-time path | |
| Background jobs | Celery | Same: map change classification, route graph rebuilds, reports, Snowflake export | |
| Queue and cache | blue's Celery broker (confirm; Redis assumed) | Same Redis, also holding live robot state and reservations | Live state changes many times a second |
| Inter-app calls | Direct Python imports | Same | |
| Table names | Per-app prefixes (`core_`, `risk_`, `actuarial_`, `product_`, `shared_`) | Per-app prefixes: `core_`, `site_`, `map_`, `robot_`, `mission_`, `traffic_`, `sim_`, `telemetry_`, `shared_` | |
| Users and permissions | CoreAdmin user and function system | Same pattern, copied | |
| Robot messaging | None | MQTT broker (Mosquitto) carrying VDA 5050 | Open standard for robot fleets; robots and FMS are separate devices |
| Live screens | REST | Django Channels (ASGI) WebSockets for the live map | Positions update twice a second |
| Control loop | None | A standalone asyncio service (`fleetcore`) inside the Django project | Traffic control runs at 5 Hz and cannot sit in a request cycle |
| Hosting | AWS | Live fleet on an on-site server pair; AWS for CI, nightly simulation, backups and Snowflake | Robots must keep running if the internet link drops (FMS-NFR-05, 06) |
| Source control | GitLab, merge requests into `main` | Same | |

New dependencies allowed without asking: `aiomqtt`, `pydantic`, `shapely`, `numpy`, `networkx`, `channels`, `react-konva`, and the Mosquitto broker image.

## 3. Runtime architecture

Seven processes run from one codebase. Postgres is the system of record; Redis holds live state that can be rebuilt; only `fleetcore` decides what robots do.

| Process | Started with | Job | Talks to |
| --- | --- | --- | --- |
| `web` | ASGI server (as blue, or uvicorn) | REST API, operator UI, WebSockets | Postgres, Redis |
| `fleetcore` | `manage.py run_fleetcore` | Dispatch, scheduling, traffic reservations at 5 Hz, heartbeat watchdog. One active instance, held by a Postgres advisory lock | Redis, Postgres, `vdabridge` via Redis streams |
| `vdabridge` | `manage.py run_vdabridge` | Translates VDA 5050 messages to and from internal events; validates every message | Mosquitto, Redis, Postgres |
| `worker`, `beat` | Celery, as blue | Map change classification, route graph rebuilds, KPIs, Snowflake export | Postgres, Redis, Snowflake |
| `mosquitto` | Broker image | MQTT for robots, TLS with per-robot certificates | Robots, `vdabridge`, `sim` |
| `sim` | `manage.py run_sim --scenario <name> --seed <n>` | Virtual robots that speak VDA 5050 over MQTT exactly as physical robots do | Mosquitto only |
| `postgres`, `redis` | Images | Data | |

**Message flow**

1. A robot (virtual or physical) publishes `state` to Mosquitto.
2. `vdabridge` validates it, writes live state to Redis and events to Postgres.
3. `fleetcore` reads live state, assigns missions, reserves routes and writes order segments to a Redis stream.
4. `vdabridge` publishes each segment as a VDA 5050 `order`.
5. `web` pushes live state to the operator screen over WebSockets and serves records from Postgres.

The FMS never branches on whether a robot is virtual (FMS-DEV-01): the simulator connects through the same broker, topics and schemas.

## 4. Repository layout and Django apps

Use blue's layout if it differs; the app boundaries below are what matters.

```text
fleet/
  config/            settings, asgi.py, celery.py, urls.py
  apps/
    core/            users, functions, audit log (CoreAdmin pattern from blue)
    site/            sites, floors, stations, chargers
    map/             map versions, occupancy grid, route graph, zones, change candidates
    robot/           robot models, robots, live state access, events
    mission/         missions, tasks, intake, allocation
    traffic/         reservations, locks, deadlock detection
    bridge/          VDA 5050 schemas (pydantic) and the MQTT bridge
    fleetcore/       the asyncio control service: dispatcher, traffic loop, watchdog
    sim/             virtual robot agent, scenario runner
    telemetry/       KPIs, Snowflake export
    shared/          geometry, units, enums
  frontend/          React 18 operator UI
  scenarios/         YAML scenario library (FMS-DEV-05)
  deploy/            docker-compose.dev.yml, docker-compose.onsite.yml, mosquitto/, aws/
  CONVENTIONS.md
  README.md
```

| App | Owns | Spec sections |
| --- | --- | --- |
| `core` | Users, functions (roles), audit log | 13.1, 13.3, 14.3 |
| `site` | Sites, floors, stations, chargers | 3 |
| `map` | Versioned maps, route graph, zones, change candidates, dynamic blocks | 3, 5 |
| `robot` | Robot models (capabilities, traversability), robots, events | 3 (FMS-MAP-06), 12 |
| `mission` | Missions, tasks, allocation | 6, 8 |
| `traffic` | Reservations, exclusive locks, deadlock resolution | 9 |
| `bridge` | VDA 5050 messages and MQTT | 13.2 |
| `fleetcore` | The control loop that ties `mission`, `traffic` and `bridge` together | 8, 9, 12 |
| `sim` | Virtual robots and scenarios | 16.2 |
| `telemetry` | KPIs and analytics export | 14 |

## 5. Data model by app

These are the tables the first release needs; field lists are the minimum, and Claude Code adds blue's standard fields (ids, created and updated stamps, created by) to each.

| Table | Key fields | Rules |
| --- | --- | --- |
| `site_site` | name, time zone | |
| `site_floor` | site, name, level | |
| `site_station` | floor, name, kind (pickup, dropoff, charger, parking, swap), pose (x, y, theta), route node | Kind drives what missions may use it |
| `map_version` | floor, number, status (draft, published, retired), occupancy grid file, resolution, origin, reason, published by, published at | Published versions are immutable (FMS-MAP-01); numbers increase per floor |
| `map_node`, `map_edge` | version; node x, y, kind; edge from, to, length, max speed, width, one-way | Belong to one version; rebuilt per version |
| `map_zone` | version, name, kind (keep-out, slow, one-way, no-stop, UV permitted, UV prohibited), polygon (GeoJSON), parameters | |
| `map_change_candidate` | floor, map version, first seen, last seen, reporting robots, observation count, geometry, class (transient, semi-static, static, localisation, hazard), status (open, auto-approved, approved, rejected, expired) | Classification rules in FMS spec 5.2 |
| `map_dynamic_block` | edge, reason, source candidate, expires at | Raises cost or blocks an edge without a new version |
| `robot_model` | name, footprint, max speed, payload kg, traversability (min width, max gap, max step, max slope, docking precision), capabilities | FMS-MAP-06 filters the route graph per model |
| `robot_robot` | serial, model, name, is_virtual, current map version, status (active, maintenance, offline) | `is_virtual` is for reports only, never for control logic |
| `robot_event` | robot, time, kind, payload | Append-only |
| `mission_mission` | kind (transport, uv_surface, uv_air, patrol, charge), priority, requester, source, destination, window start and end, status, assigned robot | Lifecycle states from FMS spec 6.2 |
| `mission_task` | mission, sequence, kind (navigate, dock, load, unload, irradiate, wait, charge), parameters, status, started, ended | |
| `mission_status_log` | mission, from, to, time, by, reason | Append-only |
| `traffic_lock` | resource (edge, node, door, corridor), holder robot, since | Audit copy; the live table is in Redis |
| `sim_scenario`, `sim_run` | name, YAML; scenario, seed, started, result | Seeded runs are deterministic (FMS-DEV-07) |
| `telemetry_kpi_daily` | date, floor, KPI name, value | Feeds Snowflake |
| `core_audit_log` | user, time, action, object, before, after | Append-only (FMS-AUD-01) |

Live robot state (pose, battery, mode, errors) and live reservations are in Redis, keyed by robot. A snapshot of each robot's state is written to `robot_event` every 10 s and on every state change.

## 6. Interfaces

**VDA 5050 over MQTT (robot interface)**

- Version: VDA 5050 2.x as fixed in the ICD. Topics follow `<interfaceName>/<majorVersion>/<manufacturer>/<serialNumber>/<topic>`.
- FMS publishes `order` and `instantActions`; FMS subscribes to `state`, `visualization`, `connection` and `factsheet`.
- Orders carry a released base and an unreleased horizon. `fleetcore` releases no more than the reserved path ahead (FMS-TRF-01).
- Custom actions, agreed in the ICD: `startIrradiation`, `stopIrradiation`, `startAirTreatment`, `stopAirTreatment`, `fmsHeartbeat`.
- Custom topic `mapChanges` for change candidates from robots (FMS spec 5.1), defined in the ICD.
- Every inbound message is validated against a pydantic model. Invalid messages are logged as `robot_event` errors and dropped; they never reach `fleetcore`.

**REST API (`/api/v1/`, DRF, authentication as blue)**

| Resource | Operations |
| --- | --- |
| `sites`, `floors`, `stations` | List, create, update |
| `maps` | List versions, get, upload occupancy grid, edit draft nodes, edges and zones, publish, roll back |
| `map-changes` | List, approve, reject |
| `robot-models`, `robots` | List, get, create, set maintenance |
| `missions` | Create, list, get, cancel, change priority |
| `fleet` | Stop all, resume one robot, resume a floor |
| `sim` | List scenarios, start a run, stop a run |
| `kpis` | Daily KPIs by floor |

**WebSocket (Django Channels)**

- `/ws/fleet/<floor_id>/` pushes robot poses and battery at 2 Hz, reservations, mission status changes and alerts.
- Read-only. All commands go through the REST API so they are authorised and audited.

## 7. Build slices

Twelve slices, built in order, one Claude Code prompt each. The months are targets for the FMS engineers (one from December, a second from February) against the robot plan.

| Slice | Builds | Acceptance tests | Target |
| --- | --- | --- | --- |
| S0 Skeleton | Repo, settings and env handling copied from blue, `docker-compose.dev.yml` (Postgres, Redis, Mosquitto), CI pipeline, React shell with blue's login | Dev stack starts with one command; CI green; a user can log in | Dec |
| S1 Core and site | Users, functions and audit log from blue's CoreAdmin pattern; sites, floors, stations with API and admin screens | Permission tests per function; every change writes `core_audit_log` | Dec |
| S2 Map service | Import occupancy grid (PGM or PNG with YAML), draft versions, edit nodes, edges and zones, publish, roll back, graph checks (connectivity, edge width against each robot model) | Published version cannot change; rollback under 60 s (FMS-MAP-01, 04); unreachable station flagged | Jan |
| S3 Robots and bridge | Robot models and robots; VDA 5050 pydantic models; MQTT bridge; live state in Redis; connection and heartbeat watchdog | Recorded sample messages pass and fail as expected; a robot shows offline within 3 s of losing its connection | Jan to Feb |
| S4 Simulator | Virtual robot agent on the route graph: kinematics, battery, docking, lamp state, injected faults, simple change candidates; YAML scenarios; seeded runs | 20 virtual robots connect and report; the same seed gives the same run; runs faster than real time | Feb |
| S5 Missions and dispatch | Mission intake and validation (FMS-TRN-01), task breakdown for transport and simple UV, allocator (travel time, priority-weighted lateness, battery penalty; greedy, then optimised within 2 s), order generation | 100 transport missions on 10 virtual robots all complete; each rejection reason tested | Feb to Mar |
| S6 Traffic | Time-windowed reservations on the route graph, exclusive locks for narrow edges, wait-for graph deadlock detection and resolution, horizon release | Crossing paths and a narrow corridor scenario: no collisions reported by the simulator and no unresolved deadlock over 8 simulated hours | Mar |
| S7 Operator screen | Live map (robots, paths, reservations, zones), missions (list, create, cancel), robot list, alerts, fleet stop | UI tests in blue's framework; live updates arrive over WebSocket; fleet stop reaches every robot within 1 s | Apr |
| S8 Charging and idle | Charge thresholds (FMS-NRG-02, 03), charger reservations, parking | 8-hour simulated day with no robot below the critical level | Apr |
| S9 Map changes | Ingest change candidates, classify by persistence, dynamic blocks with expiry, manual approval to a new version, staleness score and patrol missions (FMS-MCH-05) | Moved-shelf scenario gives a semi-static block, then a static proposal; an approved change reaches robots only when idle | May |
| S10 Telemetry | Event log, daily KPIs, nightly Snowflake export using blue's loader pattern | KPIs match simulator ground truth for a seeded run | Jun |
| S11 Scale and failover | 20 virtual robots for 7 simulated days; active/standby failover | FMS spec Gate A met; failover under 30 s with robots stopping safely meanwhile (FMS-NFR-06) | Jun to Jul |

Physical robots join by configuration only: the bench rig, the mule and P1 connect to the same broker as the simulator, from the end of S3.

## 8. Safety and reliability rules

The FMS is not a safety system: protective stops and UV lamp interlocks live in robot hardware, and no FMS code may assume or replace them (FMS spec 11.1).

1. **No safety function in software here.** The FMS may command a lamp on only when its own conditions hold (mission in irradiation state, area cleared, robot inside the authorised zone, heartbeat current), and the robot still checks its own interlocks (FMS-SAF-01 to 03).
2. **Fail to stop, not to continue.** On any unhandled error, `fleetcore` stops releasing new order segments. Robots finish their released base and stop.
3. **Heartbeat.** `fleetcore` sends `fmsHeartbeat` at least once a second. Robots treat a gap over 3 s as stop and lamp off (defined in the ICD). The watchdog marks a robot offline after 3 s without state and holds its reservations (FMS-TRF-07).
4. **Bounded release.** Never release more path than the robot holds reservations for.
5. **One writer.** Only the `fleetcore` instance holding the Postgres advisory lock writes reservations or publishes orders. A standby instance does nothing until it takes the lock.
6. **Immutable, signed maps.** Published map versions never change. Map packages sent to robots are signed; robots reject unsigned or out-of-sequence maps (FMS-SEC-03).
7. **Fleet stop.** One API call sends a stop to every robot within 1 s. Resuming is a deliberate action per robot or per floor (FMS-SAF-08).
8. **Audit.** Every operator command and every map, zone or configuration change writes `core_audit_log`.
9. **No virtual-only paths.** No code branches on `is_virtual`.

## 9. Conventions

Follow blue in everything not listed here.

- **Tests:** blue's test framework. Every slice has model, service and API tests, plus a seeded simulator scenario where the slice affects robot behaviour. Scenarios run in CI on every merge request; the long soak runs nightly.
- **Migrations:** one set per slice, committed with it; never edit a migration that has reached `main`.
- **Git:** one feature branch per slice, merged into `main` through a GitLab merge request, as blue.
- **Secrets:** environment variables only, with `.env.example` kept current.
- **Time and units:** UTC in the database, Australia/Sydney on screen; metres, seconds and radians internally.
- **Logging:** structured logs from `fleetcore` and `vdabridge`, with robot serial and mission id on every line.
- **Documents:** README and CONVENTIONS in plain English, no em dashes.

## 10. Deployment

The live fleet runs on site so robots keep working without the internet; AWS carries what blue already uses it for.

| Environment | Where | Runs |
| --- | --- | --- |
| Development | Engineer's machine | `docker-compose.dev.yml`: everything, with the simulator |
| Simulation | AWS, as blue's CI and containers | Nightly scenario suite and soak tests (FMS-DEV-06) |
| Site | Two on-site servers, active and standby | `docker-compose.onsite.yml`: Postgres with a streaming replica on the standby, Redis, Mosquitto, `web`, `fleetcore`, `vdabridge`, Celery |

- **Failover:** the standby promotes its Postgres replica and starts `fleetcore` when it takes the advisory lock; target under 30 s (FMS-NFR-06). One server is acceptable until the first customer site.
- **Backups:** nightly Postgres dumps and map files to S3, with Snowflake loaded from the same export.
- **Network:** robots on their own network segment; MQTT over TLS with a certificate per robot (FMS-SEC-02).

## 11. Out of scope and open questions

**Not in this release** (FMS spec sections in brackets)

- UV dose planning, dose maps and compliance reports; this release sends simple timed irradiation actions (7.2 to 7.4)
- Air treatment planning (7.5)
- Automatic approval of map changes (FMS-MCH-01)
- Lift, door, fire alarm and building system integration (9, 11.3, 13.2)
- Managed voice and light prompts (13.4)
- Station equipment handshakes (FMS-TRN-10)
- Cellular backup link, multi-site operation, sensor-level simulation (the robot team's simulator covers that)

**Open questions**

- [ ] Separate `fleet` repository, or an area inside blue? This spec assumes a separate repository with blue's conventions.
- [ ] Confirm from blue: Celery broker, ASGI server, CI tool and runners, AWS container service, authentication method, front-end component library.
- [ ] VDA 5050 version and custom actions and topics, to be fixed in the ICD with the robot team.
- [ ] On-site server hardware, and whether one server is enough until the first customer site.
