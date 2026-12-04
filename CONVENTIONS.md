# Fleet conventions

What the FMS copies from blue, where it differs on purpose, and why.

Written from blue as it stood on 4 December 2026 (commit `6547b06`), for the build spec "FMS Build Spec for Claude Code" (section 1, step 3). Requirement IDs (FMS-xxx) refer to "Robot Fleet Management System Specification".

## 1. Blue in one page

| Area | What blue does |
| --- | --- |
| Python and Django | Python 3.11 in Docker and CI (3.12 in the local venv), Django 4.2.16, DRF 3.15.2 |
| Project package | `lifeplatform/` at the repo root: `settings.py`, `urls.py`, `celery.py`, `asgi.py`, `wsgi.py`, `gunicorn_conf.py`. Apps live in `apps/<name>/`, registered as `apps.<name>` with a short `label` |
| Settings | One `settings.py`. Every value comes from `python-decouple` `config('NAME', default=...)`, read from the environment or `.env`. `.env.example` lists them all |
| Database | `DATABASE_URL`, or `DB_HOST` and the other `DB_*` values, gives Postgres 16. With neither, SQLite (a custom backend with WAL and `BEGIN IMMEDIATE`). One database for every app |
| Background jobs | Celery 5 with the **SQLAlchemy transport over the same database** as the broker (no Redis), results in `django_celery_results`, schedules in `CELERY_BEAT_SCHEDULE` run by `django_celery_beat`'s database scheduler. Tests switch the broker to `memory://` |
| Web server | **WSGI**: gunicorn with gthread workers, under supervisord with the Celery worker and beat in the same container. `asgi.py` is Django's stub and is not used |
| Live updates | No WebSockets. Two views stream Server-Sent Events. No Redis, no Channels |
| Users | `core.User`: email login, `user_type` (staff, advisor, customer, regulator). `StaffProfile` holds the access level (staff, board, admin) and the person's **functions** (roles, `core_function`, a tree) |
| Permissions | `FunctionAppAccess` says which apps a function may open. `FunctionCapability` grants write access to a named resource inside an app (`RESOURCE_REGISTRY`). Views use `HasCapability('app', 'resource')`: reads need app access, writes need the capability |
| Authentication | DRF `TokenAuthentication`, wrapped by `UserTypeGatedTokenAuthentication` (user type gate, idle timeout, forced password change, MFA, APRA logging). Login at `POST /api/auth/login/` returns a token |
| Audit | **No single audit log.** Each domain has its own history table (`PolicyAuditLog`, `RiskHistory`, `ControlAuditLog`, `ApplicationStatusLog`). The shared shape is `ReasonedHistoryBase`: field, old value, new value, a required reason, who, when |
| Models | Every model declares `db_table` with its app prefix (`controls_test_plan`). Choices are nested `TextChoices`. `BigAutoField`. `created_at` and `updated_at`, `created_by` where it matters |
| Business logic | `services.py`, or a `services/` package once it grows: plain functions. Domain errors subclass `ValueError` and carry a message a person can read. Writes run inside `transaction.atomic()` |
| API | `APIView` classes (and some `@api_view` functions; no ViewSets or routers). Explicit `path()` entries with trailing slashes in each app's `urls.py`, included at `/api/<app>/`. Newer apps build response dicts in small functions (`_contract(c)`); older ones use `ModelSerializer` in `serialisers.py` (12 apps) or `serializers.py` (4). Errors are `{field: [message]}` or `{'error': message}` |
| Health | `/health/` returns 200 with the latest applied migration per app; `?full=1` lists unapplied ones. Used to check a deploy |
| Tests | Django's runner (`manage.py test`), not pytest. `apps/<app>/tests/test_<topic>.py`, `APITestCase`, token set with `self.client.credentials(...)`. Test names are sentences: `test_create_with_the_five_fields_and_a_starter_formula`. About 290 test files |
| Front end | A pnpm workspace of **separate Vite SPAs**, one per app (`frontend/<name>core/`), plain JSX (no TypeScript), React 18, react-router 6, **Tailwind 3 with hand-written components (no component library)**, Vitest with Testing Library and jsdom, ESLint 9. Shared code by relative import (`frontend/brand`, `frontend/release`) |
| Front-end auth | The `auth` SPA signs in and keeps the token in `localStorage` (`lp_token`, `lp_user`); other SPAs receive it in the URL and strip it. `apiFetch` adds `Authorization: Token ...` and sends a 401 back to sign-in |
| Serving the SPAs | Each SPA builds into `staticfiles/<name>/` with base `/static/<name>/`; Django serves `index.html` at `/<name>/` and WhiteNoise serves the assets. In development each SPA has its own Vite port and proxies `/api` to `:8000` |
| Source control | GitLab. Branch per piece of work named `<who>/<what>`, merge request into `main`, squash merge. **Merging is deploying.** A `.githooks/pre-push` hook runs Django tests, front-end tests and lint |
| CI and deploy | **No GitLab pipeline.** AWS CodePipeline watches `main`: CodeBuild runs `manage.py test`, builds the Docker image to ECR, runs migrations as an ECS task, then deploys. Infrastructure is AWS CDK (TypeScript) in `infra/`: ECS on one EC2 t3.small, RDS Postgres 16, S3 media, SSM secrets, Caddy for TLS, region ap-southeast-2 |
| Analytics | **No Snowflake** anywhere in blue: no connection, no loader |
| Logging | `logging.getLogger(__name__)` throughout, plain text to stdout, gunicorn access log with timings, all to CloudWatch |
| Engineering principles | `docs/lifeplatform_engineering_principles.md`: one source of truth, append-only records, no silent failures (a failed background task leaves a visible record), stubs with production interfaces, tests are part of done, audit everything material |

## 2. Where blue is not what the build spec assumes

These change the plan; each is decided in section 4.

1. **Celery broker.** The spec assumes Redis ("confirm; Redis assumed"). Blue uses the SQLAlchemy transport over Postgres. The FMS needs Redis anyway for live state.
2. **ASGI server.** Blue runs gunicorn under WSGI. Channels needs an ASGI server, which is a new dependency not on the spec's allowed list (uvicorn or daphne). Channels also needs `channels-redis` for its channel layer, and live state needs the `redis` client. Neither is on the list.
3. **CI.** Blue has no GitLab CI. Tests run in the pre-push hook and in AWS CodeBuild after merge. S0's "CI green" and section 9's "scenarios run in CI on every merge request" need a pipeline blue doesn't have.
4. **Authentication.** Token authentication with tokens in `localStorage`, not sessions or SSO. Channels WebSockets can't send an `Authorization` header from a browser, so the live map needs a way to pass the token (decision 16).
5. **Front-end component library.** There isn't one: Tailwind plus components written in each SPA.
6. **Audit log.** Blue has per-domain history tables, not a `core_audit_log`. The spec's single append-only `core_audit_log` is new, which suits FMS-AUD-01.
7. **Snowflake.** Blue has no Snowflake and no "loader pattern" to copy. S10's export has nothing to follow.
8. **AWS container service.** ECS on a single EC2 instance (not Fargate), deployed by CDK and CodePipeline.
9. **Django version.** Blue's Django 4.2 reached end of support in April 2026. A new project shouldn't start on it.
10. **API prefix.** Blue has no versioning (`/api/<app>/`). The spec asks for `/api/v1/`.
11. **SQLite fallback.** Blue falls back to SQLite locally. The FMS can't: it needs advisory locks (rule 5) and JSONB, so Postgres always, from the dev compose file.

## 3. Conventions the FMS copies

### Layout

