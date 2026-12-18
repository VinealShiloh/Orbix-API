# Lessons

> **APPEND-ONLY.** Bugs already paid for. The point is that nobody re-earns them.
> Newest at the top.
>
> A lesson is re-learnable, painfully. That is what separates this file from
> `DECISIONS.md`, whose contents cannot be re-derived at all.
>
> Read back automatically by `.claude/hooks/session-start.sh`.

---

## 2026-12-11 — A design round that nobody can read is a round you pay for twice

The Reference Manual world was chosen from a direction round, built across
eight screens, run against real data, and rejected on sight: "I don't like the
design, and it's not explanatory to anyone." The replacement is the dark
console it had replaced, which had been live before 2026-12-10.

Two things cost a day here, and only one of them was taste.

The direction was picked from seeds and mood, then built in full. Nothing was
put in front of the owner between "chosen" and "eight screens done" — so the
first look at the world was also the first chance to reject it, and by then
the whole surface was in it. A single screen, shown early, would have settled
the direction for the price of one template.

The second is the part worth keeping. When the old world came back, the piece
that survived was not a colour or a typeface: it was the **marginalia column**,
and the one-line note under every figure. The complaint was "not explanatory",
not "not pretty" — and the Reference Manual had actually been the more
explanatory of the two. The right move was to carry its explanatory habit into
the returning world rather than to revert wholesale.

**Rule:** show one screen before building eight. And when a design is
rejected, separate what it *looked* like from what it *said* — the second is
usually worth keeping, and reverting throws both away.

**What made the swap cheap anyway:** the class vocabulary was named for what
things are (`.figures`, `.panel`, `.note`, `.state`) rather than how they look.
Swapping worlds was one stylesheet, the nav rail, and four words of markup; the
eight screen templates never moved. Had a single class been named `.paper-card`
or `.brick-badge`, every screen would have had to be edited twice.

---

## 2026-12-10 — A planning document is not the repo

A redesign entry excluded `admin/index.html` from scope on the grounds that
"Sprint 1 deletes it." Sprint 1 does not delete it. The claim was lifted from an
unapproved draft design document that bundled an "admin 614" line into a large
template deletion; what was actually asked for was narrower — remove pricing,
nothing else — and admin monitoring survived because it is not pricing. Two
commands would have settled it before the sentence was written:

```
wc -l app/templates/admin/index.html app/routes/admin.py
git status --porcelain -- app/templates/admin app/routes/admin.py
```

Both files are present and modified. Only `admin/subscriptions.html` was
deleted, and `/monitoring` still routes to the template.

This is the lesson below in a different costume: there the unchecked claim was a
line count, here it was a file's existence. Both times the check ran only after
a peer disagreed.

**Rule:** scope decisions cite the working tree, not a plan. A plan says what
someone intends; `git status` says what is true. When an entry excludes a file
because something else is removing it, verify the removal has happened — and if
it has not, write the decision down as open rather than inheriting the intent.

**Corollary:** the dangerous premise is not the one that is plainly wrong, which
gets caught. It is the one wrong today and roughly right in intent, because
every reader nods it through. Here it would have left exactly one screen in the
old chrome — the outcome the plan's own "nothing renders half-migrated" rule
exists to prevent.

---

## 2026-12-10 — Four checkable claims about one function, three wrong

Two sessions stated the length of `_proxy_get_impl` four times in an afternoon:
~355, 362, 358, and finally 347. Only the last was right. Every one of those
numbers was mechanically checkable at the moment it was written, and in every
case the check was run *after* someone disagreed — never before asserting.

The failure was not carelessness and not a missing convention. Reading code and
counting lines are different operations, and we each kept performing the first
while reporting the second. Each wrong number was then quoted forward by the
other session as established fact.

**Rule:** run the check in the same breath as writing the claim down, not when
challenged. `ast` settles a span in one line and cannot be fooled by decorators,
module-level strings or an accidentally indented comment:

```
python -c "import ast,pathlib; t=ast.parse(pathlib.Path('F').read_text()); \
print([(n.name,n.lineno,n.end_lineno) for n in t.body if hasattr(n,'name')])"
```

**Better rule:** prefer the claim that needs no checking. "Starts at `:523` and
runs to the comment block introducing the write blocker" survives every edit
above and below it. The anchor is not more accurate than the number — it
removes the thing that had to be kept accurate.

