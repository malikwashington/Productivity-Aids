---
name: incident-triage
description: Structured first-hour triage of a reported failure in {{project_name}} - scope, timeline, evidence, hypothesis, next safe action. Read-only investigation; proposes, never executes, remediation.
---

# incident-triage

Work through these in order and write each section to `out/incident-<date>.md`:

1. **Report** - what was observed, by whom (role), when, and how it was detected.
2. **Scope** - what is affected and what is confirmed NOT affected.
3. **Timeline** - last known good, first known bad, and the changes in between
   (`git log --since`, deploy records, config changes).
4. **Evidence** - logs, outputs and file paths, quoted. Mark anything inferred as `inferred`.
5. **Hypotheses** - ranked, each with the evidence for and against and the cheapest test.
6. **Next safe action** - read-only checks first; any remediation is written as a proposal for a
   person to run.

Hand the leading hypothesis to the `verifier` agent before calling it the root cause.
