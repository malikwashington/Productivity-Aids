---
name: run-tests
description: Run this project's test suite and report pass/fail counts from the real output. Use before claiming any change is done.
---

# run-tests

Run, from the project root:

```
{{test_commands}}
```

Then report:

- the exact command(s) run;
- pass / fail / error / skipped counts, copied from the output;
- for each failure: the test name, the assertion, and the first relevant line of the traceback.

Do not summarise a failing run as passing. Do not re-run until green and hide the earlier failure;
report flakiness as a finding.