**Corollary for multi-session work:** a peer's specific, confident, verifiable
claim is still a claim. Three of the four above arrived with full reasoning
attached. Verify at the boundary, then say which parts held and which did not —
that exchange is what found the real answer.

## 2026-12-10 — A router-level dependency was the only auth on a route

`GET /api/scheduler/intervals` had no auth of its own. It was reachable
unauthenticated the moment `_require_scheduler_feature` — a *feature gate*,
attached at the router — was deleted during the billing removal. Every other
handler in that router already carried `Depends(require_auth)`; this one had
been relying on a dependency that existed for an unrelated reason. Fixed by
adding `Depends(require_auth)` to it; the router now has 9.
**Rule:** a route's authentication belongs on the route. A router-level
dependency added for feature-gating, rate-limiting or tracing is not auth, and
deleting it must never be able to expose an endpoint. When removing any
router-level `Depends`, list every handler under it and confirm each one
authenticates on its own first.

Related: `/billing/webhook` was removed from `_EXEMPT_PREFIXES` in
`app/main.py` at the same time — a CSRF exemption outliving the route it
exempted. **Rule:** exemption lists are not self-cleaning. Grep them whenever a
route is deleted.

Supersedes a coordinate, not a lesson: removing that gate took 26 lines out of
`routes/scheduler.py`, so the `get_snapshot_meta` reader cited as `:113` in the
entry below is now `:87`. The earlier entry stands as written — this file is
append-only — but do not chase that number.
**Rule:** line numbers rot and lessons do not. Write the rule; cite a symbol
you can grep for, not a coordinate.

## 2026-12-10 — Two agent-process failures during the doc restructure

**macOS filesystems are case-insensitive, so `Roadmap.md` and `ROADMAP.md` are
the same file.** Writing the new `ROADMAP.md` silently overwrote the old
`Roadmap.md`, and the delete list — which named `Roadmap.md` as a file to
remove — then deleted the new one. No data was lost (git had both), but the
work had to be redone.
**Rule:** before writing a file whose name differs from an existing one only by
case, delete the old one first, or check with `git ls-files | grep -i <name>`.
Never put both spellings in the same operation.

**A session told not to write is not prevented from writing.** The
`orbix-stocktake` session was started with `use_worktree: false` on the
reasoning that a discussion session only reads, and its brief said "do not
change code or docs unless the owner explicitly asks." The owner did ask it,
in its own window — legitimately — and it began executing Sprint 1 while this
session was editing documentation in the same checkout. Two writers, no
coordination, and the repo was in `continuous` checkpoint mode, so an
auto-commit could have baked in a half-finished state nobody had reviewed.
**Rule:** a session that *might* write gets its own worktree. An instruction in
a brief is not a mechanism — which is the same ask-don't-enforce failure the
feedback-loop design in `CLAUDE.md` exists to avoid.

## 2026-12-10 — Codebase facts that cost an afternoon each

**There is no shared query core.** `_proxy_get_impl` is a single ~385-line async
function at `app/routes/api_proxy.py:558-943`. It takes a FastAPI `Request` and
returns `JSONResponse`. Anything that needs to run a query without HTTP — an MCP
server, a CLI, a test — must first extract a `Request`-free function.
**Rule:** before adding a second surface, check whether a core exists. It does not.

**Billing gates are interleaved in the query hot path**, not wrapped around it:
`check_daily_request_limit` at `:578`, `_gate_format` at `:601` and `:785`.
**Rule:** deleting billing is surgery inside the query path, not file removal.
Extract the core first; the gates then show you which calls are load-bearing.

**`_get_engine` (`:385`) reads five FLAT keys off the api row** — `host`, `port`,
`default_database`, `username`, `password` — plus `db_type`. Table identity is
two fields, `schema_name` + `table_name`, never one `table`. The alias key is
`column_aliases`, not `aliases`.
**Rule:** any refactor that nests these into a `connection` dict breaks silently,
because `.get()` returns `None` instead of raising.

**Redis has exactly one writer.** `set_snapshot` is called only from
`scheduler_service.py:299` and `:322`. A second reader, `get_snapshot_meta`,
sits at `routes/scheduler.py:113` — also inside the scheduler.
**Rule:** deleting `scheduler_service` orphans the whole `get_snapshot` read
branch at `api_proxy.py:590-686`. Delete them together or carry ~95 lines of
permanently cold code in the hot path.

