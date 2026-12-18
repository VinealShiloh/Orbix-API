# Decisions

> **APPEND-ONLY.** Never edit an entry. To change a decision, add a new one with
> a `Supersedes:` line. Both stay visible, in order, with dates.
>
> A lesson can be re-learned, painfully. A decision cannot be re-derived at all —
> once forgotten it is re-litigated, and you may land somewhere different without
> knowing you flip-flopped.
>
> Newest at the top. Entries before 2026-12-10 were backfilled from git history
> and the documents they came from; their dates are the dates of the commit or
> document that recorded them.

---

## 2026-12-11 — The app UI returns to the dark Console; the Reference Manual world is dropped
Supersedes: the visual world named inside "DESIGN.md is a ninth document, by
exception" (2026-12-10, below). That entry's rule — DESIGN.md exists as a ninth
document — still stands; only the world it described is replaced.
Why: the Reference Manual direction (paper ground, Source Serif 4 running text,
brick red reserved) was chosen from an Impeccable round, built across all eight
screens and run against real data. The owner rejected it on sight as worse than
the dark blue/violet console it had replaced, and as "not explanatory to
anyone." The replacement is that earlier console, restored and documented in
`DESIGN.md`: near-black ground, raised cards, `#256AF4` primary. It is a return
to a world that was live before 2026-12-10, not a new direction. Two things
from the Reference Manual are deliberately carried across rather than reverted
with it — the marginalia column and the one-line note under every figure, which
were the answer to "not explanatory" and did not exist in the original console.
A third decision is new: amber (`--amber`, class `.refused`) now means "refused,
and that is correct", and is never `.warn`. The previous world drew refused
writes in the same brick red as genuine failure, which is the misreading the
2026-12-11 truthfulness fixes existed to end.
Reverses if: the explanatory habit survives a second rejection — that is, if
the Console is itself rejected while the marginalia and figure notes are kept
again, which would mean the world was never the thing being judged.

## 2026-12-11 — Class names describe what a thing is, never how it looks
Why: swapping the entire visual world cost one stylesheet, the nav rail, and
three one-word template edits, because the vocabulary was `.figures`, `.panel`,
`.note`, `.state`, `.path`, `.ro` — what the thing is. Had a single class been
named `.paper-card` or `.brick-badge`, all eight screens would have had to be
edited twice, and a future reader would find a class named for a colour the app
no longer uses. The cheapness of this reversal is the evidence, not an opinion.
Reverses if: nothing foreseeable. A name that encodes an appearance is a name
that goes stale the first time the appearance changes.

## 2026-12-10 — `admin/index.html` is reopened; only `generator` stays excluded
Supersedes: "The app UI is redesigned; `generator` and `admin` are excluded"
(same day, below).
Why: that entry excluded `admin/index.html` because "Sprint 1 deletes it."
It does not. Checked on disk: the template is present at 362 lines,
`app/routes/admin.py` at 297, both edited rather than removed, `/monitoring`
still routing to the template, and only `admin/subscriptions.html` deleted.
The claim came from an unapproved draft design document, not from the repo.
Sprint 1 does still plan to delete `routes/admin.py`, which would orphan the
template — so the premise was wrong today and roughly right in intent, which is
the worst shape for a premise to be in. The exclusion of `generator` stands:
Sprint 4 genuinely replaces it. The owner's call, 2026-12-10: Monitoring is in
scope for the redesign, making it eight screens.
Reverses if: Sprint 1 deletes the monitoring route and template together, which
would settle the question by removing the screen.

## 2026-12-10 — DESIGN.md is a ninth document, by exception
Supersedes: the "Eight files, no others" rule in `CLAUDE.md` for this one file.
Why: the UI redesign commits to a specific visual world (the Reference Manual
direction — paper ground, Source Serif 4, Inter chrome, IBM Plex Mono data,
brick red reserved for warnings and the read-only guarantee). Those are durable
decisions a future session will otherwise re-derive, and re-derive differently.
The design skill also looks for `DESIGN.md` by name; a section buried in
`ARCHITECTURE.md` would not be found. The eight-file rule exists to stop doc
sprawl, not to force design decisions into code comments.
Reverses if: the UI is deleted or outsourced, or a second design document
appears — the rule was about sprawl, and two is sprawl.

