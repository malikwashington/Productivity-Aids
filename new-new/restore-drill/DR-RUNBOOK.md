---
title: Disaster recovery runbook
last_updated: 2026-12-18
review_every: 90 days
owner: service-owner
---

# Disaster recovery runbook

Copy this runbook per system. Fill in the bracketed parts. Re-date `last_updated` after every drill
or real event. A runbook that is older than its last architecture change is wrong.

## Roles

| Role | Does | Does not |
|---|---|---|
| **Incident lead** | owns the decision tree, the timeline and the go/no-go for failback | type commands |
| **Recovery operator** | runs the restore (the same `restore_drill.py` plan used in drills, with `--apply`) | decide scope |
| **Data owner** | accepts or rejects the restored data (counts, parity, RPO) | run the restore |
| **Comms lead** | sends the drafted messages below, after the incident lead approves them | improvise numbers |
| **Scribe** | records times and decisions; feeds the post-incident review | — |

No one holds two of these roles in a real event unless the incident lead writes down why.

## Objectives

| System | RPO | RTO | Last drill (from `drills.jsonl`) | Result |
|---|---|---|---|---|
| <system> | <15 min> | <2 h> | <date, seq #> | <pass/fail> |

`python restore_drill.py report --log drills.jsonl` produces this table, and its chain status, from the evidence.

## Decision tree

```
Is data lost or corrupt, or only unavailable?
├── Unavailable only (zone/region/service outage)
│   ├── Provider ETA inside RTO?  -> wait, communicate (draft A), re-check every 30 min
│   └── No / unknown              -> fail over to standby or restore in the recovery region -> RESTORE
└── Lost or corrupt
    ├── Know WHEN it went bad?    -> restore point = just before it (PITR) -> RESTORE
    └── Do not know               -> stop writes first (contain), then find the time from the audit log,
                                     then RESTORE. Never restore over the damaged copy.

RESTORE
  1. Restore into a NEW target, in the same tenant and env (the drill plan enforces this).
  2. Verify: row counts and parity (the drill plan's verify steps), plus RPO (newest committed data).
  3. Data owner accepts?  no -> choose an earlier restore point and repeat from 1.
  4. Cut over: point the application at the restored target (DNS / connection string / config).
  5. Keep the damaged copy, read-only, until the post-incident review closes.
```

## Communications (drafts: a human reviews and sends)

**A. Initial notice:** within 30 minutes of declaring.
> Subject: [Incident] <system> degraded since <time UTC>
> We are aware that <system> is <unavailable / returning incorrect data> since <time UTC>. Impact:
> <who / what>. We are <waiting on provider / restoring from backup>. Expected next update: <time UTC>.

**B. Restore under way**
> We are restoring <system> to its state at <restore point UTC>. Changes made after that time may
> need to be re-entered; we will confirm the exact window. Current estimate for service: <time UTC>.

**C. Restored**
> <system> was restored at <time UTC> from data as of <restore point UTC>. Data entered between
> <restore point> and <incident time> <is / is not> included; <action needed by users, if any>.
> A review will follow.

Never put a number in a message that the data owner has not confirmed.

## Failback

1. Confirm the primary location or service is healthy, and that the root cause is fixed. A failback
   into the original fault becomes a second incident.
2. Reverse-sync, or restore from the recovery copy into the primary, using the same plan style with
   `source` and `target` swapped. Still same tenant and env, still a new target.
3. Verify with the same checks. The data owner accepts.
4. Cut over in a change window. Keep the recovery copy until one full business cycle has passed.
5. Run `restore_drill.py run --cleanup` on the drill and recovery targets only after the review closes.

## After every drill or event

- Append the drill result (`--apply` does this) and run `verify-log`.
- If RTO or RPO was missed, open an issue with the slowest step from the log.
- Update `last_updated` and the objectives table above.
