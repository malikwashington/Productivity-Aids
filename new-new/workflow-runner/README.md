# Workflow Runner

A JSON-defined, resumable state machine with approval gates and idempotent side effects.

**Technology:** Python 3.9+ (standard library only; SQLite for state). It uses the `../llm-client` sibling for `llm` steps if it is present.

## Why

Answers *"can I run this multi-step job, stop half way for a human sign-off, and pick up again
without any side effect running twice?"*

Most automation starts as a shell script, and the trouble starts on the second run. A step
half-failed, someone re-runs the whole thing, and the publish step runs twice. Or a deploy goes
out without anyone recording who said yes. This runner keeps three promises:

1. **Resume skips what is done.** Every step's status and output is in one SQLite file.
2. **A side effect never runs twice by accident.** `write` and `irreversible` steps get an
   idempotency key: `sha256(step id + idempotency_key template)` if you set one, otherwise
   `sha256(step id + run id + resolved inputs)`. An explicit key that has already succeeded in *any*
   run returns its recorded output instead of running again; a keyless step runs once per run.
   The effect is written as `started` before the step is dispatched and `done` after. If the process
   dies in between, `resume` marks the step `needs_review`, stops with exit 1 and prints
   `step <id>: side effect may have run; review then re-run with --force <id>`. It is never
   silently re-run and never silently skipped. A step that times out (python thread abandoned, or cmd killed) gets the same treatment, since it may have acted; it is not retried. A `needs_review` step stays that way across `resume` even if the step is not reached, and the run never ends `succeeded` while one exists. Check whether the effect happened, then
   `resume --run ID --force <id>` runs just that step (repeat `--force` for several). A force
   applies to that one resume of that one run and is dropped when the resume ends; a later run or
   a resume of another run never sees it. Forcing a `handler` step runs it even though its
   trigger (the `goto` of a failed step) did not fire in this resume.
3. **Irreversible means approved.** `validate` refuses a workflow in which an `effect: irreversible`
   step has no `approval` among its transitive `needs`. An approval is attributed (`--by`, `--note`),
   cannot come from the role that started the run, can be limited to named approver roles, and
   **times out to REJECTED, never to approved**.

The same definition exports to Step Functions, Airflow, Azure Data Factory or GitHub Actions
when the client already has an orchestrator. Prove the workflow locally on day one, then hand it over.

## Usage

```bash
python workflow_runner.py validate --workflow wf.json             # CI gate: exit 1 if invalid
python workflow_runner.py plan     --workflow wf.json --param env=staging
python workflow_runner.py graph    --workflow wf.json > wf.mmd    # Mermaid

python workflow_runner.py run      --workflow wf.json --param env=staging --by requester
#   ... PAUSED - waiting for approval; see .wfstate/approvals/<run>/
python workflow_runner.py approve  --run <run> --step sign_off --by release-approver --note "change 42 reviewed"
python workflow_runner.py resume   --workflow wf.json --run <run>
python workflow_runner.py status   --run <run>

python workflow_runner.py export   --workflow wf.json --target github-actions --out .github/workflows/release.yml
```

| Command | Does |
|---|---|
| `validate` | structure, types, cycles, unknown `needs`, templates that read steps outside `needs`, sandboxed branch expressions, irreversible-behind-approval. Prints `WARN` (exit stays 0) for a write step with no `idempotency_key` |
| `plan` | topological order, effect, idempotency key where it can be resolved statically, and the gating approval of each irreversible step |
| `run` / `resume` | execute; `resume` refuses if the workflow file changed since the run started (`--allow-changed` to override). `resume --force STEP` re-runs a step in `needs_review`, in that resume of that run only, a handler included although its trigger did not fire (exit 2 if the step is in any other state; `--force` with any command other than `resume` is exit 2) |
| `approve` / `reject` | resolve a pending approval with attribution; writes `<step>.decision.json` |
| `status` | all runs, or one run's steps with attempts, errors and who decided |
| `graph` | Mermaid: approvals as hexagons, branches as diamonds, irreversible steps red, `on_fail` goto dashed |
| `export` | a skeleton for `step-functions`, `airflow`, `azure-data-factory`, `github-actions`. These are **not executed**; see each folder's README |

### Inputs

Copy `workflow-runner.example.json`. Step fields:

| Field | Meaning |
|---|---|
| `id`, `type` | `cmd` (`argv` list, never a shell, optional `env`/`cwd`), `python` (`target: "module:function"`, `args`), `approval` (`message`, `show`, `approvers`, `timeout`, `forbid_self_approval`, default true), `llm` (`model`, `prompt`, `system`, `max_tokens`), `branch` (`expr`, `then`, `else`) |
| `needs` | step ids this waits for |
| `retry` | `{"max": 2, "backoff": 5}`: retries after the first attempt, exponential backoff in seconds |
| `timeout` | seconds per attempt; for an approval, the decision deadline |
| `effect` | `read`, `write` or `irreversible`. Default `write` for cmd/python, `read` otherwise. Only `write`/`irreversible` (or any step with an `idempotency_key`) are cached |
| `idempotency_key` | template whose rendered value, with the step id, forms the key, e.g. `publish-{{params.env}}-{{steps.build.output.json.artifact}}`. Cross-run: the same key in another run reuses the recorded output. Omit it and the key includes the run id, so each run executes the step again |
| `dedupes` | `true`: the destination deduplicates on the idempotency key the runner passes (env `WORKFLOW_IDEMPOTENCY_KEY` for `cmd`; keyword `idempotency_key` for `python`). Such a step keeps retrying after an ambiguous failure. Valid only on `cmd` and `python` steps: on any other type the runner passes no key, so `dedupes: true` there is a validation error. A `python` step with `dedupes: true` whose target does not declare an `idempotency_key` parameter is refused by `run`/`resume` (exit 2, naming the step), and every attempt checks again the callable it is about to call: if that one does not declare the key, it is not called and the attempt raises `NotApplied` |
| `on_fail` | `stop` (default), `continue` (dependents skipped, others carry on), `goto:<id>` (run that step and its descendants, then stop) |
| `handler` | `true`: the step only ever runs as a goto target (rollback, cleanup, alert) |