## 2026-12-10 — The app UI is redesigned; `generator` and `admin` are excluded
Why: `generator/index.html` is Sprint 4's replacement target and
`admin/index.html` is a Sprint 1 deletion. Restyling either would be thrown
away. Out-of-scope pages keep the existing `_sidebar.html` untouched so no page
renders half-migrated.
Reverses if: Sprint 4 is abandoned, which would make `generator/index.html`
permanent and worth redesigning on its own.

---

## 2026-12-10 — API-key rate limiting survives the billing removal
Why: `check_api_key_rate_limit` moved from `plan_service` to
`app/core/rate_limiter.py` rather than being deleted with the rest. It reads
the key's own `rate_limit_per_minute` column — abuse protection, not a plan
entitlement. It is the only thing that survived `plan_service`.
Reverses if: nothing foreseeable. Deleting it would leave the read API with no
per-key ceiling at all.

## 2026-12-10 — Documentation restructured to eight files
Supersedes: 23 scattered documents totalling 7,529 lines
Why: duplicates that contradicted each other (two ROADMAPs, two ARCHITECTUREs,
two handoffs), and `Roadmap.md` asserted things that were simply false. Docs
were 57% the size of the codebase. The two append-only files are the part that
never existed.
Reverses if: eight files turns out to be the wrong number — add a ninth rather
than going back to sprawl.

## 2026-12-10 — RETRACTED: "governed endpoints" is not the differentiator
Supersedes: the positioning proposed earlier the same day
Why: the claim was that every database MCP server hands the LLM an arbitrary
`query(sql)` tool. False. Google's MCP Toolbox `tools.yaml` pre-declares named
parameterised tools with positional `$1` binding, shipped 1.0 April 2026.
Microsoft's Data API Builder does per-entity declarative permissions plus
`mcp.custom-tool`. PostgREST has done declarative-surface-from-schema for a
decade, enforced by the database via RLS — a stronger boundary than ours.
What survives: the write block is at the transport layer, not a regex over SQL;
and partitioned `api_logs` gives a per-call audit trail of what an agent read.
Reverses if: neither Toolbox nor DAB can declare a tool spanning a join across
tables. Then "declared endpoints over arbitrary SELECT, with no SQL surface
exposed to the agent" is a real, narrow pitch. **Untested — see ROADMAP.md.**

## 2026-12-10 — Endpoints move to `orbix.yaml`; the app database is deleted
Why: removes the users table, auth and migrations, so the quickstart becomes one
`docker run` with a mounted file. Makes the agent's data-access surface a
reviewable diff in a PR rather than a row in Postgres. Converges on the shape
Google independently reached with `tools.yaml`.
Reverses if: the retraction above is not rescued by its test. Fallback is
Sprint 0 → 1 → 3, skipping 2, which lands on the existing Postgres persistence.

## 2026-12-10 — Strip and layer; do not rewrite
Why: the code that would be thrown away is the code that already survived
contact with reality — the SSRF guard, the transport write block, the Railway
proxy-IP fix, every entry in LESSONS.md. A rewrite re-earns all of them at full
price. Deleted code cannot regress.
Reverses if: nothing foreseeable. The query path and drivers stay. Persistence,
auth and the generator screen *are* being rewritten — "no rewrite" applies to
the query path only.

## 2026-12-10 — Agent surface is HTTP + OpenAPI, `/llms.txt`, and MCP
Why: one query core, three thin skins. No duplicated filtering, pagination or
auth logic. `/llms.txt` is hand-written, not generated.
Reverses if: MCP stops being worth supporting.