**The cache path and the SQL path have separate pagination and column
validation, and they diverge.** Cache: pagination `:611-624`, columns
`:627-633`, sort `:635-640`, and it silently falls back to `100,0,100,1` on a bad
value. SQL path returns 400 for the same input.
**Rule:** latent bug. Deleting the cache branch resolves it; porting it would
carry it forward.

**51 of the 107 committed test functions cover code the pivot deletes.**
**Rule:** "all tests still pass" is only a valid success criterion for the
extraction sprint. After the deletion sprint, state the expected new count.

## 2026-12-10 — Stale documents are believed

`Roadmap.md` claimed MongoDB, Neo4j, Redis, Elasticsearch and CouchDB browsing
(no such driver has ever existed, and NoSQL was removed in `5f624e2` on
2026-06-03), that `POST` inserts work (they return 405), that there were no
tests (151 pass) and no Docker (two Dockerfiles, two composes).
`STRATEGY.md` claimed LemonSqueezy six months after `2d71b57` replaced it with
Dodo Payments.
**Rule:** a document that confidently asserts something false is worse than no
document, because it will be believed. Verify any claim against the code before
acting on it — and before carrying it into a new document.

---

## 2026-07-03 — `is_demo` migration incident

**Symptom:** clicking Databases or APIs in the sidebar silently bounced to
`/dashboard` on prod. Every `/connections/` and `/generator` request had been
returning 500 for weeks.
**Cause:** prod was missing migration 016 (adds the `is_demo` column), hidden by
a swallow-and-redirect antipattern that sent errors to `/auth/login` → already
authed → `/dashboard`. `HANDOFF.md §5` confidently claimed prod was on 016.
**Fix:** applied 016 by hand to prod and staging; antipattern swept in `21c1207`
and `573a0bd`; auto-apply at boot in `17602ad`.
**Rules:**
1. Migration-status claims in handoff documents are opinions, not facts. Verify
   with a column-existence probe.
2. Silently redirecting exceptions to `/auth/login` is malpractice — an authed
   user bounces back to dashboard and the bug is invisible.
3. Manual migration application is the root cause. Auto-migrate at boot.

## Operational drills

**2026-06-02 — Backup/restore, local Postgres 18.3 — PASS.** `schema.sql` →
canary user → `pg_dump --format=plain --no-owner --no-acl | gzip` →
`DROP DATABASE` → recreate → `gunzip | psql -v ON_ERROR_STOP=1`. Pre/post
`md5(string_agg(...))` on `users` matched exactly.

**2026-06-03 — Staging stand-up on Railway — PASS.** Smoke 6/6 green. First
run took ~3h hitting every gotcha below; a repeat should take ~30 min. Prod
auto-deploy disabled, so promotion is explicit.

---

## Technical lessons

**Jinja2** — `<!-- {% include %} -->` still executes the include. Use `{# #}`.

**CSS** — `fixed` + `relative` on the same element: `relative` can override
`fixed`. Remove it. And `dark-surface` must be visually distinct from
`dark-bg`: `#0e1c2f` (blue-tinted), not `#0d1117` (near-black).

**psycopg2** scans the *entire* SQL string for `%`, including inside `--`
comments. A `%I` in a comment triggers a parameter-substitution error. Use
`quote_ident() || '...'` and strip `%I` from comments.

**`CREATE ROLE` is not idempotent** on Railway's persisted Postgres volumes —
the role survives service deletes via the data volume. Use
`DO $$ BEGIN IF NOT EXISTS ... CREATE ROLE ... ELSE ALTER ROLE ... END IF; END$$`
so the password is set either way. Hit on the second staging stand-up:
`CREATE ROLE` failed silently and the role kept `rolcanlogin=f`.

**Railway's displayed `POSTGRES_PASSWORD` can drift** from what the role
actually has. Run `ALTER USER postgres WITH PASSWORD '...'` explicitly, then
verify with psql from your laptop *before* wiring the app.

**Railway injects `$PORT`** (default 8080). The app must listen on it. Dockerfile
exec-form `CMD ["uvicorn", ..., "--port", "8000"]` does not expand env vars —
use shell form: `CMD uvicorn ... --port ${PORT:-8000}`.

