# Design

> **Replaced in place.** The visual world of the Orbix app screens.
>
> A ninth document by exception — see `DECISIONS.md`, 2026-12-10. It exists
> because a visual world is a set of durable decisions that a future session
> will otherwise re-derive, and re-derive differently.
>
> Replaced 2026-12-11 by the owner's call. The Reference Manual world that
> this file described from 2026-12-10 was built, run and rejected: it was
> judged worse than the dark console it replaced, and not explanatory enough
> to anyone. See `DECISIONS.md`, 2026-12-11.

## The world — the Console

A dark instrument panel. Near-black ground, raised surfaces, colour used to
separate kinds of number rather than to decorate.

This is a return, not a new direction. The world before 2026-12-10 was a dark
blue/violet console, and it was better. What it lacked was not taste but
speech: figures with no statement of what they meant, and screens that assumed
the reader already knew what Orbix refuses to do.

So the Console keeps the marginalia column the Reference Manual introduced.
That column is the part of the previous world worth keeping — it is where the
product explains itself at the moment you need it: the role-creation SQL on
the add-database screen, what a column of zeros means, why a refused write is
not an error.

Marginalia states what the code does, checked against the code. A note that
describes behaviour the product does not have is worse than no note, because
this is the one place a reader trusts without verifying.

**Anti-reference:** the light grey-on-white "one accent" SaaS dashboard. Also
a dark theme that is merely an inverted light theme, where every colour that
read on paper is left to wash out on black.

## Tokens

Defined once, in `app/static/orbix.css`. Nothing else may declare a colour.

| Token | Value | Use |
|---|---|---|
| `--paper` | `#080B11` | page ground |
| `--paper-2` | `#0D1117` | nav rail, cards, panels, sticky header |
| `--paper-3` | `#141C27` | raised fill |
| `--white` | `#111823` | input fields |
| `--raised` | `rgba(255,255,255,.035)` | row hover, table head |
| `--ink` | `#FFFFFF` | body text |
| `--ink-2` | `#C8D3E0` | code and path text |
| `--mute` | `#93A1B5` | labels, secondary text |
| `--rule` | `#1E2A3A` | hairline rules, card borders |
| `--rule-2` | `#2C3C50` | input borders, secondary button borders |
| `--primary` | `#256AF4` | primary action, focus ring, active nav |
| `--accent` | `#7C3AED` | gradient partner — brand mark and avatar only |
| `--slate` | `#72AEFF` | links, marginalia headings, verb badges |
| `--moss` | `#34D399` | healthy, active |
| `--amber` | `#FBBF24` | **refused writes, and nothing else** |
| `--brick` | `#F0787A` | warnings, destructive actions, the read-only badge |

### The colour rule that matters

Three states look similar from a distance and mean entirely different things.
They do not share a colour:

- **Green** — healthy, active, succeeded.
- **Amber** — *refused, and that is correct.* A write turned away at the
  transport layer is the product working. It gets `.refused`, never `.warn`.
- **Red** — something is wrong and wants a human. A degraded connection, an
  error rate above threshold, a destructive button, the read-only badge.

The previous world drew refused writes in the same brick red as genuine
failure, which is exactly the misreading the three truthfulness fixes of
2026-12-11 existed to end. Do not merge these.

## Type

Two families, both self-hosted under `app/static/fonts/`. The container
fetches no font — it may have no egress at all.

- **IBM Plex Sans** — everything: chrome, labels, running text.
- **IBM Plex Mono** — every path, figure, measurement and code block.
  Figures use `font-variant-numeric: tabular-nums` so columns of numbers line
  up.

Source Serif 4 is still vendored and still declared in `@font-face`, but
nothing references it. It was the Reference Manual's running face. Left in
place rather than deleted, because deleting vendored assets was not part of
this change.

## Structure

- **The rail** — 232px, fixed, dark surface, a hairline blue gradient along its
  top edge. Grouped links with inline SVG icons. The brand mark sits in a
  gradient tile. Below 820px it becomes a horizontal scrolling bar and the
  active item is marked by an underline rather than a filled pill.
- **The sticky page head** — title, one line of subtitle, actions. It stays put
  while the work scrolls under it.
- **The figures band** — `.figures`, an auto-fitting grid of cards, each one
  number with its label and a rule separating a one-line note explaining what
  the number means. The note is not optional; it is the explanatory habit.
- **The work area** — `.work`, a two-column grid: the ledger and panels on the
  left, the marginalia column on the right, a hairline spine between. Below
  1100px the marginalia drops beneath the work rather than squeezing it.
- **Panels** — `.panel`, a bordered card with its heading inside. Panels scroll
  horizontally when a ledger is wider than the card; a ledger stays a ledger
  rather than wrapping its paths.
- **Marginalia** — `.note`, a raised block with a 2px left edge in slate, or in
  brick when it carries a warning. The Reference Manual ruled these off with a
  hairline; on a dark ground a hairline disappears, so they became blocks.

## The mark

Three rows of a table start flat, bend into the route, and merge into a single
stroke that ends at one endpoint. Many rows, one address — the product in one
glyph. Built on a 32-unit grid.

The full three-row mark fills in below about 20px, so `static/favicon.svg` is a
separate cut: two rows, heavier strokes, a larger endpoint. Concepts and the
full account are in `mockups/logo/`.

## Scope

Eight screens extend `templates/_base.html` and include `_sidebar_manual.html`:
dashboard, connections list / add / edit, analytics, api_keys, settings, admin.

`generator/*`, `auth/*`, `docs/*`, `website.html` and `redirect.html` keep the
old chrome and their own `<head>`, and include `_sidebar.html`. Nothing renders
half-migrated. The login page is therefore still the pre-2026-12-10 design.

## How the world was swapped

The class vocabulary is deliberately world-agnostic — `.figures`, `.panel`,
`.note`, `.rail`, `.state`, `.path`, `.ro` describe what a thing *is*, not what
it looks like. Moving from the Reference Manual to the Console changed
`app/static/orbix.css`, the rail (brand mark and icons), and four words of
markup. The eight screen templates were otherwise untouched.

Keep it that way. A class named for an appearance is a class that has to be
edited the next time the appearance changes.

## Charts

One form, used twice on Analytics: a column chart, drawn as inline SVG by
`analytics/index.html`. No chart library, and no CDN — see DECISIONS.md,
2026-12-14.

| Part | Rule |
|---|---|
| Columns | `--slate`, at most 24px wide, 2px corner, square on the baseline |
| Errors | `--brick`, on their own plot, never a second axis on the requests chart |
| Gridlines | `--rule`, horizontal only — a time axis gets no verticals |
| Reference line | `--mute`, 1.5px, dashed 6/4, labelled in the right margin |
| Tick labels | mono, 11px, `--mute`; first and last day only |

Two rules behind those. A reference line is not a series, so it never wears a
series colour. And two quantities of different magnitude get two plots rather
than two y-axes: a handful of errors against a few hundred requests is an
invisible line on the baseline.

The chart is sized from its host's measured width and redrawn on resize,
rather than scaled from a fixed `viewBox`, so its labels stay 11px at every
window width.