## 2026-12-10 — Orbix is "SQL-to-API, period"
Why: a generic "read endpoint over any source" interface would have exactly one
implementation. Vector databases are out of scope (the no-NoSQL rule stands).
Media/video/image rendering APIs are a later, separate feature, possibly a
separate repo — they share maybe 300 lines with this.
Reverses if: a second source type arrives that genuinely shares the query path.

## 2026-12-10 — Open source. No sale, no pricing, no Acquire.com listing
Supersedes: `tasks/STRATEGY.md` 2026-05-07 (cloud SaaS, Acquire.com exit at
$3k+ MRR), `tasks/SELF_HOSTED_PLAN.md` ("Strategic decisions (locked) — Why BSL")
Why: personal project. No customer, no revenue, no buyer. The licence server,
ed25519 signed keys and four-year BSL Change Date were all built to protect
revenue that no longer exists.
Note: the repo has **no LICENSE file at all**, so today it is all-rights-reserved
— less open than BSL would have made it. **The actual licence is still unchosen
— see ROADMAP.md.** MIT or Apache 2.0; Apache 2.0 if the patent grant matters.
Reverses if: someone offers to buy it.

---

## 2026-07-03 — Migrations auto-apply at boot
Why: manual migration application was the root cause of the `is_demo` incident.
Prod was missing migration 016 for weeks while a handoff document claimed
otherwise.
Reverses if: boot-time migration causes a worse failure than the drift it fixes.
Note: Sprint 2 deletes `scripts/apply_migrations.py` along with the app
database, which reverts this. Intended, but it is a reversal, not subtraction.

## 2026-06-07 — Redis bundled into the all-in-one self-host image
Why: the Team-tier `scheduled_jobs` feature needs the snapshot cache.
Reverses if: scheduled jobs go away. **They have** — see 2026-12-10. The cache
has exactly one writer, `set_snapshot`, called only from `scheduler_service`,
so Redis is deleted in Sprint 1.

## 2026-06-06 — Ed25519-signed licence keys with a licence server
Why: gate Pro features in the self-hosted build.
Reverses if: there is nothing to gate. Superseded 2026-12-10.

## 2026-06-03 — No NoSQL support, ever
Why: dilutes the SQL/analytics positioning. Support was removed from code, UI
and docs in `5f624e2`.
Reverses if: nothing foreseeable. This survived the 2026-12-10 pivot intact and
is why vector databases are out of scope.
Note: `Roadmap.md` still claimed MongoDB, Neo4j, Redis, Elasticsearch and
CouchDB browsing seven months after this. That file is deleted.

## 2026-06-02 — Row-level security with a dedicated `orbix_app` role
Why: defence in depth on multi-tenant data (migration 015).
Reverses if: the app database is deleted in Sprint 2, which removes the tenancy
this protects.

## 2026-05-26 — Dodo Payments replaces LemonSqueezy and Stripe as sole gateway
Why: single gateway behind a `PaymentGateway` ABC.
Reverses if: superseded 2026-12-10 — all billing is deleted.
Note: stale documents claimed LemonSqueezy for six months after this commit.
The code had already moved.

## 2026-05-20 — Redis snapshot cache
Why: serve scheduled-query results without re-running the query.
Reverses if: see 2026-06-07 and 2026-12-10.

---

## Standing rules (origin predates this log)

These were recorded in `CLAUDE.md` and `tasks/lessons.md` without dates. Carried
forward as still-binding; the 2026-12-10 entries above say which were changed.