```text
fms/                        repo root (the spec's `fleet`)
  fleet/                    project package, as blue's lifeplatform/ (decision 9)
    settings.py  urls.py  asgi.py  routing.py  wsgi.py  celery.py
  apps/
    core/ (S0)  site/ map/ robot/ mission/ traffic/ bridge/ fleetcore/ sim/ telemetry/ shared/ (later)
  frontend/                 pnpm workspace: auth/, operatorcore/, shared/ (decision 7)
  scenarios/                YAML scenario library (S4)
  docs/                     the specifications
  .githooks/pre-push
  docker-compose.dev.yml  Dockerfile  supervisord.conf
  .env.example  manage.py  requirements.txt  package.json  pnpm-workspace.yaml
  CONVENTIONS.md  README.md
```

App config as blue: `name = 'apps.map'`, `label = 'map'`, `default_auto_field = 'django.db.models.BigAutoField'`. The `site` and `map` labels don't clash with any Django app (Django's is `sites`), and the apps are always imported as `apps.site` and `apps.map`, so they never hide Python's own `site` module or `map` built-in.

### Settings and environment

- One `settings.py`, every value from `config('NAME', default=...)`, safe defaults for development, and a matching line in `.env.example` with a comment.
- Secrets only from the environment. On site, from an env file outside the repo; on AWS, from SSM, as blue.
- `TIME_ZONE = 'Australia/Sydney'`, `USE_TZ = True`: the database holds UTC, screens show Sydney time.
- Under `manage.py test`: Celery broker `memory://`, MD5 password hasher, app logging silenced. All copied from blue.

### Models

- Every model has `class Meta: db_table = '<prefix>_<snake_name>'` with the app's prefix from the build spec section 2.
- Standard fields: `created_at = DateTimeField(auto_now_add=True)`, `updated_at = DateTimeField(auto_now=True)`, and `created_by` (FK to the user, `SET_NULL`) on anything a person creates.
- Status and kind fields are nested `TextChoices` with lowercase stored values: `class Status(models.TextChoices): DRAFT = 'draft', 'Draft'`.
- Append-only tables (`robot_event`, `mission_status_log`, `core_audit_log`) refuse updates and deletes in `save()` and `delete()`, and the admin shows them read-only.
- Units in field names where it isn't obvious: `max_speed_mps`, `width_m`, `payload_kg`. Metres, seconds and radians.
- A docstring on each model saying what it is for and any rule that applies, in blue's plain style.

### Services, views and URLs

- Logic in `apps/<app>/services.py` (or `services/`) as plain functions. Views check input, call a service inside `transaction.atomic()`, and shape the response. Services raise a domain error subclassing `ValueError`; views turn it into a 400 with `{'error': message}`.
- `APIView` classes with explicit `path()` entries, trailing slashes, one `urls.py` per app.
- Responses built either by `ModelSerializer` in `serializers.py` or by small `_thing(obj)` functions in the view module. The FMS uses `serializers.py` (the American spelling DRF uses) and `ModelSerializer` for plain records. It uses functions only where the shape isn't a model.
- Every view declares `permission_classes` explicitly. Writes use `HasCapability('<app>', '<resource>')`.
- `/health/` copied from blue, plus whether `fleetcore` holds the lock and when it last ticked.

### Users, functions and permissions

Copied from blue's core, cut to what the FMS needs (built in S1):

