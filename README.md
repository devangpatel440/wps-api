# Warehouse Management System: API

This is the Django REST Framework API for the WMS take-home. The overview, design and AI-usage documents are in the UI repository: https://github.com/devangpatel440/wms-web (see `README.md`, `DESIGN.md` and `AI_USAGE.md` there).

**Hosted API:** https://wps-api-indol.vercel.app (health check: https://wps-api-indol.vercel.app/health/), used by the hosted UI at https://wms-web-five.vercel.app.

## Supported runtime

- **Python 3.12.** Python 3.11 also works. Dependencies are pinned in `requirements.txt`: Django 5.2 LTS, DRF 3.16, django-cors-headers, dj-database-url and psycopg 3.

## Setup

```bash
python -m venv .venv
. .venv/bin/activate                    # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export SQLITE_PATH=./db.sqlite3         # optional; this is the default location
export EVAL_ADMIN_PASSWORD=...  EVAL_AUDITOR_PASSWORD=...  EVAL_TECHNICIAN_PASSWORD=...
# usernames default to demo_admin / demo_auditor / demo_technician (EVAL_*_USERNAME overrides)

python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

The readiness check is `GET /health/`, which needs no authentication and returns `{"status": "ok"}`. `GET /` returns the same response.

## Management commands

| Command | Effect |
|---|---|
| `seed_demo` | **Idempotent.** Creates the 25 locations and `SHUTTLE-01` if they are missing. Creates or updates the three demo accounts from the `EVAL_*` variables (a missing password leaves an existing account unchanged and never falls back to a default). Generates the deterministic 14-day sample history **only when there are no pallets at all**. It never deletes or duplicates anything. `--skip-history` skips the sample data. |
| `reset_demo --yes` | **Destructive.** Deletes all pallets, movements and the shuttle, then runs `seed_demo` again. It refuses to run unless `SQLITE_PATH` is set explicitly and `DATABASE_URL` is not set, so it cannot touch the hosted database. User accounts are kept. |

`evaluation.json` runs `python manage.py seed_demo` after migrations, sets `ALLOWED_HOSTS` and CORS for the evaluator's UI URL, and sets `ready_path` to `/health/`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `SQLITE_PATH` | `./db.sqlite3` | SQLite file (used when `DATABASE_URL` is unset) |
| `DATABASE_URL` | – | Hosted Postgres connection string. If set, it takes priority over SQLite |
| `DJANGO_SECRET_KEY` | dev-only fallback | **Required when hosted** |
| `DJANGO_DEBUG` | `false` | |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated UI origins |
| `CORS_ALLOWED_ORIGIN_REGEXES` | – | Optional, e.g. for Vercel preview URLs |
| `DJANGO_SECURE` | `false` | When hosted, trust `X-Forwarded-Proto` and send HSTS |
| `TOKEN_TTL_HOURS` | `12` | Session token lifetime |
| `LOGIN_THROTTLE_RATE` | `60/min` | Login attempts per client IP |
| `EVAL_*_USERNAME` / `EVAL_*_PASSWORD` | – | Demo accounts for `seed_demo` |

See `.env.example`. It contains placeholders only.

## API summary

All endpoints except login and health require `Authorization: Bearer <token>`.

| Method and path | Roles | Notes |
|---|---|---|
| `POST /api/auth/login/` | public | `{username, password}` returns `{token, user}` |
| `POST /api/auth/logout/` · `GET /api/auth/me/` | any | |
| `GET /api/locations/` | any | 25 locations, each with its current pallet, plus a summary |
| `GET /api/pallets/?status=&q=` · `GET /api/pallets/{id}/` | any | Pallet detail includes its movements |
| `GET /api/movements/?limit=` · `GET /api/shuttles/` | any | |
| `POST /api/operations/load/` | technician, admin | Returns 400 for field errors, 409 if the location is occupied or the shuttle is unavailable |
| `POST /api/operations/unload/` | technician, admin | `{location, pallet_id}`. Returns 409 if the location is empty or its pallet has changed |
| `GET /api/dashboard/` | auditor, admin | Counts, 7-day history, items, oldest pallets, per-column occupancy |
| `GET/POST /api/users/` · `PATCH /api/users/{id}/` · `POST /api/users/{id}/password/` | admin | Admin accounts are protected; access removal is a deactivation |

## Tests

```bash
python manage.py test        # 27 tests: auth, permissions, load/unload rules, races, history, seed idempotency
```

## Local vs hosted

| | Local / evaluation | Hosted (Vercel) |
|---|---|---|
| Database | SQLite at `SQLITE_PATH` | Neon Postgres via `DATABASE_URL`. Vercel's filesystem does not persist, so SQLite is never used when hosted |
| Server | `runserver` | `@vercel/python` serverless function (`vercel.json` → `config/wsgi.py`) |
| Migrate and seed | Run by the evaluator | Run once from a developer machine with `DATABASE_URL` and the hosted `EVAL_*` passwords exported |
| Concurrency | SQLite serialises writes. The partial unique constraints guard against double-booking | A `select_for_update` lock on the shuttle row serialises operations |

On SQLite, `select_for_update` does nothing, so concurrent safety comes from the database constraints and SQLite's single writer. On a cold start the hosted API can take a few seconds to answer the first request.

### Deploy steps (Vercel + Neon)

1. Import the repo into Vercel. In the project's Storage tab, add **Neon Postgres** (free). This sets `DATABASE_URL`.
2. Add `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS=.vercel.app`, `CORS_ALLOWED_ORIGINS=https://<ui-domain>` and `DJANGO_SECURE=true`.
3. On your own machine, run the following against the hosted database:

   ```bash
   DATABASE_URL=... EVAL_ADMIN_PASSWORD=... EVAL_AUDITOR_PASSWORD=... EVAL_TECHNICIAN_PASSWORD=... \
     python manage.py migrate --noinput && python manage.py seed_demo
   ```
