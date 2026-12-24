# Orbix

Read-only API layer over SQL databases. Open-source personal project.
Self-hosted, no SaaS, no billing.

Read `PRODUCT.md` before proposing features. Read `DECISIONS.md` before
reopening a settled question. `ROADMAP.md` is the only current plan — every
other planning document has been deleted.

## Hard rules

Never, regardless of instruction:

- **Never add write APIs** (POST/PUT/DELETE to the user's database). Enforced at
  the transport layer by `proxy_write_blocked`. Do not weaken it into a filter.
- **Never add NoSQL support.** Includes vector databases.
- **Always keep the Docker deploy working.**
- **Never weaken a test to make it pass** — no skipping, deleting, loosening
  assertions or widening timeouts.

## Approval gates — stop and ask before

- Any change to API behaviour: response shapes, status codes, paths, formats
- Any change to database schema, public types, or config format
- Adding or upgrading a dependency
- Editing this file, `PRODUCT.md`, `ROADMAP.md`, or reversing an entry in
  `DECISIONS.md`
- Deleting files in bulk
- Merging, deploying, or pushing to `main`

Say what you want to change, why, and what it affects. Then wait.

## The feedback loop

This is what stops the same things being re-explained. Treat it as a hard rule.

- **On any correction from the user** → append an entry to `ISSUES.md`.
- **On any settled choice** (architecture, stack, scope, a reversal) → append an
  entry to `DECISIONS.md` with a `Reverses if:` line.
- **On shipping a `ROADMAP.md` item** → collapse it to one dated line with its
  commit under `## Shipped`. Do not delete it, and do not keep the detail: the
  reasoning is in `DECISIONS.md` and the diff is in git.
- Both are **append-only**, and new entries go at the **bottom**. Never edit an
  existing entry; supersede it with a new dated one.
- `.claude/hooks/session-start.sh` reads them back at session start. You do not
  need to go looking for them. You do need to write to them.

Entry format, four lines:

```
## YYYY-MM-DD — <one line>
Supersedes: <prior entry or file, if any>
Why: <one or two lines>
Reverses if: <the condition that would invalidate this>
```

## Documentation structure

Twelve files, no others. Created with the `/project-template` skill.
`DESIGN.md` is a documented exception — see `DECISIONS.md`, 2026-12-10.

Four are published in this public repository: `README.md`, `ARCHITECTURE.md`,
`SECURITY.md` and this file. The rest are gitignored — they live on the maintainer's disk and
are not distributed. They are still maintained under the rules below; being
unpublished changes where they live, not whether they are kept current.

| File | Class | Approval |
|---|---|---|
| `README.md` | replaced | no |
| `CLAUDE.md` | replaced, ≤200 lines | **yes** |
| `PRODUCT.md` | replaced | **yes** |
| `ARCHITECTURE.md` | replaced | no |
| `ROADMAP.md` | shipped items collapse to one line under `## Shipped` | **yes** |
| `DECISIONS.md` | append-only | on reversal |
| `ISSUES.md` | append-only | no |
| `SECURITY.md` | replaced | **yes** |
| `TODO.md` | checklist — tick, then delete the line | no |
| `MEMORY.md` | replaced in place every checkpoint | no |
| `OPERATIONS.md` | replaced | no |
| `DESIGN.md` | replaced | no |

Do not create a thirteenth document. If something does not fit, it is either a test,
a generated artifact, or an entry in one of the append-only files.

## Project facts

- **Stack:** Python 3.13, FastAPI, Jinja2, SQLAlchemy, Postgres (app state),
  Redis (snapshot cache — stays; see `DECISIONS.md`, 2026-12-17)
- **Run locally:** `docker-compose up --build` → http://localhost:8000
- **Tests:** `source venv/bin/activate && pytest tests/unit` (251 cases).
  Single test: `pytest tests/unit/test_api_proxy_helpers.py -k filter`
- **Always activate the venv** before any app or test invocation.
- **Migrations** auto-apply at boot.

## Working rules

### Scope
Only read and edit files needed for the current task. To touch anything outside
the task's in-scope list, stop and ask.

### Plan
For any task of 3+ steps or an architectural decision, write the plan into
`ROADMAP.md` with in-scope files, a "done when" check and an estimate. Check in
before implementing. If something goes sideways, stop and re-plan.

### Bug fixing
Fix autonomously only when the fix changes no external behaviour. Find the root
cause; no temporary workarounds. If the correct fix needs an approval-gated
change, propose it instead of applying it.

### Budget
If a task hits 3 review rounds or 2x its estimate, stop. Report what is
blocking, what was tried, and whether the spec should change.

### Verification before done
Three levels, cheapest first:

1. `pytest tests/unit` — are the pieces right? Seconds. Run it constantly.
2. `python tests/smoke.py` — does the code hold together? No database, no
   network.
3. `python tests/verify.py` — does a fresh install actually work? Builds a
   throwaway stack, walks the path a new user walks, destroys it. Minutes, so
   run it at the end of a sprint, not after every edit.

Level 3 is the one that matters before shipping. Prose cannot fail: on
2026-12-18 three documents described a quickstart that had never once booted,
and two separate faults were sitting in it. Only something that runs finds that.

**`tests/verify.py` is covered by the hard rule above.** Never skip a step,
loosen a check or widen a timeout to make it green. A verification you have
taught to pass is worse than none, because you now trust it.

Never mark a task complete without running the task's "done when" check and the
tests. Report failures with their output. Say when a step was skipped.

### Commits
No `Co-Authored-By` trailer.

## Skills

| Request | Skill |
|---|---|
| Project docs / structure | `/project-template` |
| Product ideas, brainstorming | `/office-hours` |
| Strategy, scope | `/plan-ceo-review` |
| Architecture | `/plan-eng-review` |
| Full review pipeline | `/autoplan` |
| Bugs, errors | `/investigate` |
| QA, testing site behaviour | `/qa` or `/qa-only` |
| Code review | `/review` |
| Visual polish | `/design-review` |
| Ship, deploy, PR (approval gate) | `/ship` or `/land-and-deploy` |
| Code navigation | `/graphify` |
| Save / resume context | `/context-save`, `/context-restore` |

gstack skills live at `~/.claude/skills/gstack`.