- `User` with email login. `user_type` keeps only `staff` for now; requesters are staff with a function (decision 6).
- `StaffProfile` with name, access level (staff, admin) and functions.
- `Function` (`core_function`, a tree), `FunctionAppAccess`, `FunctionCapability`, `RESOURCE_REGISTRY`, `HasCapability`, `is_admin`, `IsAdmin`.
- Functions to seed: Requester, Fleet operator, Infection control, Site admin, Maintenance (FMS spec 13.1).
- Reads need app access (`HasAppAccess('people')`); changes need the capability (`HasCapability('site', 'sites')`). Sites, floors and stations are readable by everyone signed in (requesters pick stations), as blue's shared read pages.
- Only an administrator may change what a function may do, give the Admin access level, change an administrator, or change their own functions (so nobody who manages people can raise themselves).
- A password set by someone else must be changed at the next sign-in; until then the API refuses everything but `me`, `change-password` and `logout` (blue's rule, in `core.authentication`).
- Not copied: advisers, customers, APRA (regulator), the adviser portal testing aids. MFA can be copied later unchanged.

### Audit

`core_audit_log` (new, per the build spec): user, time, action, object type and id, before and after (JSON), and a reason where the action needs one, following blue's `ReasonedHistoryBase`. `apps.core.audit` has `snapshot(obj)`, `record(user, action, obj, before, after, reason='')` and `record_update(...)` (only the changed fields, nothing if nothing changed), called inside the same transaction as the change. Passwords are never logged. The model and a Postgres trigger both refuse updates and deletes; people in the log can't be deleted (they are deactivated). `apps/core/tests/test_audit.py` calls every write endpoint and expects one row each: a new endpoint goes in that list.

The Django admin is read-only for every audited model, because an edit there would skip the log.

### Celery

- `fleet/celery.py` as blue: `config_from_object('django.conf:settings', namespace='CELERY')` and `autodiscover_tasks()`.
- Tasks in `apps/<app>/tasks.py`, `@shared_task(bind=True, max_retries=3)`, log with `logger.exception` and retry.
- Schedules in `CELERY_BEAT_SCHEDULE` in settings, each with a comment saying why it runs when it does.
- No silent failures: a task that gives up leaves a record a person can see, not just a log line.

### Logging

Blue logs plain text. The FMS keeps `logging.getLogger(__name__)` and adds one JSON formatter (standard library only) for `fleetcore` and `vdabridge`, with `robot` and `mission` on every line through a `LoggerAdapter`. This meets build spec section 9 with no new dependency.

### Tests

- Django's test runner. Files at `apps/<app>/tests/test_<topic>.py`. Test names are sentences saying what should happen.
- `APITestCase` with a shared helper `make_user(...)` (taking functions from S1) returning a user and token, as `apps/core/tests/helpers.py` in blue.
- Each slice adds model, service and API tests. Seeded simulator scenarios are run by a `manage.py` command and are wrapped as tests so CI runs them.
- Front end: Vitest and Testing Library, a smoke test per page at least.

### Front end

- pnpm workspace, Vite 5, React 18, plain JSX, react-router 6, Tailwind 3 with blue's colour tokens adapted (no Bluegum branding), ESLint 9, Vitest.
- `frontend/shared/AppShell.jsx` is the shared header (app links by the person's apps, who is signed in, sign out) and `useMe()`; each app's `vite.config.js` dedupes `react` so the shared file uses the app's own copy, and each `tailwind.config.js` scans `../shared`.
- `frontend/shared/auth.js` holds blue's `apiFetch` and `request()` wrapper (returning `{ ok, data, error }`) and the token handoff; each SPA's `src/api.js` (from S1) builds on it.
- Builds into `staticfiles/<name>/`. Django serves the SPA's `index.html` and WhiteNoise serves the assets, as blue.
- New in S7: `react-konva` (and its peer `konva`) for the live map only.

### Git and merge requests

- GitLab, `main` protected, one branch per slice named `<who>/s<n>-<what>` (for example `darren/s2-map-service`), merged by squash through a merge request.
- Migrations: one set per slice, committed with it, never edited once on `main`.
- `.githooks/pre-push` as blue: Django tests, front-end tests, lint. Activated with `git config core.hooksPath .githooks`.
- Commit messages say what the change does for a person, as blue's do.

### Documents and comments

Plain English, short sentences, no em dashes. Comments explain why, not what. README sections: what it is, how to run it, how to test it, what each slice added.

## 4. Decisions

Darren's rule (4 December 2026): where the build spec and blue differ, follow blue; Claude makes the final call and records it here. Each decision says which way it went and why.

| # | Question | Decision | Why |
| --- | --- | --- | --- |
| 1 | Separate repo or inside blue | Separate, in `PycharmProjects/fms` (the spec's `fleet`), local git for now | As the spec assumes; the FMS shares no code or data with blue. Push once a GitLab project exists |
| 2 | Django and Python | **Django 5.2 LTS**, Python 3.12 (Docker and local) | Deviation: blue's Django 4.2 is out of support since April 2026. 3.12 because the local venv is 3.12, so tests run on the version that ships |
| 3 | Celery broker | **Blue's**: SQLAlchemy transport over Postgres, results in the database, beat on the database scheduler | Follows blue. Celery only runs background jobs here; nothing real-time goes through it |
| 4 | ASGI server | **daphne** under supervisord | Blue has none (it is WSGI). daphne is Channels' own server, and `runserver` serves ASGI with it in development |
| 5 | Extra dependencies | S0 adds only blue's list plus `channels` (named in the spec) and `daphne` (needed by it). `redis`, `channels-redis` come in S3 and S7, `konva` with `react-konva` in S7, `cryptography` when map packages are signed, a Snowflake connector at S10 | Smallest set that S0 needs |
| 6 | Who signs in | Staff users only; requesters are staff with the Requester function (S1) | Blue's adviser, customer and APRA types have no FMS meaning |
| 7 | Front-end shape | **Blue's**: one SPA per area plus a separate `auth` SPA with the token handoff. S0 has `frontend/auth` and `frontend/operatorcore` (served at `/operator/`). Shared sign-in code in `frontend/shared/`, imported by relative path as blue imports `frontend/brand` | Follows blue. `operatorcore` rather than `fleetcore` so it can't be confused with the control service |
| 8 | CI | **Blue's**: the pre-push hook (Django tests, migrations check, front-end tests, lint) now; an AWS CodePipeline like blue's when the AWS simulation environment is built. No `.gitlab-ci.yml` | Follows blue. S0's "CI green" is read as the pre-push checks passing. FMS-DEV-06 (scenarios on every change, nightly soak) is met by the hook and then the AWS pipeline |
| 9 | Project package | `fleet/` | Follows blue's product-named `lifeplatform/`, not the spec's `config/` |
| 10 | API paths | **Blue's**: `/api/<app>/` (`/api/auth/`, `/api/maps/`...), no version prefix | Follows blue. Robots use VDA 5050 over MQTT, not REST, so there is no outside client to keep stable yet |
| 11 | File layout | **Blue's**: `docker-compose.dev.yml`, `Dockerfile` and `supervisord.conf` at the repo root. A `deploy/` folder only when the on-site compose file arrives (S11) | Follows blue |
| 12 | Database | **Postgres only**, everywhere, including tests | Deviation: the FMS needs advisory locks (rule 5) and JSONB, which SQLite lacks |
| 13 | Dev stack | **Blue's**: services (Postgres, Redis, Mosquitto) in Docker; Django, Celery and Vite run natively. `pnpm dev` starts it all with one command | Follows blue, and meets S0's one-command test |
| 14 | Production processes | **Blue's**: one image, supervisord running each process, each restarting on its own | Follows blue. `fleetcore` and `vdabridge` become supervisord programs in S3 |
| 15 | Audit | One append-only `core_audit_log` (S1) | Deviation: FMS-AUD-01 asks for one immutable log of user actions, configuration, map changes and lamp events, which blue's per-domain tables can't give |
| 16 | WebSocket sign-in | Decided at S7; the plan is a short-lived single-use ticket, so the token never goes in a URL | No blue equivalent |
| 17 | Snowflake | Decided at S10; until then KPIs live in `telemetry_kpi_daily` | Blue has no Snowflake |
| 18 | Ports | Postgres 5434, Django 8100, Vite 5277 (auth), 5278 (operator), 5279 (coreadmin), 5280 (sitecore) | So the FMS runs alongside blue (5432 native, 5433 blue's container, 8000, 5173 to 5188) |
| 19 | Robot models before S3 | A small `robot` app with `RobotModel` only (size, speed, payload, capabilities, the FMS-MAP-06 traversability profile), at `/api/robot/models/`. Robots themselves, their state and events stay in S3 | S2's acceptance checks edge width against each robot model, so the model has to exist first. Changed with `site.robot_models`; never deleted |
| 20 | Which map version is live | A per-floor pointer, `map_current`, moved by publishing and by rollback. Published versions are never touched again, not even to mark them retired | FMS-MAP-01 says a published version never changes; a pointer keeps that literally true, and rollback (FMS-MAP-04) becomes one row update (47 ms measured), well under 60 s. Triggers refuse any change to a published version, its nodes, edges, zones or editors, and refuse a pointer to a draft |
| 21 | Editing the route graph before S7 | Nodes, edges and zones each have create, change and delete endpoints, and the whole graph imports and exports as one JSON document (`fleet-route-graph/1`), which the Maps page edits as text | The graphical editor (Konva) is S7's. The JSON form is also how a graph is moved between versions and tools |
| 22 | Second approver for zones (FMS-SAF-10) | A version whose zones differ from the current ones must be published by someone who did not edit it. Editors are recorded on the draft | FMS-SAF-10 asks for a second approver on safety-zone changes. Graph-only changes can be published by their editor |
| 23 | Checks and publishing | Errors (no grid, no nodes, zero-length edge, node off the grid, bad zone, station on another floor) block publishing. Warnings (node or edge on an occupied cell, route through a keep-out zone, graph not strongly connected, station with no node, station a robot model cannot reach and return from) need `acknowledge_warnings`, recorded in the audit row. Notes (edges too narrow for a model) are for information | A site's first maps will have warnings that are fine; making someone say they have read them keeps them seen without blocking |
| 24 | Grid storage | ROS map_server's trinary import, stored as a normalised 8-bit PNG (0 occupied, 254 free, 205 unknown) in `MEDIA_ROOT`. Pillow (as blue) reads it; NumPy, Shapely and NetworkX are added for the checks | One stored form, whatever was uploaded; the same values map_server writes. Up to 25 million cells. A draft copied from a published version shares its grid file, which never changes |
| 25 | Robot status and connection | `robot_robot.status` is what people decide: active or maintenance (FMS-FLT-03). Online or offline is live state in Redis, written by the bridge and the watchdog, with every change in `robot_event` | The spec lists offline as a status. Keeping them apart means a robot in maintenance that drops off the network is still in maintenance when it comes back, and Postgres is not written several times a second |
| 26 | When a robot is offline | After 2.5 s with no valid message (`FLEET_OFFLINE_AFTER_S`), checked ten times a second. A VDA `connection` message of OFFLINE or CONNECTIONBROKEN (the robot's last will) takes it offline at once. The API also shows a robot offline if it has been silent past the limit, so a stopped fleetcore cannot leave it showing online | Rule 3 says after 3 s; S3's acceptance says within 3 s of losing the connection. A robot reporting at 2 Hz goes quiet up to 0.5 s before its link is known to be lost, so 2.5 s keeps both true. Measured: 2.5 s end to end |
| 27 | What counts as hearing from a robot | Any valid `state`, `visualization` or `connection: ONLINE`. Robots must send state or visualization at least twice a second (FMS spec 14.1); this goes in the ICD | VDA 5050 only requires `state` every 30 s, far too slow for a 3 s watchdog |
| 28 | Checking inbound messages | Every field VDA 5050 defines is checked: types, enumerations, ranges (battery 0 to 100, heading -pi to pi, no NaN), UTC timestamps, version 2.x, and the manufacturer and serial must match the topic. Fields it does not define are ignored. An invalid message is dropped and written to `robot_event`, at most once per robot every 10 s with a count of those in between. A message from an unregistered robot is dropped and listed on the Robots page | Vendors add their own fields; refusing those would refuse every vendor. The throttle stops a misbehaving robot filling the table at 2 rows a second |
| 29 | Sending to robots | fleetcore puts messages on a Redis stream; the bridge checks each against its schema, adds the header (`headerId` per robot and topic, timestamp) and publishes it. A message older than 2 s is dropped, not sent late, and after a restart the bridge sends only what is queued from then on | Build spec section 3. One writer (rule 5): only fleetcore decides what is sent. A late order or heartbeat is worse than none |
| 30 | The heartbeat | `fmsHeartbeat` as an instant action (blocking type NONE) to every registered robot once a second, including robots in maintenance | Rule 3. Robots in maintenance can still move under an engineer's control and should still stop if the FMS goes away |
| 31 | Dependencies for S3 | `pydantic` and `aiomqtt`, named in the spec, and the `redis` client, planned in decision 5. No `fakeredis` or mock broker: tests use the dev stack's Redis (database 15, emptied by each test) and Mosquitto, as they use its Postgres | Tests run against what production runs. `pnpm services` must be up for the tests, as it already had to be for Postgres |
| 32 | Running faster than real time with the FMS in the loop | A shared clock (`apps/core/clock.py`). With `FLEET_CLOCK=shared` (development and the simulation environment), a live simulator run publishes `sim time = sim0 + speed x (wall - wall0)` in Redis, and fleetcore, the bridge and live state read time from it: heartbeats go once a simulated second, the watchdog counts simulated seconds, and fleetcore ticks `speed` times faster. Without a run, and always on site (`FLEET_CLOCK=wall`), it is wall time. Only one run holds the clock (set if absent, 30 s expiry, renewed every 5 s) | S4's acceptance asks for faster than real time; with wall-time heartbeats a robot at 20x would hear one every 20 simulated seconds and stop. It is environment configuration, like the database URL, so rule 9 holds: no code asks whether a robot is virtual. Lockstep (the FMS stepped by the simulator) would need fleetcore restructured; it can come with missions in S5 if exact live repeatability is needed |
| 33 | What a virtual robot is to the FMS | An ordinary robot: registered with manufacturer `fleetsim` and `is_virtual` set (which only reports read), each its own MQTT client with a last will, speaking the same VDA 5050 as a physical robot | Rule 9 and FMS-DEV-05: the FMS must not be able to tell, so what passes against the simulator passes against robots |
| 34 | Simulator fidelity | FMS spec tier T1 (kinematic): on the route graph, turning on the spot, then straight with acceleration and braking; it stops at any node where the route turns, at the last released node and at blocking actions. Battery: idle, drive in proportion to speed, lamp, and charging when docked at a charger. `finePositioning` takes 8 s and ends within the model's docking precision. Pick and drop take 5 s. Lamp interlocks (heartbeat, person, lamp failure, empty battery) end the irradiation outright: it never comes back on by itself. Obstacles and other robots just ahead stop it with a `pathBlocked` warning | Enough for scheduling, traffic, charging and fault tests (S5 to S8) without physics. Ending irradiation on an interlock is the safe reading of FMS-TRF-07: the FMS decides whether to resume |
| 35 | Scenarios | YAML files in `scenarios/`, checked whole with pydantic before a run (floor, walls, graph, stations, robot models with battery and motion, robots, and a script of orders, instant actions, faults and obstacles). The script is the scenario's director: it acts on the robots directly, not through the FMS. Copied into `sim_scenario` when listed, so a run records exactly what it ran | Files are reviewable in merge requests and run the same from the command line, the API and tests. Until S5 the FMS sends no orders, so scripted orders stand in for missions |
| 36 | Same seed, same run | Each robot draws from its own generator seeded with (seed, serial); robots step in serial order with a fixed 0.05 s step; a headless run starts at a fixed time (2026-01-01 UTC). The trace is a SHA-256 of every message the robots send. Only headless runs repeat byte for byte: live, the moment the FMS's messages arrive is up to the operating system | This is what S4's "same seed gives same run" can honestly promise. Live repeatability is the lockstep question in decision 32 |
| 37 | The simulator's records in the FMS | `prepare` makes the scenario's site, floor, stations, robot models and robots through the normal services, audited with no user (the system). Its map is drawn from the walls as a ROS PGM, imported and published with warnings acknowledged; it is published again only when the floor changes (its content key is the version's reason). `publish` now accepts no user for this | One path for every map, so the simulator's maps pass the same checks. The system publishing its own test floors needs no second approver |
| 38 | Starting runs | `manage.py run_sim` from the command line; the Simulator page and `/api/sim/` with `site.simulations` (Site admin; granted by core migration 0005), carried out by the Celery worker (task `sim.run`). One live run at a time; stopping is a flag the run reads every second | Blue runs background work on Celery. A run is long and blocks a solo worker for its length, which is fine for development; the AWS simulation environment can give it its own worker |
| 39 | Lamp state, UV readings and change candidates on the wire | VDA `information` entries `lampState` (`lamp` = ON or OFF) and `uvIrradiance` (`irradiance_w_m2`), read into live state now. Change candidates go on a custom topic `mapChanges` (GeoJSON point, kind, confidence), schema in `apps/bridge/vda5050.py`; the bridge reads it from S9 | VDA 5050 has no lamp fields; `information` is its place for vendor data, so any vendor can send them. These go into the ICD |
| 40 | Missions, tasks and their log | `mission_mission` with the lifecycle of FMS spec 6.2 for transport (requested, validated, queued, assigned, to source, at source, loaded, in transit, at destination, delivered, closed) and for simple UV (to area, at area, irradiating, completed, closed), plus rejected, cancelled and failed. Tasks are made at intake (transport: navigate, load, navigate, unload; UV: navigate, irradiate). Every change of status goes to the append-only `mission_status_log`, refused by the model and by a Postgres trigger like `core_audit_log`. Mission times are the FMS clock's (`clock.utcnow()`) | The spec's tables and states. FMS-clock times keep a 10x simulator run's missions consistent with what the robots report |
| 41 | Intake (FMS-TRN-01) | Every request is recorded first, then validated and queued, or rejected with one of 12 codes (`apps/mission/intake.py` lists them) and a sentence for people. The API answers 201 with a queued mission and 422 with a rejected one; both are on record and audited. A request that is malformed (wrong types, unknown kind) is 400 and not recorded. Handling classes need robot capabilities: `secure_compartment`, `temperature_controlled`, `hazardous_goods` | A rejection is an outcome the requester should see and an operator can review, so it is kept. A malformed request is a client bug, not a mission |
| 42 | Mission permissions | `operator.missions` (ask for missions, cancel your own): Requester, Fleet operator, Infection control, Site admin. `operator.mission_control` (cancel anyone's, change priority, with a reason): Fleet operator and Site admin. Reading needs the operator app, which every seeded function has | Blue's capability pattern. Requesters must not move other people's work; operators must |
| 43 | The allocator (FMS-SCH-01) | Cost = travel time + priority weight x lateness + battery penalty below 60 %; leaving a mission queued costs its weight x (300 s + time waited). Solved greedily, then exactly as an assignment problem (Hungarian method, pure Python), within a 2 s budget; the cheaper answer is used and greedy stands if time runs out. One mission per robot; an assignment is revisited only on a fault (FMS-SCH-02). From 8 robots in service one is kept free for emergencies (FMS-SCH-05). Robots below 25 % are not offered | The build spec's terms. Pure Python: no new dependency (`scipy` is not on the allowed list), and 20 robots by 200 missions solves in well under the budget (test) |
| 44 | Orders before traffic (S6) | Each order releases the whole path from the robot's node through source and destination, with `pick` and `drop` actions; no horizon. Rule 4 (release no more than is reserved) starts to apply in S6, which builds reservations: orders then become a reserved base plus an unreleased horizon | There are no reservations to bound the release by in S5. Only simulated robots run until the FMS is complete (Darren, 4 December 2026), and they stop for one another (decision 34), so this is safe for the interim |
| 45 | Dispatch in fleetcore | `apps/mission/dispatcher.py`, run by the active fleetcore once a clock second, only if not halted (rule 2): it follows each mission from the robot's live state (order id, last node, action states, lamp), requeues a mission not yet loaded when its robot faults, goes offline or enters maintenance (a loaded one stays, and fails only if its robot is taken out of service), carries out cancellations with `cancelOrder` (and `stopIrradiation`), allocates, and sends a robot idle on a station for 10 s to the nearest free parking station. UV: the lamp is asked for only at the station, with the robot online and outside UV-prohibited zones (rule 1); if it goes off early the mission fails with the time it got | Build spec section 3: only fleetcore decides what robots do. The once-a-second step keeps database work bounded; traffic at 5 Hz comes with S6 |
| 46 | Acting only on fresh live state | A robot that is online but whose newest report (its own VDA 5050 timestamp) is more than 5 s behind the FMS clock is stale: the dispatcher leaves it alone (no following, allocating or parking; a cancellation still goes) and logs a warning once. An order counts as not taken only when the robot reported, more than 15 s after it was sent, that it runs something else | Found on the live run: at 20x the bridge fell behind (about 600 messages a second; live state lagged by over a minute and growing), the dispatcher read old state as "did not take the order", requeued, and sent a second order the robot refused. Rule 2, fail to stop: unknown state means no new action. A robot clock more than 5 s behind makes the robot unusable, with a log line saying so, which is the safe failure |
| 47 | Missions in scenarios | A scenario's `missions:` lists missions or generators (`generate`, `every_s`, `stations`, `priorities`). Live runs ask the FMS for them through intake, as the simulator workload (`requested_via = simulator`), at their simulated times; headless runs have no FMS and skip them. Tests run the real dispatcher and intake in-process with the simulator in step (`apps/mission/tests/harness.py`), so 100 missions run in about 30 s and repeat exactly | The simulator stays a client of the FMS (FMS-DEV-01). `hundred_missions` runs live at 10x, not 20x: the bridge keeps up with ten robots at 10x (under 1 s lag), and at 20x falls behind (decision 46) |
| 48 | Reservations are resources held | Traffic reserves resources, not slots in a space-time grid: a node (one robot), one direction of an edge (one robot), or a whole corridor (one robot, either way). Each robot holds at least 10 s of travel ahead (`HORIZON_S`), and the time window it is expected to use each in is carried for the screens. Reservation runs five times a clock second in fleetcore | FMS-TRF-01 allows "space-time A* or equivalent". Holding what is ahead keeps robots apart however late or early they run, which a time-slot plan does not without constant re-planning. Robots really do run late (obstacles, people, a slow bridge) |
| 49 | Corridors and where robots stop | A corridor is a run of two-way edges narrower than twice the widest robot plus 0.4 m, joined through nodes with nothing else attached; a narrow spur is a corridor of one edge. A robot may stop only at a node outside corridors and no-stopping zones, and never on a corridor's mouth, going in or coming out, except where its route turns back at the dead end of a corridor it holds (a station at the end of a spur). Everything up to the next such node is reserved together or not at all. Whatever else, a robot holds the nodes under it | FMS-TRF-02 and FMS-TRF-05. A robot that stopped inside a corridor, or at its mouth, would block it for everyone. Corridors queue by priority, then by when the robot was given its route (FIFO with priority) |
| 50 | Horizon release | A robot's order releases only the nodes it has reserved, and carries the rest of its route as unreleased horizon. As more is reserved, VDA 5050 order updates (orderUpdateId + 1, starting at the last released node) release it. What it has passed is freed as its reported `lastNodeSequenceId` moves on | Rule 4: a robot is never released more than it holds. This replaces S5's whole-path orders (decision 44) |
| 51 | Deadlocks and nudges | A robot that cannot reserve waits for every robot holding part of what it needs. A group of robots waiting on each other (a strongly connected part of that wait-for graph) for 2 s, all stopped, is a deadlock. The lowest-priority robot that can move (then the one given its route last) goes to the nearest free place off the others' routes: a dead end (a passing place by preference, or the end of any spur) unless a node others pass through is a minute nearer, else back along its path. Its route is re-planned from there, and once there it waits until the others no longer need its next nodes, at most 90 s, or until another robot waits for something it holds there (judged only once all of it is there). Each is a `traffic_deadlock` row; one unresolved for 60 s is an alert, and so is any robot kept waiting 10 minutes. A robot kept waiting 3 s by an idle robot asks it to move aside, unless that robot has a mission under way (loading, irradiating) | FMS-TRF-03. Each rule here came from a jam found in the 8-hour scenarios: with only the first holder counted, a swap hid behind a robot passing through; sent to a junction, or let back out by waits left over from the deadlock, the victim took the way straight back and the same deadlock came again. A robot's nodes are judged from the node it last passed and its neighbours, not the nearest node anywhere, which on the grid was sometimes a spur end beside the aisle |
| 52 | Lost link | A robot that is offline, or whose state is stale (decision 46), keeps everything it holds and is given nothing new. An operator with `operator.traffic` (Fleet operator, Site admin) can release an offline robot's reservations, with a reason: it keeps only the node it was last seen on and its route is cancelled. The request is audited by the API and carried out by fleetcore, through Redis | FMS-TRF-07. Only fleetcore writes reservations (rule 5). An online robot is refused (409): it frees what it holds as it moves |
| 53 | Traffic in fleetcore | The dispatcher hands routes (missions, parking) to traffic, which sends every order. fleetcore mirrors traffic's state to Redis (`fleet:traffic`), which the API reads and a fleetcore taking over the lock restores from | One writer, and a failover keeps the reservations robots are driving on |
| 54 | The simulator referees | Each step the simulator checks every pair of robots for outlines that overlap (Shapely) and counts collisions; it also keeps the longest time any robot was held up by another. Scenarios can mark passing places (`passing:`). The virtual robot now keys an order's edges by sequence id, not node pair: a route round a loop crosses the same edge twice | The S6 acceptance asks for "no collisions reported by the simulator". The edge bug sent a robot down the wrong edge's limits when the horizon repeated an edge |
| 55 | Not in S6 | The UV room exclusion of FMS-TRF-08: an irradiating robot holds its station node and approach, as any robot at a station does, but no exclusion round the room yet, because rooms are not yet modelled on the map. Doors and lifts (FMS-TRF-09, 10), congestion-based edge costs (FMS-TRF-06) and local deviation (FMS-TRF-04) are later slices | Recorded so they are not taken as done. There are no physical robots until the FMS is complete, so nothing is irradiated near people meanwhile |
| 56 | The fleet app | `apps/fleet` holds the fleet stop, resuming, alerts and the live map's WebSocket feed, with tables `fleet_command` (every stop and resume) and `fleet_alert`. `/api/fleet/` and `/ws/fleet/<floor_id>/` | The build spec names `fleet` among the API groups. Blue has no live screens, so the feed follows Channels' own pattern |
| 57 | A stop goes straight out | `POST /api/fleet/stop/` writes `startPause` for every registered robot straight to the outbound stream the bridge publishes, in one Redis pipeline, before anything else, and marks each robot stopped in Redis (`fleet:stopped`). fleetcore then holds the stop: it tells every stopped robot again each second, gives a stopped robot no new orders, takes none of its missions from it, and lets traffic leave its reservations as they are. A stop needs no reason and asks no question | Rule 7: within 1 s. Going through fleetcore would add up to a tick and fail if fleetcore were down, the moment a stop matters most. This is the one exception to rule 5's "only fleetcore publishes": an instant action to stop, never an order or a reservation. Rule 2 is untouched: a stop only ever stops more |
| 58 | Lamp off with a stop | A robot whose lamp is on is also sent `stopIrradiation` with the stop | A stopped UV robot must not keep irradiating a room people may now enter. The robot's own interlocks still apply (rule 1): this adds to them and replaces nothing |
| 59 | Resuming | Per robot or per floor (`POST /api/fleet/robots/<id>/resume/`, `.../floors/<id>/resume/`), with a reason, refused (409) if nothing there is stopped. The API asks fleetcore through Redis (`fleet:resume`); fleetcore unmarks the robot and sends `stopPause`, and its work carries on where it stopped | Rule 7 and FMS-SAF-08: resuming is deliberate. Resuming sends work to robots, so it stays with the one writer (rule 5) |
| 60 | Who may stop and resume | `operator.fleet_stop`: Fleet operator, Site admin, Infection control and Maintenance. `operator.fleet_resume`: Fleet operator and Site admin. Requesters may do neither | Stopping is safe for anyone who works with the robots to have; resuming is a judgement that it is safe to go on. Requesters only ask for deliveries and are not trained on the fleet. Darren to confirm |
| 61 | Alerts | One `fleet_alert` row per open problem, keyed so the same problem is not raised twice: a fleet stop (critical), a robot offline, a robot faulted or e-stopped, a robot kept waiting 10 minutes, a deadlock unresolved for 60 s (critical), a mission failed, and fleetcore halted (critical). An alert about a condition clears itself when the condition ends; one about an event (a mission failed) clears when acknowledged. Acknowledging is audited. Raised by fleetcore, the dispatcher and traffic | S6 logged its alerts only to the log; the operator screen needs them in one place. Alerts by email or SMS are a later slice |
| 62 | The live feed | Each WebSocket connection reads Redis (live state, traffic's mirror, stops) twice a second and Postgres (missions, alerts, robots) once a second, and sends `robots` every time and everything else only when it changed. The token comes in the query string; the person must have the operator app (4401, 4403 and 4404 close codes otherwise) | Build spec section 6: read-only, positions at 2 Hz. A handful of operator screens, so polling per connection is simpler than a channel-layer fan-out and has nothing to go out of step. A browser cannot set headers on a WebSocket |
| 63 | The map in SVG | The live map is SVG, like the Maps page's preview, not react-konva | 20 robots, a few hundred nodes and the grid as one image draw well in SVG; it keeps one way of drawing maps in the project, needs no new dependency, and can be tested with Testing Library. react-konva is allowed by the build spec and can replace it if a larger site needs canvas |
| 64 | Not in S7 | A physical fleet stop button at the desk (FMS-SAF-08 asks for one beside the screen's button): it can call the same API when the hardware is chosen. Alerts by email, SMS or pager, and KPIs, are later slices | Recorded so they are not taken as done |
| 65 | One MQTT client per interface | The bridge's MQTT client ID is `fms-vdabridge-<interface>` | With one fixed ID, a test's bridge and a running development bridge on the same broker kept knocking each other off, so heartbeats were lost: the S4 live test failed whenever the dev stack was running. Production runs one bridge, on one interface, so nothing changes there |
| 66 | Energy on the robot model | Each robot model holds its battery (Wh), what it draws standing, driving at full speed and with the lamp on, its charging rate, and its charge levels: opportunistic 60%, must charge 25%, critical 15%, and the reserve 15% it must still have on reaching a charger after a mission. Edited on the Robot models page. The simulator copies a scenario model's battery and levels to it | FMS-NRG-03 asks for levels per robot model, with the spec's defaults. The FMS cannot predict energy without knowing what a model draws (FMS-NRG-01). Blue keeps such settings on the record they belong to |
| 67 | Predicting energy | A trip costs (standing + full driving power) x its travel time on the route graph; handling and waiting cost standing power, the lamp its own | Drive power is drawn in proportion to speed, so this overestimates (travel time includes turning, braking and slow edges): any error keeps more reserve, not less. Payload, lifts and battery health (FMS-NRG-01, 05) refine it later |
| 68 | Charging is a mission | A charge is a mission the FMS gives itself: kind `charge`, requested by `fms`, statuses `to_charger` and `charging`, and tasks navigate, dock and charge. Its charger is reserved by it: one active charge mission per charger is a database constraint. It shows on the operator screen with every other mission, and an operator may cancel it | FMS-NRG-04: chargers are reserved resources. The data model already names a `charge` kind and task. One lifecycle and one log for everything a robot does |
| 69 | Who charges when | Below critical, a robot gives back a mission it has not started (assigned, or on its way to the source or area) and goes to charge at once; a loaded payload or a lamp already on carries on. Below must-charge it gets no new mission and charges as soon as it is free. Idle 10 s below its opportunistic level it charges instead of parking. The most urgent go first, then the lowest battery | FMS-NRG-03. The spec's table sends a loaded payload with a critical battery to the nearest drop-off station. Here it goes on to its own destination, because the assignment check (FMS-NRG-02) gave it the mission only if it could finish and still reach a charger with 15% left: a critical battery mid-delivery means the prediction was badly wrong. Diverting to a drop station is left for when it is seen |
| 70 | Charging and missions | A robot charges to 98%. Once above its opportunistic level it is offered for missions while still on the charger; taking one ends the charge (`stopCharging`). A mission is given only if, after it and the trip to the nearest charger, the robot keeps its reserve (FMS-NRG-02). On a floor with no charger only the mission itself is counted | Robots are not kept from work longer than needed. The check uses the nearest charger, not the nearest free one: which chargers will be free when the mission ends is not known when it is given |
| 71 | Staggering and making way | While missions wait, at most half the robots in service charge for opportunity at once (`FLEET_PEAK_CHARGING_FRACTION`); robots that must charge are never held back. A robot that must charge and finds every charger taken makes one charging only for opportunity give way, if that robot is at least 10% above its own must-charge level and 10% above the needy one; it is sent to park | FMS-NRG-04. "Peak demand" is read as work waiting: the simplest signal the FMS has now, and the one that matters. Half is a guess for the simulation in FMS-SCH-07 to tune |
| 72 | Parking by demand | An idle robot that needs no charge parks at the free space with the least average travel to where missions began in the last two hours (pickups of transports, stations of UV cleans), plus a quarter of its own trip there. With no recent work, the nearest space | FMS-SCH-06 asks for demand-weighted parking near forecast pickups. The recent past is the forecast until there is a better one (telemetry, S10) |
| 73 | Battery alerts | Critical alerts for a robot below its critical level (cleared once it charges above it) and for a robot that must charge but can reach no charger. Raised and cleared only when the level is crossed | FMS spec 11 table: "Battery critical: operator if robot cannot reach charger" |
| 74 | Not in S8 | Battery health and replacement forecasts (FMS-NRG-05), battery swap stations (FMS-NRG-07), quick charging (FMS-NRG-08), reserving UV robots' charge ahead of booked windows (FMS-SCH-03), and patrols as an idle robot's second choice (FMS-SCH-06, S9). A mission needing more than the gap between the opportunistic level and the reserve waits until some robot has charged above it | Recorded so they are not taken as done. Robots below 60% charge when idle, to 98%, so the long mission is taken once one has |
| 75 | Runs that lose their process | A simulator run marks itself alive in Redis every 5 s from a thread of its own. A run shown running but not marked alive for 20 s is closed when runs are listed or a stop is asked for: stopped if a stop was asked for, else failed, with the reason | The development Celery worker restarts whenever Python code changes, as runserver does, and a live run was left "stopping" for ever after one did. Only the runner wrote a run's end |
| 76 | Where a run is, and where missions go | The Simulator page shows each run's site and floor, as the operator map's floor list names them. The operator map lists the floor's active missions (where each goes, its status and robot, or that it waits for one) and shows each robot's mission route on its row. Robots are not named on the map: each is drawn in one of 20 colours (no reds or greys, which mean stopped or faulted, and offline), shown as a swatch by its name in the list; its name shows on hovering | Asked for by Darren while reviewing S7 and S8: robot names overlapped station names. Beyond 20 robots on a floor colours repeat |

### Deviations from blue, in one table

| Area | Blue | FMS |
| --- | --- | --- |
| Django | 4.2 | 5.2 LTS |
| Server | gunicorn (WSGI) | daphne (ASGI), Channels |
| Database | Postgres, or SQLite locally | Postgres only |
| Audit | Per-domain history tables | One `core_audit_log` |
| Robot messaging (S3) | None | Mosquitto, VDA 5050 over MQTT, `aiomqtt`, `pydantic`; `vdabridge` |
| Control loop (S3) | None | `fleetcore`, an asyncio service, one instance by Postgres advisory lock |
| Live state (S3) | None | Redis |
| Simulator (S4) | None | `apps/sim`: virtual VDA 5050 robots, YAML scenarios, a shared clock for faster than real time |
| Live screens (S7) | REST only | A WebSocket feed (Channels) for the live map; the map drawn in SVG |
| Geometry (S2) | None | GeoJSON in JSONB, Shapely, NetworkX, NumPy |
| Hosting | AWS only | On-site server pair for the live fleet; AWS for simulation, backups and analytics |
| Users | Staff, advisers, customers, APRA; MFA | Staff only; MFA can be copied later |

## 5. S0: what was built

See the README's slice log. Acceptance, checked on 4 December 2026:

- `pnpm dev` started Postgres, Redis and Mosquitto, migrated, and ran Django, the Celery worker and beat and both Vite servers.
- The seeded administrator signed in through the dev proxy, got a token, and `/api/auth/me/` returned them; a wrong password got 400.
- Pre-push checks pass: 17 Django tests, 5 front-end tests, lint clean, no missing migrations.
- With `DEBUG=False` under daphne, `/health/`, `/auth/`, `/operator/`, the built assets and `/admin/` all answered 200.

## 6. S2: map service

Built: `apps/robot` (robot models) and `apps/map` (versions, nodes, edges, zones, the current pointer, grid import, checks, publishing, rollback), the sitecore Maps and Robot models pages. Decisions 19 to 24.

Acceptance, checked on 4 December 2026:

- A published version cannot change: the API answers 409, the models raise `MapLocked`, and Postgres triggers refuse `UPDATE`, `DELETE` and `INSERT` on the version and everything in it (`apps/map/tests/test_versions.py`, `PublishedNeverChangesTest`).
- Rollback moves a floor back to an earlier version, audited with its reason, in 47 ms against the dev server (the test asserts under 60 s).
- An unreachable station is flagged, per robot model: with a 0.7 m corridor to Ward 3, the 1.0 m tug is warned it cannot reach Ward 3 while the 0.6 m UV robot is not (`apps/map/tests/test_checks.py`).
- Live, against `runserver`: upload of a PGM and YAML, graph import, checks, a publish refused until warnings were acknowledged, a 409 on changing the published version, a second version, rollback, and the audit rows.
- Pre-push checks: 108 Django tests, 22 front-end tests, lint clean, no missing migrations.

## 7. S3: robots and bridge

Built: robots and the append-only `robot_event` (`apps/robot`), live state in Redis (`apps/robot/live.py`), VDA 5050 2.x messages and the MQTT bridge (`apps/bridge`, `manage.py run_vdabridge`), and fleetcore's first duties: the advisory lock, the heartbeat and the watchdog (`apps/fleetcore`, `manage.py run_fleetcore`). Both run under `pnpm dev` and supervisord. The sitecore Robots page shows each robot's live state. Decisions 25 to 31.

Acceptance, checked on 4 December 2026:

- Recorded sample messages pass and fail as expected: 9 valid and 20 invalid messages in `apps/bridge/samples/`, each invalid one refused for its stated reason (`apps/bridge/tests/test_samples.py`).
- A robot shows offline within 3 s of losing its connection. End to end over Mosquitto, through the real bridge and fleetcore, a robot reporting at 2 Hz that goes quiet showed offline in the API 2.52 to 2.54 s after its last message, and the watchdog marked it 2.52 to 2.63 s after (`apps/fleetcore/tests/test_offline_live.py`, run repeatedly). Live against the dev stack: 2.54 s, with heartbeats received and an invalid message recorded.
- One active fleetcore: a second instance stood by, and took over the lock as soon as the first stopped.
- Pre-push checks: 143 Django tests, 27 front-end tests, lint clean, no missing migrations.

## 8. S4: simulator

Built: `apps/sim`, the virtual robot (`agent.py`), the seeded engine (`engine.py`), scenarios (`scenario.py`, files in `scenarios/`), headless and live runners (`runner.py`), the scenario's FMS records (`setup.py`), `manage.py run_sim`, `/api/sim/` with the Celery task, and the sitecore Simulator page. Also the shared clock (`apps/core/clock.py`), used by fleetcore, the bridge and live state. Decisions 32 to 39.

Acceptance, checked on 4 December 2026:

- 20 virtual robots connect and report. End to end over Mosquitto, through the real bridge and fleetcore, all 20 of `twenty_robots` showed online in the API at once, every one still heard `fmsHeartbeat` at the end, and the bridge refused nothing (`apps/sim/tests/test_live.py`). Live against the dev stack at 20x: 20 of 20 online throughout and every robot completed its lap.
- The same seed gives the same run: two headless runs of `twenty_robots` with seed 42 have the same trace hash and counts, and seed 43 differs (`apps/sim/tests/test_runs.py`); `faults_and_changes` repeats too. Every message from all three scenarios is valid VDA 5050 to the bridge.
- Faster than real time: headless, 20 robots run at about 330x (300 s simulated in 0.9 s). Live with the FMS in the loop, 9.97x at 10x and 19.95x at 20x, with at most 0.24 s lag.
- Stopping a live run from its record ends it within a second or so, and it is recorded as stopped with its result.
- Found and fixed on the way: fleetcore stamped queued messages with wall time while the bridge judged their age on the FMS clock, so at 20x every heartbeat looked stale. Both now use the FMS clock. Registry refreshes and the heartbeat also cope with the clock going back when a run ends.
- Pre-push checks: 183 Django tests, 31 front-end tests, lint clean, no missing migrations.

## 9. S5: missions and dispatch

Built: `apps/mission` (missions, tasks, the append-only status log, intake with its rejection reasons, routing per robot model, the allocator, VDA 5050 orders, the dispatcher), run by fleetcore once a clock second; `/api/mission/` (ask, list, get, cancel, change priority, stations for forms); two new permissions; mission workloads in scenarios, asked of the FMS by live simulator runs. No screen yet: missions on the operator screen are S7. Decisions 40 to 47.

Acceptance, checked on 4 December 2026:

- 100 transport missions on 10 virtual robots all complete. In-process with the real intake, allocator and dispatcher (`apps/mission/tests/test_dispatch.py`): 100 of 100 closed in 1,335 simulated seconds, each through the whole lifecycle with every task done, shared 7 to 14 per robot. Live against the dev stack (`run_sim --scenario hundred_missions --speed 10`, over Mosquitto with the real bridge and fleetcore): 100 of 100 closed, the last after 1,308 s, shared 7 to 14 per robot, one requeue (an order refused because the robot was not where its last run had left it; the next robot took it).
- Each rejection reason is tested: all 12 codes (`apps/mission/tests/test_intake.py`), and the API's 201, 422 and 400 (`test_api.py`).
- The allocator beats greedy where greedy is wrong, weights lateness by priority, penalises low batteries, keeps the emergency reserve, solves 20 robots by 200 missions inside the 2 s budget, and falls back to greedy when out of time (`test_allocator.py`).
- Faults: a robot that faults before loading loses its mission to another; a loaded mission stays with its robot; maintenance under way fails it; cancelling stops the robot; idle robots park; a UV mission irradiates for its time, and a person interrupting it fails it. The same seed gives the same dispatch.
- Found and fixed on the way: the live run at 20x outpaced the bridge, and the dispatcher took stale state for refused orders (decision 46; three tests drive it with the bridge held back). `run_sim` read stations inside the event loop. Two robots meeting at a merge in the simulator each waited for the other; the lower serial now has right of way.
- Pre-push checks: 227 Django tests, 31 front-end tests, lint clean, no missing migrations.

## 10. S6: traffic

Built: `apps/traffic` (the route graph as resources and stopping places in `graph.py`; reservations, horizon release, deadlocks, nudges, lost links, the mirror in `manager.py`; `traffic_lock` and `traffic_deadlock`), run by fleetcore five times a clock second with the dispatcher handing it routes; `/api/traffic/` (reservations, releasing an offline robot); the `operator.traffic` permission; collision refereeing in the simulator; passing places in scenarios; the `crossing_paths` and `narrow_corridor` scenarios. No screen yet: reservations on the operator screen are S7. Decisions 48 to 55.

Acceptance, checked on 4 December 2026:

- No collisions and no unresolved deadlock over 8 simulated hours, in-process with the real dispatcher and traffic (`apps/traffic/tests/test_scenarios.py`, run with `FLEET_SOAK=1`). `crossing_paths` (6 tugs on a 3 x 3 grid of aisles, stations and parking on spurs): 937 of 960 missions closed, 0 collisions, 402 wait loops found, of which 298 needed a robot moved aside and the rest cleared by themselves, none left unresolved. `narrow_corridor` (4 tugs, two rooms joined by a 12 m corridor too narrow to pass in): 477 of 480 closed, 0 collisions, 2,910 corridor grants (station and parking spurs included), none left unresolved. The normal suite runs the first half hour of each.
- The longest any robot waited was 16 minutes on the grid and 20 on the corridor, at busy moments, and was logged as an alert each time it passed 10 minutes (2 and 5 times in 8 hours). Throughput is a matter for later tuning (congestion costs, FMS-TRF-06); safety is not affected.
- Live against the dev stack, over Mosquitto with the real bridge and fleetcore at 10x: `narrow_corridor` closed 14 of 15 missions in 15 simulated minutes with 0 collisions and 0.09 s lag; `crossing_paths` ran 30 simulated minutes with all 7 deadlocks resolved. Reservations were mirrored to Redis.
- Tests for the parts: a head-on meeting untangled through a passing place; one robot in a corridor at a time, first come first served, and priority before arrival; an idle robot in the way moved aside; an offline robot keeping its reservations until an operator releases them; no robot ever released a node it has not reserved, checked on every order sent; the mirror carried over to a new instance; the API's 202, 409, 404 and 400, and its audit row.
- The 100 missions of S5 still all close with traffic in the loop.
- Found and fixed on the way: the virtual robot keyed an order's edges by node pair, so a route repeating an edge in its horizon took the wrong edge's limits. Many traffic rules came from jams in the 8-hour runs (decisions 49 and 51).
- Pre-push checks: 241 Django tests (2 soak runs skipped), 31 front-end tests, lint clean, no missing migrations.

## 11. S7: operator screen

Built: `apps/fleet` (fleet stop and resume, alerts, the WebSocket feed); alerts raised by fleetcore, the dispatcher and traffic; fleetcore holding a stop and carrying out resumes; the `operator.fleet_stop` and `operator.fleet_resume` permissions; the operator screen in `frontend/operatorcore` (the live map, missions, robots, alerts, and the Stop fleet button on every page). Decisions 56 to 65.

Acceptance, checked on 4 December 2026:

- Fleet stop within 1 s: the `twenty_robots` scenario runs live in real time over Mosquitto with the real bridge and fleetcore. Once the robots are moving, the fleet is stopped as the API stops it, and each robot's time is measured from the request to the FMS holding that robot's own report that it has paused, so the way back is included. All 20 paused within 0.22 s (median 0.16 s); they stayed stopped (`apps/fleet/tests/test_stop_live.py`).
- Live updates arrive over WebSocket: tests through the real ASGI application show only signed-in people with the operator app get the feed, robots arriving twice a second with their live state, and traffic, missions, alerts and stops sent when they change, for that floor only (`test_feed.py`).
- UI tests in blue's framework (Vitest and Testing Library), 15 for the operator screen: the feed drawn on the map and moving robots without reloading; reconnecting after a drop but not when refused; changing floor; stopping with one click and no question; the button on every page and only for those allowed; the stop banner and resuming a floor with a reason; listing, asking for and cancelling missions, and intake's rejection shown; resuming one robot; alerts listed and acknowledged.
- With work under way, in-process with the simulator, dispatcher and traffic: every robot stops and stays still for a minute, no order goes out and no mission is taken from its robot or moved on; after resuming, every mission closes (`test_stop_dispatch.py`).
- The API: a stop reaches every robot, lamps off, recorded, audited and alerted; resuming needs a reason and is refused when nothing is stopped; who may do which; alerts raised once, cleared, listed and acknowledged. fleetcore: a stopped robot told again each second, a resume carried out, offline and fault alerts raised and cleared.
- Found and fixed on the way: the bridge's fixed MQTT client ID (decision 65), and a fleetcore test that only passed when an earlier test had left the selector event loop in place. fleetcore first checked alerts every clock second and read stops every tick, which at 10x slowed the S4 live run below its 9x floor about one time in three; alerts are now checked once a real second and stops read in one round trip at most twenty times a real second (every tick at normal speed).
- The S6 8-hour scenarios, rerun with traffic now writing alerts: the same results as S6 (937 of 960 and 477 of 480 missions closed, 0 collisions, none unresolved).
- Pre-push checks: 255 Django tests (2 soak runs skipped), 46 front-end tests, lint with no errors, no missing migrations.

## 12. S8: charging and idle

Built: battery, power draw and charge levels on the robot model, with an editor on the Robot models page; energy prediction (`apps/mission/energy.py`); charging in the dispatcher (`apps/mission/charging.py`): charge missions with their charger reserved, the three levels, the assignment check, staggering and making way; demand-weighted parking; battery alerts; the `charging_day` scenario. Also asked for along the way: each simulator run's location, the operator map's missions panel, and closing runs whose process has gone. Decisions 66 to 76.

Acceptance, checked on 4 December 2026:

- No robot below its critical level in an 8-hour simulated day: `charging_day` (8 tugs with 300 Wh batteries, 3 chargers, 720 missions), in-process with the real dispatcher and traffic (`apps/mission/tests/test_charging_day.py`, run with `FLEET_SOAK=1`). The lowest any robot went was 17.6%, the level it started the day at (critical is 15%); after the start no robot went below 58%. 130 charges, every robot charging 12 to 21 times; 717 of 720 missions closed; 0 collisions. Each robot's level is read from the simulator's own energy, not from what the FMS was told. The normal suite runs the first two hours.
- Opportunistic charging kept the fleet above its must-charge level all day, so the day itself did not need the must-charge, critical and making-way rules. Tests for those parts: a robot below must-charge gets no mission, charges, then takes it once above its opportunistic level, which ends the charge with `stopCharging`; a robot gone critical gives back its unstarted mission, charges and raises a critical alert, cleared once it is above critical; no mission that would leave less than the reserve at a charger; only a fraction of the fleet charging for opportunity while missions wait; a robot that must charge taking the charger of one charging for opportunity; an alert when no charger can be reached; an idle robot charging then parking, and parking near recent demand or else nearest.
- The S5 hundred missions, the S6 scenarios and the S7 fleet stop tests pass unchanged.
- Pre-push checks: 276 Django tests (3 soak runs skipped), 50 front-end tests, lint with no errors, no missing migrations.