Templates: `{{params.x}}`, `{{steps.<id>.output.<path>}}`, `{{steps.<id>.status}}`, `{{run.id}}`.
An unknown name is an error. A string that is exactly one placeholder keeps the value's JSON type.
A `cmd` step whose stdout is JSON exposes it as `output.json`.

Branch expressions are a small sandbox parsed with `ast`: comparisons, `and`/`or`/`not`, `in`,
literals, and attribute/index access on `steps`, `params` and `run`. Calls, imports and other
names are refused at `validate` time.

`--state-dir` (default `.wfstate`) holds `state.db` and `approvals/`. `--client-config` builds an
llm client via `../llm-client` (`Client.from_config`). In code, pass any object with `.call(request)`
as `Runner(wf, state, client=...)`.

## Output

- `state.db` tables: `runs`, `steps` (status, attempts, idem_key, error), `outputs`, `approvals`
  (requested, deadline, decided_by, note, approvers) and `effects` (idempotency key -> recorded output).
- `approvals/<run>/<step>.request.json`: message, rendered `show` context, approvers, deadline,
  `"on_timeout": "REJECTED"`, the steps it gates, and the exact approve/reject commands.
  `<step>.decision.json` is written when it is resolved.
- Step statuses: `pending`, `running`, `succeeded`, `failed`, `skipped`, `waiting_approval`,
  `rejected`, `not_run`. Run statuses: `running`, `paused`, `succeeded`, `failed`, `rejected`.

Exit codes: 0 succeeded or paused (the status is printed), 1 failed / rejected / `validate` found
problems, 2 bad input or config.

## Notes

- **No daemon.** An approval timeout is evaluated whenever the run is touched (`run`, `resume`,
  `approve`). Schedule `resume` (cron, CI, or `webhook-intake`) if a run must time out on its own.
  A late `approve` after the deadline is recorded as a rejection.
- **Ambiguous write failures are not retried.** For a cached write/irreversible step, an exception
  that is not `NotApplied` (raise it from a python step to say nothing changed) and not a non-zero `cmd`
  exit, such as a lost reply after the call went out, leaves the effect `started` and the step
  `needs_review`; recover with `resume --force <step>`. Set `"dedupes": true` when the destination
  deduplicates on the key, to keep the retry.
- **The `dedupes` check is a preflight.** `run` and `resume` check every `python` step with
  `"dedupes": true` before any step runs, so nothing runs if the workflow is misconfigured. The
  costs: the target module of every such step is imported before any step runs, so its import side
  effects happen before approvals and earlier steps; an import failure stops the run (exit 2) even if
  that step is never reached; a module that an earlier step generates cannot be used with
  `dedupes`; and the check runs again on every resume.
- **Who gets the key.** Only a cached step (a `write`/`irreversible` effect, or a declared
  `idempotency_key`) gets one; an uncached read step never does. A `python` target gets the keyword
  `idempotency_key` only if the function actually called declares it by name (keyword-only or
  ordinary parameter). Its own signature is used, not the one behind a decorator's `__wrapped__`, and
  a bare `**kwargs` does not count, since it may forward the keyword to code that rejects it.
- **`cmd` return codes.** `0` is success. A positive code means the command reported failure: it is
  retried, then the step fails. A negative code (POSIX: killed by that signal) reported nothing, so
  it is ambiguous: a write step goes to `needs_review` with its effect kept `started`, and a read
  step fails. On any non-zero code stdout is not read. On exit 0, stdout and stderr must decode in
  the locale encoding (UTF-8 in practice). If they do not, the step fails and its output is not
  passed on; for a write step that is an ambiguous outcome (the command ran), so it goes to
  `needs_review`. `output.json` is set only when stdout parses as JSON.
- **Python step timeouts** abandon the worker thread (Python cannot kill a thread). Use a `cmd`
  step for work that must be hard-killed.
- Steps run sequentially in topological order. There is no parallelism; that is deliberate, for
  traceability.
- Cross-run deduplication needs an explicit `idempotency_key`; without one the key includes the run id.
  If an explicit-key side effect must run again, change the template (for example add `{{run.id}}`).
  Do not delete rows. A `started` effect row is evidence a step may have run; only `--force` replaces it.
- State written by an older version is upgraded in place: existing effect rows become `done`.
- One writer per state dir. SQLite is not a distributed lock.
- `contributes` is empty: the files contain `{{...}}` templates that project-forge would try to
  render. Copy the module folder into the project instead.
- `examples/release_steps.py` is the demo target used by the example workflow.
