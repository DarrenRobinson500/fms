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

That starts Postgres, Redis and Mosquitto in Docker (`docker-compose.dev.yml`), applies migrations, and runs Django (ASGI, port 8100), the Celery worker and beat, and the front ends.

The first time, seed the functions (Requester, Fleet operator, Infection control, Site admin, Maintenance) and create the administrator from `ADMIN_EMAIL` and `ADMIN_PASSWORD`:

```bash
python manage.py seed_core
```

| Address | What |
| --- | --- |
| http://localhost:5277/auth/ | Sign in |
| http://localhost:5278/operator/ | Operator screen |
| http://localhost:5280/site/ | Site setup: sites, floors, stations |
| http://localhost:5279/coreadmin/ | People: people, functions and what they may do, the audit log |
| http://localhost:8100/admin/ | Django admin |
| http://localhost:8100/health/ | Health, with the latest migration per app |

Ports are chosen so the FMS runs alongside blue: Postgres on 5434, Django on 8100, Vite on 5277 to 5280. Redis is on 6379 and Mosquitto on 1883.

`pnpm services:stop` stops the containers; `pnpm services:reset` also deletes the database.

## Testing

```bash
python manage.py test             # Django (needs the Postgres container: pnpm services)
pnpm test                         # front ends (Vitest)
pnpm lint                         # front ends (ESLint)
```

The pre-push hook runs all three, plus a check for missing migrations, and blocks the push if any fail.

## Layout

| Folder | What |
| --- | --- |
| `fleet/` | Project package: settings, URLs, ASGI, Celery |
| `apps/` | Django apps, one per area: `core` (people, functions, audit log), `site` (sites, floors, stations); `map`, `robot` and the rest as their slices arrive |
| `frontend/` | pnpm workspace: `auth` (sign in), `operatorcore` (operator screen), `sitecore` (site setup), `coreadmin` (people), `shared` (sign-in, the shared header, colours) |
| `docs/` | The FMS specification and the build spec |

## Who may do what

Each person holds functions (roles). A function opens apps (read their pages) and may hold permissions to change one kind of record; both are set on the People app's Functions page, by an administrator only. `apps/core/tests/test_permissions.py` holds the table of what each seeded function may do.

Every change made through the API is written to the audit log (`core_audit_log`) in the same transaction, and the log cannot be changed or deleted, even directly in the database. The Django admin is read-only for the same reason: changes there would not be audited.

## Deploying

`Dockerfile` builds one image: the front ends are built with Node, then Django, Celery worker and beat run under supervisord, as in blue. The on-site server pair and the AWS simulation environment come in later slices.

## Slice log

| Slice | What it added |
| --- | --- |
| S0 Skeleton | Project, settings and environment handling from blue; dev stack (Postgres, Redis, Mosquitto) and `pnpm dev`; Celery on blue's database broker; ASGI with Channels; users and staff profiles with token sign-in (`/api/auth/login/`, `logout/`, `me/`); `seed_core`; `/health/`; sign-in and operator shell front ends; pre-push hook; Dockerfile |
