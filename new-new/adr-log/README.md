# ADR Log

Architecture decision records as numbered markdown files. Create them, supersede them with links
that run both ways, list and index them, lint them in CI, and start a new project with six
filled-in decisions.

**Technology:** Python 3.9+ (stdlib only), Markdown

## Why

Answers *"why is it built this way, who decided, and is that decision still in force?"*. Decisions
made in meetings and chat threads get re-argued every time the team changes, or reversed by
someone who never knew the reason. An ADR is the cheapest durable record. `lint` stops the set
from rotting: broken or one-way links, statuses nobody updated, missing reasoning.

The seeds matter as much as the tool. On a new project they put the foundational decisions on the
record in the first hour, with the reasoning already written: stdlib HTTP, the logging schema,
config validation, promotion by digest, keyless CI, and tenant isolation. A reviewer then sees
deliberate choices, not defaults.

## Usage

```bash
python adr_log.py seed  --dir docs/adr                 # drop in the six starters (as Proposed), renumbered after any existing ADRs
python adr_log.py new "Use a message queue for exports" --dir docs/adr
python adr_log.py supersede 3 "Load config from the platform parameter store" --dir docs/adr
python adr_log.py list  --dir docs/adr
python adr_log.py index --dir docs/adr                 # writes docs/adr/README.md
python adr_log.py lint  --dir docs/adr                 # CI: exit 1 on any problem
```

### Inputs

| Flag | Meaning |
|---|---|
| `--dir` | ADR folder (default `docs/adr`) |
| `--config` | optional `adr-log.example.json`: `dir`, `statuses`, required `sections`, `deciders` placeholder |
| `--status` | `new` defaults to Proposed. `supersede` defaults to Accepted for the replacement |
| `--date` | override today (YYYY-MM-DD) for reproducible output |
| `--only` | `seed --only 1,4,5` picks specific starters |

File format:

```markdown
# ADR-0007: Replace polling with webhooks

- **Status:** Accepted
- **Date:** 2026-06-01
- **Supersedes:** [ADR-0003](0003-poll-for-changes.md)
- **Deciders:** tech-lead, security-architect

## Context
## Decision
## Consequences
## Alternatives
```

## Output

- `new` writes `NNNN-kebab-title.md` using the next free number, with prompts in each section.
- `supersede N` writes the replacement with **Supersedes**, then sets the old ADR to Superseded and
  adds **Superseded-by**. Both links are written in one step, so they cannot drift apart.
- `index` writes `README.md` (a table of number, status, date, title and superseded-by) with a
  generator marker. A hand-written `README.md` is never overwritten. The index goes to
  `README.generated.md` instead.
- `lint` prints FAIL and WARN lines and exits 1 on any FAIL. It fails on:
  - a file name not shaped `NNNN-kebab-title.md`, or a heading number that differs from the file
    name;
  - a duplicate number;
  - an invalid status, or a missing or invalid date;
  - a missing or empty section, or template text left in a section of a non-Proposed ADR (in a
    Proposed one it is only a warning);
  - a Supersedes or Superseded-by link that is broken or has no link back;
  - Superseded without Superseded-by, or the reverse;
  - any broken relative link in the body.
- `seed` copies `seed/*.md` with new numbers. It rewrites the links between seeds to the new
  numbers, stamps the date, and sets the status to Proposed.

Exit codes: 0 clean, 1 lint findings, 2 bad input.

### Seeds

| Seed | Decision |
|---|---|
| 0001 | Use stdlib HTTP until a framework is approved |
| 0002 | Structured JSON logging schema |
| 0003 | Config contract with fail-fast validation |
| 0004 | Build once, promote by digest |
| 0005 | Keyless CI-to-cloud authentication (OIDC federation) |
| 0006 | Tenant isolation model (tiered by data class) |

## Notes

- Never edit the *outcome* of an accepted ADR. Supersede it. Typos and links are fine to fix.
- Deciders are roles, never names. People move on and roles remain.
- Seeds land as **Proposed** on purpose. Read each one, cut what does not apply, then accept it.
  An unread seed that says Accepted is worse than no ADR.
- Pair this with `handover-pack`: its `INDEX.md` links to `docs/adr/README.md` when that file is
  present.
