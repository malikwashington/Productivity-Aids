# workflow-runner -> AWS Step Functions (ASL)

`python workflow_runner.py export --workflow wf.json --target step-functions --out state-machine.asl.json`

**Generated, NOT executed.** A starting skeleton to review, not a deployable artefact.

| workflow-runner | ASL |
|---|---|
| cmd / python / llm | `Task` on `ecs:runTask.sync` (cluster, task definition, container are `<placeholders>`) |
| approval | `Task` on `sns:publish.waitForTaskToken`; resolve with `aws stepfunctions send-task-success` / `send-task-failure`. `TimeoutSeconds` = step timeout, and a timeout fails the state (rejected, never approved) |
| branch | `Choice` on `$.<id>.result`; the expression is in `Comment` and must be translated by hand |
| retry / timeout | `Retry` (BackoffRate 2) / `TimeoutSeconds` |
| on_fail stop / continue / goto | `Catch` -> `Failed` / next state / the goto state |

Limits: states are chained in topological order, so independent steps run sequentially (wrap them
in a `Parallel` by hand if needed). Templated arguments are not translated to JSONPath.
Deploy with your normal IaC after review: `aws stepfunctions create-state-machine --definition file://state-machine.asl.json ...`.