**Railway routes through internal load balancers** (100.64.x.x), so
`request.client.host` returns the proxy IP. Use
`--proxy-headers --forwarded-allow-ips=*` and read the first `X-Forwarded-For`
value in rate limiters.

**Docker `COPY` strips the `+x` bit.** Scripts need `bash script.sh` or a
`RUN chmod +x scripts/*.sh`.

**`python:3.13-slim` has no `curl`.** Run smoke scripts from a laptop, not from
inside the container.

**`CsrfMiddleware`** blocks any POST/PUT/PATCH/DELETE without a same-host
`Origin`/`Referer` or `X-Requested-With: xmlhttprequest`. A bare curl POST gets
403 — that is the CSRF working, not a failure.

**Table names** — the scheduler table is `scheduled_jobs` (migration 011), not
`api_schedules`. Check `migrations/` for anything added after `schema.sql`.

**`api_logs` uses `timestamp`**, not `created_at`, as its partition key. Every
admin and analytics query must filter on `timestamp`.

---

## Working agreements

- Activate the venv before any app or test invocation.
- No `Co-Authored-By` trailer in commits.

## 2026-12-11 — Writing the honest sentence is a code review

The redesign's marginalia had to say what each screen actually does. Three
sentences turned out to be false, and none was a design error:

- "A password change signs you out" — `update_password` changed one column.
- "405s are excluded from the error rate" — nothing excluded them.
- "A role that can write is refused" — nothing inspected privileges.

All three had been true-sounding for long enough that nobody checked. They were
caught by trying to write them down next to the thing they described, where a
reader could compare the claim to the screen.

**Rule:** when UI copy states a guarantee, grep for the code that enforces it
before shipping the sentence. If the code is not there, the choice is to write
the weaker true sentence or to build the thing — never to ship the sentence.

**Corollary:** the bug and the false claim were the same defect wearing two
faces. Two of these three became security fixes, not copy edits. Prose that
cannot be verified is a defect report that nobody has filed yet.

## 2026-12-11 — Say the cost out loud, then build what was asked

Asked to expire "all sessions and API's" on a password change, the concern was
stated — a key cannot be re-logged-in, so revocation breaks every integration —
and the work was built as asked anyway, with the cost written into the
`Reverses if:` line. The owner reversed it within the hour, citing that exact
cost.

Both halves earned their keep. Raising the concern cost one paragraph. Building
it meant the reversal was a small edit to finished, tested code rather than a
negotiation about work that did not exist yet. And the `Reverses if:` line is
what made the reversal obviously correct instead of a change of mind.

**Rule:** when a request has a cost the requester may not have priced, say so in
a sentence and build it anyway. Put the cost in the decision's `Reverses if:`
line, because that is the line that turns a reversal into a decision already
made rather than an argument to re-run.

**Corollary:** a `Reverses if:` line that comes true the same day is the format
working, not a planning failure.

## 2026-12-11 — Two screens can each be self-consistent and still disagree

Three of four error-rate queries moved to a shared predicate. Monitoring kept
its own `status_code >= 400` and reported 16.1% while Analytics reported 0.8%
for the same traffic.

Nothing static could catch it. 158 unit tests passed, the detector was clean,
every file parsed, and both numbers were correct given the query each ran. The
contradiction existed only *between* two screens, so it needed both rendered
from one dataset to become visible — which took about a minute of running the
app with seeded traffic and clicking from one page to the other.

**Rule:** when a definition changes, grep for every copy before declaring it
done, and leave behind a test that fails if a new copy appears. `grep -rn
"status_code >= 400" app/routes/` would have found it in seconds; the test now
in `test_log_filters.py` finds the next one automatically.

**Corollary:** run the thing. A seeded local instance is not a nicety at the
end of a UI change — it is the only check that sees two pages at once, and it
found in a minute what the whole static suite could not.

## 2026-12-14 — "Remove the explanations" is not one instruction, it is three

Asked to strip the marginalia and explanations, a bulk delete of every
`.note` block would have removed, along with the prose:

- the flash messages (`Done`, `Refused`, `Something failed`) that every
  redirect writes its result into — the app would have gone silent on success
  and on failure alike;
- `Shown once — copy it now`, the only warning that an API key is about to
  become unrecoverable;
- `No grace period, no undo` on the revoke form.

They shared a class with the marginalia because they are drawn the same way,
not because they say the same kind of thing. Seven of the thirteen survivors
looked exactly like prose in a grep and were load-bearing.

