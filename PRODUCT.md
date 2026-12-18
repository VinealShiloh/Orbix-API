# Orbix — Product

> Replaced in place. Changes need human approval: this file encodes intent, and
> only the owner knows it.
>
> Supersedes `tasks/STRATEGY.md`, `Project_Doc.md`, `Orbix.md` and
> `Market_Deck.md`, all of which described a SaaS business cancelled 2026-12-10.

## What this is

A self-hosted, read-only API layer over SQL databases. You connect a database,
declare endpoints over its tables, and get REST endpoints with filtering,
sorting, pagination and column selection — in JSON, CSV or Parquet. Nothing you
declare can write to your database: mutating HTTP verbs are refused at the
transport layer, not filtered afterward.

It is an open-source personal project. There is no hosted service, no pricing
and no company.

## One-line pitch

> Turn a SQL database into read-only APIs that agents and dashboards can call,
> self-hosted, in one container.

## Who it is for

| Who | What they do today |
|---|---|
| Someone wiring an AI agent to a database | hands the agent an arbitrary `query(sql)` tool and hopes |
| A data engineer fielding BI requests | writes a one-off Flask endpoint per request |
| Anyone needing a read slice of a client's DB | builds and hosts a small API by hand |

### The gap in this section — read it before building on it

The honest version: nobody has yet named the user who **explicitly does not
want** their agent doing open-ended SQL exploration. That is the whole premise
of a pre-declared endpoint. People tolerate `query(sql)` tools precisely because
they want exploration, and Orbix only answers questions someone anticipated.

Google's MCP Toolbox and Microsoft's Data API Builder already ship
human-pre-declared parameterised agent tools, so this is occupied territory, not
a gap in the market. The test for whether the premise holds is in `ROADMAP.md`.
This section gets rewritten when that test returns — not before, and not by
inventing a user to fill the space.

## Non-goals

- **Will NOT write to your database.** No POST/PUT/PATCH/DELETE to user data,
  ever. Enforced by `proxy_write_blocked`, which returns 405 with `Allow: GET`.
  This is the security story and it is not negotiable.
- **Will NOT support NoSQL.** Removed in `5f624e2` on 2026-06-03 and staying
  removed. This is why vector databases are out of scope.
- **Will NOT be a hosted SaaS.** No billing, no plans, no accounts-as-a-service.
- **Will NOT serve media.** APIs for video and image rendering are a different
  product — object storage, transforms, CDN cache behaviour. They share almost
  nothing with a SQL query path. If built, a separate repository.
- **Will NOT be sold.** No Acquire.com listing.

## Success looks like

- [ ] A stranger runs one command and has a working read endpoint in under five
      minutes, on a clean machine, from the README alone.
- [ ] An agent can call a declared endpoint without being able to reach anything
      that was not declared.
- [ ] One endpoint declaration produces the REST route, its OpenAPI entry and
      its MCP tool with no drift between them.
- [ ] A licence file exists. (See `ROADMAP.md` — currently none, which makes the
      repo all-rights-reserved and therefore not actually open source yet.)