- **Never add write APIs** (POST/PUT/DELETE to the user's database). Enforced at
  the transport layer: `proxy_write_blocked` returns 405 with `Allow: GET`.
  *Unchanged by the pivot.*
- **Never add NoSQL support.** *Unchanged. See 2026-06-03.*
- **Always keep the Docker deploy working.** *Unchanged.*
- **Never weaken a test to make it pass** — no skipping, deleting, loosening
  assertions or widening timeouts. *Unchanged.*
- **Parquet export is the #1 differentiator.** *Changed 2026-12-10: Parquet is
  kept, but demoted to a feature. It was the differentiator when selling to BI
  teams. There are no BI teams now.*

## 2026-12-11 — The chrome face is IBM Plex Sans, not Inter
Supersedes: the type table in `DESIGN.md`, 2026-12-10
Why: Inter is the face every AI-generated UI converges on, and the mechanical
detector flags it as such. Plex Sans was drawn as the companion to IBM Plex
Mono, which already carries every path and figure in this world, so the pairing
is the designed one rather than an assembled one. Self-hosted, same two subsets,
no egress.
Reverses if: the serif/mono pair changes, or Plex Sans is measured as slower to
read at label sizes than the face it replaced.

## 2026-12-11 — A refused write is not an error
Supersedes: the error definition in `app/routes/analytics.py`, unchanged since
the logging went in
Why: counting the transport layer's 405 as a fault made the product's one
guarantee look like a failure — an agent hammering POST drove the error rate up
by being correctly refused. Refused writes now have their own figure on both
Analytics and Dashboard. A 405 on GET stays an error: that one is a disabled
endpoint, a real misconfiguration. The two predicates live in
`app/core/log_filters.py` because two copies would eventually report two
different error rates for the same traffic.
Reverses if: a 405 ever becomes reachable for a reason other than the write
blocker or a disabled endpoint.

## 2026-12-11 — Setting a password expires every session and key
Supersedes: `AuthService.update_password`, which changed only `password_hash`
Why: the reset path already deleted every session; the change path deleted
none, so the same act had two outcomes depending on which door the user came
in. Neither touched API keys, so a key issued before a suspected compromise
survived the response to it. Both paths now route through
`_invalidate_credentials`. The cost is real and accepted: a revoked key cannot
be restored, so every integration needs a newly issued key after a password
change. Both the Settings marginalia and the form itself say so before submit.
Reverses if: key revocation proves too blunt in practice — the split would be
sessions always, keys on an explicit "revoke everything" action.

## 2026-12-11 — The role checker reports; it never refuses
Supersedes: the claim, in the UI only, that a write-capable role was refused
Why: `create_connection` opened and closed a socket and inspected nothing, so
the promise was never kept. `get_role_privileges()` now reads the role's real
privileges at test time on all four base drivers and stores them (migration
018), shown to administrators only. It does not block a write-capable role:
refusing one would break every deployment whose role holds INSERT today, and
writes are already impossible at the transport layer, so the grant is wasted
rather than dangerous. An unrecognised privilege counts as a write, so an
unfamiliar grant errs toward warning rather than toward reassurance.
Reverses if: a deployment needs Orbix to refuse write-capable roles outright,
which would be a new opt-in setting and not a change to this default.

## 2026-12-11 — A password change ends sessions only; API keys survive
Supersedes: "Setting a password expires every session and key", same day
Why: that entry's own `Reverses if:` line named this outcome — key revocation
proving too blunt — and the owner called it within the hour. A key is a machine
credential nobody types, so a password change carries no evidence that a key
leaked; revoking one is irreversible, since the raw value is shown once at
creation, and it would break every running integration to serve a routine
rotation. Sessions are the opposite: they are exactly what a stolen password
grants, so both password paths still end all of them.
Reverses if: Orbix gains a way to reissue a key in place, or a breach-response
flow is added where revoking everything at once is the point — which would be
its own explicit action, not a side effect of changing a password.

## 2026-12-14 — No explanatory prose in the Operate screens; both themes everywhere
Supersedes: 2026-12-11 (the Console reversal, which kept the marginalia)
Why: The marginalia column, the per-figure captions and the standing prose
panels are gone at the owner's instruction — the screens carry data and
controls, nothing teaching. What stays is the app reporting an outcome
(flash messages) or warning before an irreversible act (key shown once,
revoke has no undo); those are function, not explanation. Light and dark now
both work on the Operate screens, sharing `localStorage["orbix-theme"]` and
the `<html class="dark">` convention with the older chrome, so the choice
carries across both worlds.
Reverses if: new users cannot work out what a screen does without being told,
and support traffic says so.

## 2026-12-14 — One chrome, one typeface, one tab control; APIs page staged
Supersedes: 2026-12-14 (both themes everywhere), which left Docs and APIs out
Why: Docs and the APIs success page are now on `_base.html` and the shared
stylesheet. The APIs screen keeps its Tailwind body for now but takes the
shared rail, page head, tab control and self-hosted typeface — orbix.css
carries only bare-element selectors, which lose to Tailwind utilities, so the
two coexist safely. Functional text below 11px was raised across the
stylesheet, and `.note` lost its one-sided accent bar for a full tinted
border. Space Grotesk is gone from the app; only Material Symbols still comes
from a CDN, on the APIs screen alone.
Reverses if: the APIs body conversion lands and Tailwind can be dropped
there, at which point the staged arrangement is dead weight.

## 2026-12-14 — A declaration is GET; write verbs are gone from the whole path
Supersedes: nothing; closes the defect recorded in LESSONS.md the same day
Why: `enabled_methods` could hold POST, PUT or DELETE. The transport layer
refused them on every call, so the value could only ever be a false claim —
and it was published three ways: the success screen badged it, the API list
badged it, and `openapi_service` emitted real `post`/`put`/`delete`
operations into the generated spec, which agents and codegen tools consume.
The create route now stores `["GET"]` and no longer accepts the three form
fields; the spec builder ignores whatever a row stores and the three write
blocks are deleted; both list screens render GET only. The column keeps its
`ARRAY(Text)` type and its `['GET']` default, so rows declared earlier still
load — their stored verb is simply never served, published or shown.
Verified: a request smuggling all three verbs stored `{GET}`; a row forced to
`{GET,POST,PUT,DELETE}` produced a GET-only spec.
Reverses if: Orbix ever serves a mutating verb, which the hard rules forbid.

## 2026-12-14 — Charts are hand-authored inline SVG, never a chart library
Why: The analytics trend was rendered as thirty rows of dates, which hides the
one thing a trend is for. It is now a column chart drawn as inline SVG from
the same `/analytics/chart-data` the table read, so no API changed. A library
was rejected twice over: adding a dependency is approval-gated, and the CDN
builds everyone reaches for are exactly the fetch that fails in a container
with no egress — the failure mode just removed from Docs and the APIs screen.
The renderer sizes itself from the host's real pixel width and redraws on
resize, so axis labels keep their 11px rather than scaling below the floor.
Reverses if: a chart needs interaction beyond hover readout — brushing,
zooming, live streaming — at which point hand-rolling costs more than it saves.

## 2026-12-14 — Analytics counts reads served, not requests, and rates exclude refusals
Why: "Total requests" counted refused writes as traffic Orbix served, which is
the opposite of what a refusal is. The headline is now reads served, and both
the success and error rates divide by real traffic with refusals removed from
the denominator as well as the numerator. On the dev data that is 99.2% rather
than 99.3% — small, but it is the same traffic described two ways, and the
page should not pick the flattering one. `_rates()` is a pure function with
tests, including the all-refused case that divides by zero.
Reverses if: a counted-everything figure is needed for billing or quota, which
would be a different metric beside this one, not a redefinition of it.

## 2026-12-14 — p95 replaces average response time on Analytics
Why: The average was 76 ms while p95 was 114 ms. The average is the number
that flatters; p95 is the one a client actually feels on a bad call. Both are
computed; the page leads with p95 and the endpoint table reports p95 per path.
Reverses if: nothing. Keep the average only where a single cheap number is
needed for a sparkline or a trend arrow.

## 2026-12-14 — The Analytics "Databases" panel became "API keys"
Why: The database panel was configuration wearing an analytics costume. It
restated the Databases page, and its one analytic fact — reads per database —
was already derivable from the endpoints table directly above it, which now
carries a Database column. Key usage is not answerable anywhere else in the
app, and "this key has not been used in 30 days" is the line that makes
someone act (revoke it).
Reverses if: a deployment has enough connections that which database carries
the load stops being obvious from the endpoint table.

## 2026-12-14 — The pre-login screens use the app's chrome, not their own
Supersedes: the per-page <head> on the nine `app/templates/auth/*.html`
Why: each auth page carried its own Tailwind CDN tag, Google-hosted Space
Grotesk and Material Symbols, and a hand-rolled layout — a second design
system that a signed-out visitor loaded, and that drifted from the app it led
into. They now extend `_auth_base.html`: same `orbix.css`, same self-hosted
IBM Plex, same theme key, same mark. 1498 lines of template became 454, and
the pages make zero external requests.
Reverses if: the auth screens need a visual identity deliberately distinct
from the app's — a white-label sign-in, say — at which point the shared base
becomes the wrong home for them.

## 2026-12-14 — Icons are inline SVG from one macro, never an icon font
Supersedes: Material Symbols Outlined on the pre-login screens
Why: an icon font is a network dependency, a flash of invisible glyph, and a
second drawing style at a second stroke weight. `_icons.html` draws the
twenty icons these screens actually use on the same 24-unit grid and 1.7
stroke as the rail, so an icon weighs the same on both sides of the sign-in.
Rendering `{{ i.icon('lock') }}` costs nothing at runtime and the set stays
small because it is hand-maintained.
Reverses if: a surface needs hundreds of distinct icons, where hand-drawing
stops being tractable and a licensed set pays for itself.

## 2026-12-14 — No public landing page; / is a redirect
Supersedes: `website.html` and the root route's landing-page branch
Why: Orbix is self-hosted and open source. Whoever reaches a running
container already cloned the repo and started it — there is nobody to sell to
at that URL, and the page was selling a hosted product it is not ("Full
auth", "Instant REST APIs from Any Database"). The README is the landing
page. `/` now 303s to `/auth/login`, or `/dashboard` when signed in. This
also removed the last Tailwind CDN page outside the generator, and the dead
`_sidebar.html` nothing had included since the redesign.
Reverses if: Orbix gains a hosted offering or a pricing page, at which point
a marketing surface belongs at a domain, not inside the container.

## 2026-12-14 — One Jinja environment, and stamped stylesheet URLs
Supersedes: ten `Jinja2Templates(directory="app/templates")` instances
Why: every route module built its own environment — ten Environments, ten
template caches, and ten places a global would have to be registered. The
cache-busting stamp was registered on one of them, so nine modules rendered
it empty. `app/core/templates.py` now owns the single environment and the
`asset_v` global; the stylesheet is linked as `orbix.css?v=<mtime>`, because
static files are served with an ETag but no max-age, so an upgraded install
kept showing the old CSS until someone hard-reloaded.
Reverses if: a surface needs a genuinely different environment — different
autoescape, different filters — which a shared module would have to fight.

## 2026-12-18 — Open core: AGPL-3.0 here, commercial build stays private
Supersedes: the 2026-12-10 entry "Open source. No sale, no pricing, no
Acquire.com listing", and PRODUCT.md's "Will NOT be a hosted SaaS"
Why: the product is now two things. This repository is the free, self-hosted
edition under AGPL-3.0; the commercial build — billing, plan tiers, licence
keys — stays private in VinealShiloh/Orbix and will be hosted on Railway with
pricing. AGPL rather than Apache because the paid offering is hosting: a
permissive licence would let anyone resell it with private modifications,
while AGPL leaves self-hosters completely free and only binds someone running
a *modified* Orbix as a service. BSL was rejected because it is not open
source, and the point of this repository is adoption.
Reverses if: adoption stalls specifically because companies refuse AGPL — the
usual reason — in which case Apache-2.0 with a trademark policy is the
fallback. Changing it needs every contributor's agreement, so it gets harder
with each merged pull request.