**Rule:** a selector is not a meaning. Before deleting by class, read what
each match actually says — and never let an instruction about *tone* delete
something that reports an outcome or warns about an irreversible action.


## 2026-12-14 — The docs documented a write API that has never existed

The documentation page carried an "Inserting Data (POST)" section with a JSON
body example, and listed `201 Created — record inserted successfully` among
the response codes. A live check returns, and has always returned:

```
405 Method Not Allowed   Allow: GET
{"error": "OrbixAPI is read-only. Write operations are not supported."}
```

So the one page whose job is to tell people what the API does contradicted
the product's single security guarantee, in the product's own voice. Worse,
it is not only the docs: the declaration form still offers POST, PUT and
DELETE checkboxes, stores whatever was ticked in `enabled_methods`, and the
success page rendered a blue POST badge for it.

Nobody wrote this as a lie. It is v1 copy and v1 form fields that outlived
the feature, and no check ever compared them to the transport layer.

**Rule:** a claim about behaviour is only true until the behaviour changes.
When a capability is removed, grep the templates for its verb — the docs, the
forms and the confirmation screens each assert it separately, and deleting
the code silences none of them.


## 2026-12-14 — A widget that restates another page is not a metric

The first analytics redesign gave the Databases connection list a full panel.
The owner asked the right question — "why do we need these 2 widgets" — and
the honest answer for one of them was: we don't. It showed which connections
exist, which is the Databases page's job, and its only analytic content was a
per-database read count that the endpoints table above it already broke down
per path.

The tell is the question the widget answers. "What is configured?" is a
settings question and belongs on the settings screen. "What happened, and does
it need me?" is the analytics question. The API keys panel that replaced it
answers the second — an unused key is one you can revoke — and nothing else in
the app answers it at all.

**Rule:** before giving a panel space on a dashboard, name the action its
reader takes because of it. If the answer is "go look at the page this is
copied from", cut it.

## 2026-12-14 — Four mockups cost less than one wrong build

The analytics page went through A/B, then B1/B2/B3, then a reorder, before a
line of it was written. Each round was a standalone HTML file with the real
stylesheet inlined and real figures from the dev database — cheap to make,
cheap to throw away. The reorder the owner asked for (ledger first, the two
trends side by side) is better than what I proposed, and putting the charts
side by side revealed something neither of my layouts had: an error spike can
now be read against the traffic spike on the same row.

Two bugs surfaced in mockups rather than in the app: a key/value table in a
one-third column overflowed and `.panel`'s `overflow-x:auto` silently hid the
values, and four summary cards broke 3+1 at 1024 and orphaned the fourth.

**Rule:** this is the 2026-12-11 lesson's "show one screen before building
eight" working as intended. Keep paying the mockup toll — it is a rounding
error against a rebuild.

## 2026-12-14 — A narrower breakpoint does not beat a heavier selector

`.figures.four { grid-template-columns: repeat(4, ...) }` was added inside
`@media (max-width:1240px)` to stop four cards breaking 3+1. At 420px the
cards were still two across, because the mobile rule that should have taken
over was `.figures` — specificity (0,1,0) against the newcomer's (0,2,0).
Media queries do not add specificity. The narrower query was not "more
specific", it was just a different condition wrapping a lighter selector, and
the lighter selector lost at every width.

Caught by measuring `gridTemplateColumns` at 420px, not by looking — two
186px cards side by side read as a deliberate compact layout in a screenshot.

**Rule:** when a rule for a component is added at one breakpoint, name that
same selector at every narrower one that has to override it. And check a
responsive fix by reading the computed value at each width, because the
broken state usually looks intentional.

## 2026-12-14 — The 2px the eye reports as "untidy"

A panel's heading sat at 18px from its edge; the table inside it sat at 16px
left and 14px right. Nobody can name a 2px stagger, but every panel with a
table had a faintly ragged left edge and a right edge that missed the header
link above it. Measuring `getBoundingClientRect().left` on the heading and on
the first cell gave 279 and 277.

**Rule:** a container's inset is one number, and everything that sits inside
it uses that number. When a complaint is "it should be aligned properly" with
nothing specific attached, measure the edges rather than hunting by eye —
the offender is usually a padding that was typed once and never compared.

## 2026-12-14 — The logo was a stock icon named "api"

