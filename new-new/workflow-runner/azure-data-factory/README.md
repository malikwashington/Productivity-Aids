# workflow-runner -> Azure Data Factory pipeline

`python workflow_runner.py export --workflow wf.json --target azure-data-factory --out pipeline.json`

**Generated, NOT executed.** A pipeline JSON skeleton for review.

| workflow-runner | ADF activity |
|---|---|
| cmd / python | `Custom` (Batch linked service `<batch-linked-service>`) |
| llm | `WebActivity` to `https://<llm-gateway>.example.com/...` |
| approval | `WebHook` (an approval app calls back; the activity timeout = rejection) |
| branch | `IfCondition` with a TODO expression and empty branches |
| needs | `dependsOn` `Succeeded` (`Completed` when the upstream has `on_fail: continue`) |
| retry / timeout | `policy.retry`, `retryIntervalInSeconds` (min 30), `policy.timeout` |

Workflow `params` become pipeline parameters. Deploy after review with
`az datafactory pipeline create --factory-name <factory> --resource-group <rg> --name <name> --pipeline @pipeline.json`.
