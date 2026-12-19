# workflow-runner -> GitHub Actions (workflow_dispatch)

`python workflow_runner.py export --workflow wf.json --target github-actions --out .github/workflows/<name>.yml`

**Generated, NOT executed.** One job per step; `needs:` mirrors the graph.

- **Approvals** become a job bound to an environment named `approval-<step>`. Configure *required
  reviewers* on that environment in the repository settings; the wait is the approval, the
  reviewer is recorded by GitHub, and an environment wait timeout is a rejection.
- **Branch** jobs set an output `take` (TODO: translate the expression); then/else jobs carry
  `if: needs.<branch>.outputs.take == 'then'|'else'`.
- Workflow `params` become `workflow_dispatch` inputs and reach commands only through `env:`
  (`P_<NAME>`), never by interpolating `${{ }}` into a script.
- Only `actions/checkout`, pinned to a full SHA with a `# vX` comment. `permissions: contents: read`,
  `timeout-minutes` on every job.
- `retry` has no native equivalent; `on_fail: continue` becomes `continue-on-error: true`.
