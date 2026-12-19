"""Example python-step targets for workflow-runner.example.json (demo only)."""


def summarize(rows: int, threshold: int = 0) -> dict:
    return {"rows": int(rows), "ok": int(rows) > int(threshold)}
