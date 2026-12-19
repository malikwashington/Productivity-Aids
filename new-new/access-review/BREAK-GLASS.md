# Break-glass: time-boxed elevation

Break-glass is the door you open when the normal path is broken: the pipeline is down, the identity
provider is down, or an incident needs a change faster than the change process allows. It exists so
that nobody needs *standing* admin access "just in case". It is only safe if every use is
recorded, bounded and reviewed.

## The rules

1. **Separate principals.** Break-glass identities are dedicated (`bg-admin-1`, `bg-admin-2`), never
   someone's everyday account. They hold no access until elevated, or their credentials sit sealed
   in the secret store with dual control.
2. **A record before, or within minutes of, use.** Each elevation has a record:
   `principal`, `start`, `end`, `ticket`, `approver`, `reason`. The approver is never the user.
3. **Time-boxed.** The window is at most `max_window_hours` (default 4). Longer work opens a new
   record, which forces a fresh decision.
4. **Loud.** Every assume / sign-in of a break-glass principal raises an alert to the security
   channel. The alert stream is the `events` input to `access_review.py break-glass`.
5. **Reviewed every time.** After the window closes: what was done, was it needed, should it become
   a normal runbook or pipeline step. Rotate the credential if it was revealed to a human.
6. **Tested.** Use it in a drill each quarter. A break-glass path nobody has tried is a guess.

## Proving it

```bash
python access_review.py break-glass --events break_glass_events.jsonl --records break_glass_records.json
```

| Finding | Meaning |
|---|---|
| `UNCOVERED` | a use with no record whose window contains it. The serious one. |
| `OVERLONG` | a record window longer than `--max-hours` |
| `NO-TICKET` / `NO-APPROVER` | a record that cannot be traced to a decision |
| `SELF-APPROVED` | the approver is the break-glass principal |

Exit 1 on any finding. Run it on a schedule against the alert export so a gap is found in days, not
at the next audit.

## Event and record shape

```json
{"principal": "bg-admin-1", "at": "2026-12-01T03:15:00Z", "action": "AssumeRole"}
```

```json
{"principal": "bg-admin-1", "start": "2026-12-01T03:00:00Z", "end": "2026-12-01T05:00:00Z",
 "ticket": "INC-0001", "approver": "incident-commander", "reason": "<what was broken>"}
```

Where events come from: AWS CloudTrail `AssumeRole` / `ConsoleLogin` filtered on the break-glass role;
Azure sign-in logs or PIM activation audit; GCP audit logs for the break-glass account. Export as JSON
lines with the fields above.

## Vendor patterns

| Cloud | Pattern |
|---|---|
| AWS | dedicated role with an MFA condition and a short `MaxSessionDuration`; EventBridge rule on assume |
| Azure | PIM-eligible role with approval required and a maximum activation duration; two cloud-only emergency accounts excluded from conditional access but alerted |
| GCP | conditional IAM binding with `request.time < timestamp(...)`, granted per incident and expiring by itself |
