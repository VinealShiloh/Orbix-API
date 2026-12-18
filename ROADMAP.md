# Roadmap

> **UNSHIPPED WORK ONLY.** Delete items when they ship — do not archive. Git log
> is the record of what was done. Priority is the owner's, so changes here need
> approval.
>
> Supersedes `Roadmap.md` (pre-v1, actively false), `tasks/ROADMAP.md`
> (cancelled SaaS sprints) and `tasks/todo.md` (stale; its real defects are
> carried into "Known defects" below).
>
> Reflects the repo as of 2026-12-11, after the first pass of Sprint 1 and
> the UI redesign.

## Blocked on you

### Choose a licence
There is **no LICENSE file.** By default that means all rights reserved — Orbix
is currently *less* open than the BSL plan it replaced. No existing licence
means this is a clean choice, not a reversal.
- **Done when:** a LICENSE file exists. MIT for the shortest file nobody has to
  read; Apache 2.0 if the patent grant matters.
- **Estimate:** 5 minutes.

### Test premise 1 — the assignment
Nobody has named the user who explicitly does not want their agent doing
open-ended SQL. This gates Sprints 2, 4 and 5. It does not gate 0, 1 or 3.
- [ ] Count open issues on Google's MCP Toolbox asking for a UI. Near zero means
      the UI-over-YAML difference is one nobody wants.
- [ ] Find one post where somebody disabled `execute_sql` and hand-wrote their
      agent's tools. If common, Orbix is a worse-resourced Toolbox. If nobody
      does it, the use case may not exist — the more dangerous finding.
- [ ] Check whether Toolbox or DAB can declare one tool spanning a join across
      tables. A "no" is Orbix's honest, narrow pitch.
- **Done when:** the gap section of `PRODUCT.md` is rewritten with a real
  answer, or the rollback below is invoked.
- **Estimate:** one afternoon.

## Now

### Three truthfulness fixes
Approved 2026-12-11. All three come from the redesign: writing honest marginalia
meant checking what the code does, and three claims turned out to be false. Each
fix makes the product match the sentence rather than softening the sentence.

**1. A refused write is not an error.** `analytics.py` counts
`status_code >= 400` at three sites (`:26`, `:68`, `:142`), so every write the
transport layer refuses scores against the error rate — the one guarantee the
product is built on makes its own dashboard look broken. The two kinds of 405
are already distinguishable without a schema change: `proxy_write_blocked` only
fires on POST/PUT/PATCH/DELETE, while a disabled **GET** also returns 405 and
stays an error, because that one is a real misconfiguration. Refused writes get
their own figure rather than vanishing.

