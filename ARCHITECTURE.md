# Architecture

> Replaced in place. Derived from the code — no human approval needed, but every
> claim here must be checkable against the source.
>
> **Only what is NOT obvious from reading the code.** If a sentence here restates
> what a reader would see anyway, delete it: that sentence is a future lie.
>
> Supersedes `docs/ARCHITECTURE.md` and the previous root `ARCHITECTURE.md`.
> Describes the system **as it is today** — after the Sprint 1 billing removal
> of 2026-12-10 — not as planned. Plans live in `ROADMAP.md`.
>
> Line numbers shift on every edit to `api_proxy.py`. Treat them as a starting
> point and re-grep before relying on one. Three separate counts of
> `_proxy_get_impl`'s length were wrong in a single day, each off by a
> different amount, because reading stops in the wrong place. Ask the parser:
>
> ```
> python -c "import ast,pathlib; t=ast.parse(pathlib.Path('app/routes/api_proxy.py').read_text()); \
> print([(n.name,n.lineno,n.end_lineno) for n in t.body if getattr(n,'name','').startswith('_proxy')])"
> ```
>
> `ast` excludes decorators and ends at the last line of the body — the exact
> boundary that keeps being missed.

## Shape

FastAPI app, Jinja templates, Postgres for its own state, Redis for one cache.
Three Docker services: `app`, `db`, `redis`. User databases are reached through
7 driver modules exposing 12 connector types over 4 dialects (PostgreSQL,
MySQL, SQL Server, ClickHouse). The cloud connectors — Supabase, Neon, RDS,
Cloud SQL, PlanetScale, Azure SQL — are ~50-line subclasses that change only the
display name and default port.

## Non-obvious seams

### There is no shared query core
**What:** `_proxy_get_impl` is one async function of roughly 350 lines.
**Where:** starts at `app/routes/api_proxy.py:523` and runs to the comment
block introducing the write blocker.
**Why it bites:** it takes a FastAPI `Request` and returns `JSONResponse`.
Anything needing to run a query without HTTP — an MCP server, a CLI, a direct
test — cannot call it. A `Request`-free function has to be extracted first.
This is Sprint 0 and it has not been done.

### The query path is now gate-free
**What:** billing, plan and entitlement checks used to be interleaved in this
function, not wrapped around it. They are gone as of 2026-12-10, along with the
services behind them. `grep` for `entitlement_has_feature` or
`check_daily_request_limit` in `api_proxy.py` now returns nothing.
**Why it still matters:** the extraction in Sprint 0 was originally planned
around working past those gates. It no longer has to. The only remaining
non-query branch in the hot path is the Redis one below.

### The api row is flat; table identity is two fields
**What:** `_get_engine` (`:350`) reads `host`, `port`, `default_database`,
`username`, `password` and `db_type` directly off the row. Tables are
`schema_name` + `table_name` (`:642`). Aliases are under `column_aliases`
(`:644`, `:760`).
**Why it bites:** nesting these into a `connection` dict fails silently, because
`.get()` returns `None` rather than raising.

### Redis caches scheduled queries only, and has one writer
**What:** `set_snapshot` is called only from `scheduler_service.py`.
`get_snapshot` is read at `api_proxy.py:548`, `get_snapshot_meta` at `:596`, and
a second reader sits at `routes/scheduler.py:87` — also inside the scheduler.
The branch runs from `:542` until live SQL begins at `:637`.
**Why it bites:** it is not a general read cache. Delete the scheduler and that
whole branch becomes permanently cold.

### Two pagination implementations that disagree
**What:** the cache branch does its own pagination (`:556-572`), column
restriction (`:574-581`) and sort (`:583-588`). The live-SQL path does them
again from `:685` (`MAX_PAGE_SIZE`) and `:764` (`_build_where`).
**Why it bites:** on a bad value the cache path silently falls back to
`100,0,100,1` while the SQL path returns 400. Same input, different behaviour.
Deleting the cache branch resolves it; porting it would carry it forward.

### Writes are blocked at the transport layer
**What:** `proxy_write_blocked` at `api_proxy.py:885` returns 405 with
`Allow: GET` for every mutating verb.
**Why it bites:** this is a structural property, not a regex over SQL text. It
is the one security claim that survives scrutiny, and it must not be weakened
into a filter.

### `api_logs` partitions on `timestamp`
**What:** not `created_at`. A background loop maintains partitions
(migration 001).
**Why it bites:** every admin and analytics query must filter on `timestamp`.

## Generated, not written

| Artifact | Source of truth for |
|---|---|
| `schema.sql` | data shape (mirrors migrations 010–018) |
| OpenAPI, per endpoint via `openapi_service.py` | API contract |
| `requirements.lock` | dependency versions |
| `Dockerfile`, `Dockerfile.selfhost` | runtime environment |
| `tests/unit` — 250 cases | behaviour |

## Deliberate simplifications

| Simplification | Ceiling | Upgrade when |
|---|---|---|
| `_proxy_get_impl` is `async def` with zero `await` — all DB I/O blocks the event loop | a slow query queues unrelated requests behind it; bounded since 2026-12-18 by the statement timeout, not removed by it | Sprint 0 extracts the query core as a plain `def`, which lets FastAPI thread-pool it |
| `MAX_PAGE_SIZE = 1000` hardcoded at `:688` | no per-endpoint tuning; the whole page, CSV and Parquet included, is built in memory before anything is sent | an endpoint genuinely needs a different cap, or a response has to stream |
| One statement timeout for every endpoint (`QUERY_TIMEOUT_SECONDS`, 30s) | an expensive query is capped in time, never in cost | a single endpoint legitimately needs longer than the instance-wide cap |
| Cloud drivers subclass core drivers for name and port only | diverging cloud behaviour needs real overrides | a provider's wire behaviour actually differs |
