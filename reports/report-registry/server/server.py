"""report-registry: Claude Desktop extension (MCP server) for the reports listed in reports.json, run on Databricks.

Tools: list_reports, describe_report, run_report, export_report. Configuration (environment, or the extension's
user_config in ../manifest.json):
  REPORTS_HOST          Databricks workspace URL (or DATABRICKS_HOST)
  REPORTS_WAREHOUSE_ID  SQL warehouse that runs the queries
  REPORTS_OUTPUT        catalog.schema of the report objects (default: the registry's output_catalog.output_schema)
  REPORTS_EXPORT_DIR    export folder (default ~/Documents/Reports)
  REPORTS_AUTH          'external-browser' (default) or 'profile:<databricks-cli-profile>'
  REPORTS_REGISTRY      registry JSON (default server/reports.json; start from reports.example.json)
  REPORTS_QUERY_TIMEOUT seconds before a running query is cancelled (default 600)

The registry is read on the first tool call, not at start-up, so a missing or invalid reports.json comes back
to Claude as a tool error that says how to fix it, instead of stopping the server.

Registry: {"output_catalog", "output_schema", "output_prefix", "access_contact",
           "reports": [{"id", "name", "output", "source_views", "notes", "status", "runnable", "columns",
                        "parameters", "approved_filters", "missing_columns", "template"?}]}
Each report is a view or table <output_catalog>.<output_schema>.<output_prefix><output>; adding a report is a
registry change, not a code change.

Package as a Claude Desktop extension from this folder's parent: `npx @anthropic-ai/mcpb pack` (exclude
__pycache__ and cli.py). Run locally: `python server/bootstrap.py`.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from report_core import ReportError, ReportRegistry

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
LOCAL_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
INSTRUCTIONS = """You help users get the reports listed in this extension's registry. The data is in Databricks and every
query runs under the user's own Databricks sign-in; the first query opens a browser to sign in.

How to work:
1. Find the report with list_reports (search by part of its name or by id). If several match, ask which one.
2. Before filtering, call describe_report to get the exact column names, their definitions and lineage.
3. Use run_report to show results (up to 1000 rows). Filters: {column: value}, {column: [v1, v2]},
   {column: {"from": a, "to": b}}, {column: {"contains": "text"}}, {column: null}.
   Some reports take parameters (describe_report does not list them; a refusal names them): pass them as `params`.
4. When the user wants the whole report or a file, use export_report (Excel by default, CSV on request) and give
   them the file path.

Rules:
- Every request is checked against the report's contract before any query runs. It is refused when the report is
  blocked or not runnable, has no contract fields, when a filter column is not approved, when an operator is not
  allowed for it, when a value is outside its approved list or the wrong type, or when a column is not one the report
  returns. Pass the refusal text on as it is; do not retry with another column or value to get around it.
- run_report returns `basis`: certified, governed (the report is still a draft) or "ad hoc: variant of <id>" (fewer
  columns than the report declares). Always say which when you show numbers.
- Say which report and filters the numbers come from. If truncated is true, say that only the first rows are shown
  and offer an export.
- Read each report's notes: some reports are drafts or have inferred filters; say so when you show them.
- Never invent columns or values; if a column is not in describe_report, say so.
- If a tool returns an error about access, pass on the error text: it names who grants access.
"""

_svc: ReportRegistry | None = None
mcp = FastMCP('report-registry', instructions=INSTRUCTIONS)


def registry() -> ReportRegistry:
    """The registry, loaded on first use; a failed load is retried on the next call."""
    global _svc
    if _svc is None:
        _svc = ReportRegistry()
    return _svc


def _safe(fn):
    try:
        return fn()
    except ReportError as e:
        return {'error': str(e)}


@mcp.tool(annotations=READ_ONLY)
async def list_reports(search: Optional[str] = None) -> dict:
    """List the registered reports: id, name, the Databricks object that holds it, the source views and notes.
    search: part of a report name or id, e.g. 'Sales' or 'RPT-001'."""
    def go():
        reports = registry().list_reports(search)
        return {'count': len(reports), 'reports': reports}
    return _safe(go)


@mcp.tool(annotations=READ_ONLY)
async def describe_report(report: str) -> dict:
    """Columns of one report with their business definitions and lineage, read from Databricks. report: id, name
    or object name. Call this before filtering, to use the exact column names."""
    return await anyio.to_thread.run_sync(lambda: _safe(lambda: registry().describe_report(report)))


@mcp.tool(annotations=READ_ONLY)
async def run_report(report: str, filters: Optional[dict[str, Any]] = None, columns: Optional[list[str]] = None,
                     limit: int = 200, params: Optional[dict[str, Any]] = None) -> dict:
    """Run one report on Databricks as the signed-in user and return up to `limit` rows (max 1000).
    filters: {column: value} for equality, {column: [v1, v2]} for a list, {column: {'from': a, 'to': b}} for a
    range, {column: {'contains': 'text'}} for text search, {column: null} for empty values.
    columns: optional subset of columns. params: {name: value} for the report's own parameters.
    The request is refused, with the reason, when it is outside the report's contract.
    For the full result use export_report."""
    def go():
        r = registry().run_report(report, filters, columns, limit, params)
        return {'report': r.report, 'columns': r.columns, 'rows': r.rows, 'rows_returned': len(r.rows),
                'total_rows': r.total_rows if r.total_rows is not None else f'more than {len(r.rows)}',
                'truncated': r.truncated, 'basis': r.basis, 'sql': r.sql}
    return await anyio.to_thread.run_sync(lambda: _safe(go))


@mcp.tool(annotations=LOCAL_WRITE)
async def export_report(report: str, filters: Optional[dict[str, Any]] = None, columns: Optional[list[str]] = None,
                        format: Literal['xlsx', 'csv'] = 'xlsx', params: Optional[dict[str, Any]] = None) -> dict:
    """Export the FULL result of one report (same filters and params as run_report, same refusals) to Excel or CSV in the user's
    export folder and return the file path, row and column counts."""
    return await anyio.to_thread.run_sync(
        lambda: _safe(lambda: registry().export_report(report, filters, columns, format, params)))


def main():
    mcp.run()


if __name__ == '__main__':
    main()