Every pre-login page — nine auth screens and the marketing site — drew its
brand mark as the Material Symbols glyph `api` inside a gradient box. The
signed-in app drew the real Orbix mark as inline SVG. So the logo a visitor
saw on the login page was not the logo they saw one second later on the
dashboard, and nobody had noticed because both sat in an identical gradient
container: the frame matched, the thing inside it did not.

Worth keeping: the fix was small precisely because the container was already
right. Thirteen glyph spans became one `_mark.html` macro. The surrounding
Tailwind, the gradient and the glow all stayed.

**Rule:** a brand mark is not an icon and never comes from an icon set. When
auditing identity, compare the glyph, not the badge around it — and grep the
icon-font names for the ones that sound like the product's category (`api`,
`storage`, `hub`), because that is what a stand-in gets called.

## 2026-12-14 — The redesign removed the sign-out and nothing caught it

The old Tailwind sidebar had a logout link. The redesigned rail that replaced
it did not. Eight screens shipped with no way to end a session, and it was
the owner who noticed, not me — I had been signing out all session by typing
`/auth/logout` into the address bar, which is exactly the habit that hides
the bug. The route worked perfectly, so nothing failed; only the door was
missing.

**Rule:** when a component is replaced rather than edited, diff the old one's
*affordances*, not its markup — list what a user could do from it, and check
each one still has a control. A working route is not a reachable feature, and
a tester with a URL bar is not a user.

## 2026-12-14 — I changed a password to work around a login I had not diagnosed

Earlier today I decided a dev session had expired and reset the demo user's
password hash. The session had not expired; the login screen was a transient
reload. The owner then could not sign in, because the credential they knew no
longer existed — and their five attempts tripped the per-identifier account
lockout in `AuthService.authenticate_user`, so by the time the right password
was known it *still* failed, with the same "Invalid email/username or
password" the wrong one gives.

Three separate costs from one unnecessary write: a credential destroyed, a
lockout triggered, and a diagnosis made harder because the unified error
message is deliberately indistinguishable from a wrong password.

**Rule:** never write to auth state to get past something you have not
diagnosed. A login that looks broken is a thing to read, not to reset — and
`SELECT` first is always available. If a credential must change, say so in
the same breath and record it where the project can find it, not only in chat.

**Found while diagnosing it:** the lockout buckets on the *typed identifier*,
lower-cased, not on the resolved account. `demo` and `demo@example.test` are
one account with two independent counters, so the 5-attempt limit is really
5-per-identifier. Not fixed here — it changes security behaviour and needs
sign-off.

## 2026-12-14 — Every failure in the new template test was the test's fault

The first run of `test_templates_render.py` reported six broken templates.
None were broken. The stub context could not be formatted as a number,
compared against a threshold, iterated, or `.items()`-ed, and `request=None`
has no `query_params` — so six templates raised on the harness, not on
themselves. Fixing the stub took five rounds and found no product bug.

That is the normal shape of a first test against existing code, and it is
worth saying plainly: a new test that fails on day one is evidence about the
test until proven otherwise. Had I "fixed" the templates to satisfy it, I
would have damaged five working pages to please a broken harness.

**Rule:** when a brand-new test fails against code already running in a
browser, suspect the harness first. Confirm the test can fail for the right
reason — break something deliberately and watch it catch that — before
trusting a single one of its passes.

## 2026-12-14 — A reset that zeroes margin also un-centres every modal

`*{margin:0;padding:0;box-sizing:border-box}` is the first rule in
`orbix.css`. A native `<dialog>` opened with `showModal()` is centred by the
browser's own `margin:auto`, so the reset silently pinned both dialogs to the
top-left corner, over the navigation rail. `showModal()` was being called
correctly the whole time; the markup was fine; the JavaScript was fine. One
line in a reset written months earlier moved them.

`dialog{margin:auto}` is the entire fix, and it covers every dialog added
later.

**Rule:** a blanket reset is a decision about every element the browser
styles for you, including the ones you have not used yet. When a native
element behaves oddly and your markup looks right, read the reset before
reading anything else.

**The second half of the same hour:** the fix appeared not to work, because
the browser was holding a cached `orbix.css` — the stylesheet was linked with
no version stamp. I nearly re-diagnosed a bug I had already fixed. Verify
that the CSS under test is the CSS being served before concluding a fix
failed.
