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

Open <http://localhost:8000> and sign up. **The first account created becomes
the admin, and it is the only account** — Orbix ships no default credential,
and a second signup is refused by the database. You will be shown a **recovery
code once**: write it down. It is how you reset the password, and the only
other way in is `docker compose exec app python -m app.reset_password` on the
machine itself. No email is sent and none is needed.

That account arrives with a small demo database already attached — invented
customers and orders, seeded into the same Postgres, read-only, never leaving
your machine. Publish an endpoint from it to see the shape of the thing before
connecting a database of your own.

`.env.example` ships `ENVIRONMENT=development` because the quickstart serves
plain HTTP, and production mode uses a cookie that browsers only accept over
HTTPS. Read `SECURITY.md` and `OPERATIONS.md` before putting an instance on
the internet — in particular, back up `/app/secrets/secrets.json`, which holds
the only copy of the key that decrypts your stored database credentials.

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

A multi-arch all-in-one image publishes to GHCR on every green `main`.

## Development

```bash
source venv/bin/activate       # always; tests assume the venv
pytest tests/unit              # 249 cases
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

The maintainer's working documents — product scope, the decision log, the
lessons log, runbooks and the roadmap — are kept outside this repository.

## Status

Orbix is being reshaped from a SaaS product into an open-source, agent-native
query layer. Billing, plan tiers and the licence server are gone from this
edition. The scheduler and the GraphQL proxy are still present and still being
removed. An MCP server and `/llms.txt` do not exist yet.

## Licence

[GNU AGPL-3.0](LICENSE). Copyright © 2026 Vineal Shiloh.

Run it, modify it, self-host it, use it commercially — all permitted, and
nothing you do privately creates an obligation.

The one condition that matters: if you run a **modified** Orbix as a network
service for other people, you have to publish your modifications under the
same licence. Using unmodified Orbix to serve your own APIs triggers nothing.
Neither does modifying it for internal use.
