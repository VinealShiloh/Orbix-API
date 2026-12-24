# Security

Orbix sits between the public internet and your database. That is a position
worth being honest about, so this document says what it defends, what it does
not, and how to tell me about a hole.

## Reporting a vulnerability

**Use GitHub's private vulnerability reporting:**
[Report a vulnerability](https://github.com/VinealShiloh/Orbix-API/security/advisories/new).

That opens a thread only you and I can read. Please do not open a public issue
for a security bug — an issue is visible to everyone the moment you file it,
including to anyone running an unpatched instance.

What helps: the version or commit, what you did, what happened, and what you
expected. A proof of concept is welcome but not required.

What to expect: a reply within a week. Orbix is one person's project with no
on-call rotation and no bounty programme. I will tell you plainly if something
will take a while or if I decide not to fix it.

Please do not test against anyone else's Orbix instance. Run your own — the
quickstart in the README takes one command.

### Supported versions

`main` only. There are no release branches and no backports. If you are running
Orbix, run a recent `main`.

## What Orbix protects against

Each of these is a real control in the code, not an intention.

**Your database cannot be written to.** Every mutating HTTP verb — POST, PUT,
PATCH, DELETE — is refused with `405` and `Allow: GET` by a single handler in
`app/routes/api_proxy.py`, before any routing, configuration or permission
check runs. It is not a filter over SQL text and it has no exception path: a
database row that somehow said `POST` was allowed still could not produce a
write. The read-only guarantee is structural, which is why the project rule is
that it never becomes a filter.

**SQL identifiers are allowlisted, values are bound.** Filter and sort values
reach the database as bound parameters. Anything that becomes part of the SQL
text — a column to sort by, a column to select, a filter column — must match a
strict identifier pattern *and* appear in the endpoint's configured
`allowed_columns` when one is set. A request for `?order_by=password_hash`
against an endpoint that does not expose that column is refused, which closes
the blind-enumeration trick of ordering by a hidden column to infer its values.

**Connection targets are checked against an SSRF guard.** When you add a
database connection, the host is resolved and rejected if it lands on a
loopback, private, link-local, multicast or reserved address — 169.254.169.254
and every other cloud metadata endpoint included. Self-hosters whose database
genuinely is on a private network opt out with
`ORBIX_ALLOW_PRIVATE_DB_HOSTS=true`.

**Database credentials are encrypted at rest.** Connection passwords are
Fernet-encrypted with a key derived via PBKDF2 from `DB_ENCRYPTION_KEY` and a
per-deployment `DB_ENCRYPTION_SALT`. The application refuses to boot in
production with a placeholder or missing value for either, or for
`SESSION_SECRET_KEY`.

**Tenants are separated in the database, not just in the queries.** Every
multi-tenant table carries a PostgreSQL row-level security policy. Per-user
requests run through `user_scoped_transaction`, which sets `app.user_id` with
`SET LOCAL` inside the transaction, so the policy is enforced by Postgres and
the setting cannot leak across pooled connections. A route that forgets its
`WHERE user_id = ...` returns nothing rather than returning someone else's
rows.

**Authentication is rate limited and accounts lock out.** Login and signup are
throttled per IP by a Postgres-backed limiter that is accurate across workers,
and repeated failures lock the individual account rather than only the address.
API keys are stored hashed, carry their own per-minute limit, and a key is
rejected outright for an endpoint belonging to a different user.

**SQL is never logged.** The engines are created with `echo=False` precisely
because bound parameters contain your data and your credentials.

## What Orbix does not protect against

**Endpoints can be public, and nothing warns you loudly.** An endpoint with
`auth_type: none` serves its rows to anyone who knows the URL. This is a
deliberate feature — a public dataset is a real use case — but it is also the
easiest way to expose data by accident. Check the auth type on every endpoint
you create.

**A query is capped in time, not in cost.** As of 2026-12-18 Orbix applies a
server-side statement timeout to every query against your database, 30 seconds
by default (`QUERY_TIMEOUT_SECONDS`). That stops a single query running
forever. It does not stop a query that is expensive but fast, and it does not
stop many of them at once.

**A slow query still blocks other requests.** The query path is declared
`async` but performs blocking database I/O, so a request that waits on your
database occupies the worker's event loop rather than yielding it. Under a slow
database, unrelated requests queue behind it. The statement timeout bounds how
long that lasts; it does not eliminate it. This is a known defect, not a design
choice.

**Response size is bounded only by row count.** A page is capped at 1000 rows,
including CSV and Parquet exports, and the whole page is built in memory before
anything is sent. A thousand rows of wide text columns is a large response. If
you expose an endpoint publicly, put it behind something that limits request
rate and body size.

**The rate limiter fails open.** If the platform database is unreachable, the
limiter logs a warning and allows the request rather than refusing it. That
keeps an instance serving during a partial outage at the cost of being
unthrottled during one.

**The SSRF guard is checked once, not per connection.** The host is resolved
and validated when the connection is created. An attacker who controls DNS
could answer with a public address then and a private one later. Re-resolving
immediately before each socket open would close this; it has not been done.

**Orbix trusts whoever has an account.** Any signed-in user can connect any
database they have credentials for and publish endpoints over it. There is no
approval step and no per-endpoint review. On a shared instance, the people with
accounts are the trust boundary.

**Transport security is yours to provide.** Orbix serves plain HTTP. Put it
behind a reverse proxy that terminates TLS. Connections *to* your database do
enforce SSL on every cloud connector.

**No audit log of administrative actions.** Request traffic is logged to
`api_logs`. Who changed an endpoint, who added a connection, and who promoted
whom are not recorded.

**Nothing here has been audited by anyone else.** No third-party penetration
test, no external review. The controls above are described accurately; that is
a different claim from being sure they are sufficient.

## Running Orbix safely

- Generate `SESSION_SECRET_KEY`, `DB_ENCRYPTION_KEY` and `DB_ENCRYPTION_SALT`
  yourself, per deployment. Production boot fails if you do not.
- Connect with a database user that has `SELECT` and nothing else. Orbix will
  not write to your database, but a least-privileged account means it could not
  even if it were compromised.
- The first account created on a new instance becomes the admin. Create it
  immediately after you start the instance, before anyone else can reach it.
  Orbix ships no default account and no default password.
- Set `auth_type` on every endpoint unless you intend it to be public.
- Terminate TLS in front of it.
- Do not expose the admin UI to the internet if you can avoid it.

## Contributing a fix

Orbix is AGPL-3.0 and I am currently its sole copyright holder. A patch I merge
has to keep that true, so a contributor licence agreement will be required
before any pull request is merged. The mechanism is not set up yet — if you
want to contribute a security fix today, report it privately first and we will
sort the paperwork out around it.