**2. A password change expires sessions.** Not a missing feature —
an inconsistency. `reset_password` already deletes every session
(`auth_service.py:514`); `update_password` does not. Same act, two outcomes by
which door you came in. Both paths now end every session. API keys are
deliberately left alone: a key is a machine credential nobody types, so a
password change is no evidence one leaked, and revoking it is irreversible
(owner's call, 2026-12-11). The user's own session dies with the rest, so the
route redirects to login and clears the cookie the way logout does.

**3. The role checker reports; it never refuses.** `create_connection` only
opens and closes a socket, so "a write-capable role is refused" was a promise
the product does not keep. `get_role_privileges()` lands on `BaseDriver` with a
default that reports "not supported" — the pattern `get_columns` already uses —
and is implemented on all four base drivers; cloud variants inherit. Results are
stored at test time, following the existing `last_connection_status` pattern,
and shown to admins only. **It does not block a write-capable role:** refusing
would break every deployment whose role holds INSERT today.

- **In scope:** `app/routes/analytics.py`, `app/routes/settings.py`,
  `app/services/auth_service.py`, `app/services/connection_service.py`,
  `app/drivers/{base,postgresql,mysql,sqlserver,clickhouse}.py`,
  `migrations/018_add_connection_privileges.sql`, `schema.sql`,
  `app/templates/connections/{list,edit}.html`,
  `app/templates/{analytics,dashboard,settings}/index.html`, and tests for each.
- **Done when:** a refused write does not move the error rate and appears as its
  own figure; a password change deletes every session for that
  account, leaves its API keys working, and lands the user on login; a connection test records the
  role's privileges and admins see them on the database screens;
  `pytest tests/unit` passes with new cases for all three; the Docker deploy
  boots with 018 applied.
- **Estimate:** about a day, the role checker most of it.

### Sprint 1 (continued) — finish the deletion
First pass removed billing, plan, entitlement and licence services, the
untracked `keys/` directory, the `dodopayments` dependency from `requirements.txt`
and the lock,
`routes/billing`, the billing and admin-subscription templates, three licence
scripts, three test files, and the six pricing columns from `users`
(migration 017, verified against a real Postgres: fresh schema plus all 17
migrations applies clean, an old DB loses all six columns, a re-run is a no-op).
118 tests pass. `app.main` imports cleanly with no dangling references.

Still present and still going:

| | Lines |
|---|---|
| `email_service.py` | 498 |
| `graphql_service.py` (349) + `routes/graphql_proxy.py` (188) | 537 |
| `scheduler_service.py` (354) + `etl_service.py` (203) + `routes/scheduler.py` (141) | 698 |
| `core/redis_client.py` (229) + the `get_snapshot` branch at `api_proxy.py:542-637` + the compose service | ~325 |
| `templates/website.html` | 502 |
| Email-verification and password-reset templates | ~1,036 |
| `app/billing/` — now holds only a stale `__pycache__` | — |

Two counts are lower than the design doc's, because the billing pass already
cut into those files: `routes/scheduler.py` 167→141 (feature gate),
`website.html` 583→502 (pricing section).

`app/routes/admin.py` is **not** deletion work and was removed from the table
above (owner's call, 2026-12-10). The billing pass already took it 380→297 by
dropping the subscriptions view and the plan breakdown; that was pricing
removal, finished, not a step toward deleting the file. The Monitoring screen it
renders is being redesigned, so the route survives. One of its four routes does
go with Redis: `redis_status:292`. `rls_status:221` is the surviving diagnostic.

Delete the scheduler and Redis together: `set_snapshot` has one writer
(`scheduler_service.py`), and `get_snapshot_meta` has a second reader at
`routes/scheduler.py:87`, also inside the scheduler.

- **Done when:** every file in the table above is gone, `docker-compose.yml`
  has two services (`db`, `app`), `app.main` imports, and the tests pass.
  The billing-string grep already returns nothing, so it is not the gate here.
- **Estimate:** half a day.

### Sprint 0 — Extract the query core
Still not started; `api_proxy.py` is 899 lines. Prerequisite to Sprint 3.

Create `app/core/query.py` with one **synchronous** function — `_proxy_get_impl`
is `async` but has zero `await`, so sync is correct and MCP can thread-pool it:

```python
def run_query(spec: EndpointSpec, params: dict, record_id=None
              ) -> tuple[list[dict], list[str], dict]
```

`EndpointSpec` is a `TypedDict` carrying `schema_name`, `table_name`,
`allowed_columns`, `column_aliases`, `db_type` and the five flat connection keys
`_get_engine` reads. Not `table`, not `aliases`, not a nested `connection` —
see `LESSONS.md`. Raises `QueryError(code, message)` with `code` an internal
`StrEnum`, so REST and MCP can map it to different statuses.

- **Move:** `_build_select_with_aliases`, `_build_where`,
  `_build_filter_fragment`, `_parse_filter_param`, `_row_to_dict`,
  `_is_safe_identifier`, `_get_engine`, and the live-SQL pagination and column
  validation. *Line numbers shifted in the Sprint 1 pass — re-locate before
  moving rather than trusting the old ones.*
- **Leave:** auth (`_check_auth`), logging (`_log_request`), deprecation
  headers, `_rows_to_parquet`, `_rows_to_csv`.
- **Done when:** tests pass unchanged, and `run_query` runs in a subprocess with
  `"fastapi" not in sys.modules`.
- **Estimate:** 1 day.

## Next

### Sprint 3 — MCP + REST from one declaration
Reachable without Sprint 2. `openapi_service.py` (430 lines) is *claimed* to be
most of the MCP tool-schema generator — read it before planning on that.
`/llms.txt` is hand-written, not generated.
- **Done when:** one golden test asserts the REST OpenAPI path set and the MCP
  tool-name set derive from the same list.
- **Estimate:** 1 day.

## Someday — gated on premise 1

- **Sprint 2 — `orbix.yaml` as source of truth.** Not "schema, loader,
  validation": deleting the users table means rewriting `_check_auth` (~97
  lines, called on every branch including 404/405) and `_log_request`. Also
  reverts the boot-time auto-migrate from `17602ad`.
- **Sprint 4 — UI, four screens.** The declaration screen replaces
  `generator/index.html` (2,269 lines, 26.7% of all template code). Largest
  single unestimated item.
- **Sprint 5 — Cold-start quickstart**, proven by a scripted clean-machine
  check in CI.

**Rollback:** if the assignment returns "nobody wants this," or Sprint 2 stalls
past three weekends, run **0 → 1 → 3, skipping 2.** Sprint 3 depends only on
Sprint 0, so the skip is executable. That lands a stripped open-source app with
an MCP server on the existing Postgres persistence.

## Known defects

- **`requirements.txt` installs three NoSQL clients that nothing imports.**
  `neo4j>=5.0,<7` (:17), `pymongo>=4.6` (:24), `elasticsearch>=8.10,<9` (:34).
  Zero imports anywhere in `app/`. These are v1 leftovers — the same ones
  `Roadmap.md` used to cite as evidence of drivers that never existed. They
  contradict the no-NoSQL hard rule on sight and enlarge the image for nothing.
  Removing a dependency is approval-gated, so this needs a yes before it moves.

- **API key `scopes` is dead.** Column exists at `app/models/users.py:189`,
  nothing reads it. **Survives Sprint 1** — wire it or drop the column.
- **Two pagination implementations that disagree.** The Redis cache path
  silently falls back to `100,0,100,1` on a bad value; the SQL path returns 400.
  Resolved by deleting the cache branch in Sprint 1.
- Generator "Increment C" code-snippet panel: designed, never shipped.
  Superseded by Sprint 4.

## Explicitly not doing

Mirrors `PRODUCT.md`. Repeated here because this is the file open during
planning.

- Write APIs · NoSQL and vector databases · hosted SaaS or billing · media
  rendering · BigQuery, Snowflake and Redshift drivers
