# Orbix

Turn a SQL database into read-only REST APIs. Self-hosted, one compose file.

Connect a database, declare endpoints over its tables, and get REST endpoints
with filtering, sorting, pagination and column selection — in JSON, CSV or
Parquet. Nothing you declare can write to your database: every mutating HTTP
verb is refused at the transport layer with `405 Allow: GET`.

## Quickstart

**You need Docker first.** Install [Docker Desktop](https://docs.docker.com/get-started/get-docker/)
(macOS, Windows) or Docker Engine (Linux) — nothing here installs it for you.
Check it is working with `docker --version`.

```bash
git clone https://github.com/VinealShiloh/Orbix-API.git
cd Orbix-API
cp .env.example .env       # no edits needed
docker compose up --build
```

That builds the app, starts Postgres and Redis, applies every migration,
generates its own secrets and serves on port 8000. No Python install, no
database setup, no API keys and nothing to edit first.

Open <http://localhost:8000> and sign up with your own email and password.
**That account is the admin, and the only account on this install.** There is
no default password to look up or change. You will be shown a **recovery code
once**: write it down. It is how you reset the password, and the only
other way in is `docker compose exec app python -m app.reset_password` on the
machine itself. No email is sent and none is needed.

That account arrives with a small demo database already attached — invented
customers and orders, seeded into the same Postgres, read-only, never leaving
your machine. Publish an endpoint from it to see the shape of the thing before
connecting a database of your own.

`.env.example` ships `ENVIRONMENT=development` because the quickstart serves
plain HTTP, and production mode uses a cookie that browsers only accept over
HTTPS.

**Before putting an instance on the internet**, read `SECURITY.md`, then:

- put it behind a reverse proxy that terminates HTTPS, and set
  `ENVIRONMENT=production` in `.env`
- set a real `PLATFORM_DB_PASSWORD` in `.env` before the first start
- back up the generated keys, separately from the database. They are the only
  thing that can decrypt your stored database credentials:

  ```bash
  docker compose cp app:/app/secrets/secrets.json ../orbix-secrets.json
  ```

| Service | URL | Purpose |
|---|---|---|
| App | http://localhost:8000 | Web UI and API endpoints |
| Health | http://localhost:8000/health | Status and DB connectivity |
| Platform DB | localhost:5432 | Orbix's own Postgres |
| Redis | localhost:6379 | Snapshot cache for scheduled jobs |

## Databases it talks to

7 driver modules, 12 connector types, 4 dialects.

| Dialect | Connectors |
|---|---|
| PostgreSQL | self-managed, Supabase, Neon, Amazon RDS, Google Cloud SQL |
| MySQL | self-managed, Amazon RDS, Google Cloud SQL, PlanetScale |
| SQL Server | self-managed, Azure SQL |
| ClickHouse | self-managed |

SSL is enforced on every cloud connector. Connection hosts are checked against
an SSRF guard that rejects private, loopback and cloud-metadata addresses.

## Using an endpoint

```bash
curl -H "X-API-Key: $KEY" \
  "http://localhost:8000/api/customers?status=active&sort=-created_at&limit=50"
```

| Parameter | Does |
|---|---|
| `?column=value` | filter (operators: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `like`, `in`) |
| `?sort=-column` | sort, `-` for descending |
| `?limit=` `?offset=` | paginate — max page size 1000 |
| `?fields=a,b,c` | restrict columns |
| `?format=json\|csv\|parquet` | response format |

Each endpoint also publishes its own OpenAPI spec.

## Docker

```bash
docker-compose up -d           # background
docker-compose down            # stop, keep data
docker-compose down -v         # stop and wipe
docker-compose logs -f app     # tail logs
```

### Without cloning

An all-in-one image — app, Postgres and Redis in one container, for amd64 and
arm64 — is published to GHCR from `main`:

```bash
docker run -d --name orbix -p 8000:8000 \
  -v orbix-data:/var/lib/postgresql/data \
  -v orbix-secrets:/app/secrets \
  ghcr.io/vinealshiloh/orbix:selfhost
```

Keep both volumes: one holds the data, the other the keys that decrypt it. See
[docker/selfhost/README.md](docker/selfhost/README.md) for backups and upgrades.

## Development

Needs Python 3.13. The unit tests use no database and no network.

```bash
python3.13 -m venv venv        # once
source venv/bin/activate       # every time; tests assume the venv
pip install -r requirements.lock
pytest tests/unit
pytest tests/unit/test_api_proxy_helpers.py -k filter    # a single test
```

## Where things are

| | |
|---|---|
| `app/routes/` | HTTP surface; `api_proxy.py` is the query path |
| `app/drivers/` | database drivers |
| `app/services/` | business logic |
| `app/templates/` | Jinja UI |
| `migrations/` | schema migrations, auto-applied at boot |

## Project documents

| | |
|---|---|
| `ARCHITECTURE.md` | the seams that are not obvious from the code |
| `SECURITY.md` | what Orbix protects against, what it does not, how to report a hole |
| `CLAUDE.md` | rules for AI agents working in this repo |
| `LICENSE` | GNU AGPL-3.0 |

## Status

Working today: REST endpoints, an OpenAPI spec for each one, API keys,
analytics and scheduled snapshot refreshes. GraphQL is experimental and its
routes will change.

## Licence

[GNU AGPL-3.0](LICENSE). Copyright © 2026 Vineal Shiloh.

Run it, modify it, self-host it, use it commercially — all permitted, and
nothing you do privately creates an obligation.

The one condition that matters: if you run a **modified** Orbix as a network
service for other people, you have to publish your modifications under the
same licence. Using unmodified Orbix to serve your own APIs triggers nothing.
Neither does modifying it for internal use.
