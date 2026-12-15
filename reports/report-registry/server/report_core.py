"""Report registry core: list, describe, run and export registered reports from Databricks, as the signed-in user.

Shared by the Claude Desktop extension (server.py) and the command line (../cli.py).
Reports are objects <output_catalog>.<output_schema>.<output_prefix><output>; the registry (reports.json) is
the list of record. Filters are passed as statement parameters, never pasted into SQL.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
MAX_ROWS_INLINE = 1000          # rows returned to Claude by run_report
MAX_ROWS_EXPORT = 1_000_000     # safety cap for export_report
POLL_SECONDS = 3
INT_TYPES = {'BYTE', 'SHORT', 'INT', 'LONG'}
FLOAT_TYPES = {'FLOAT', 'DOUBLE'}


class ReportError(Exception):
    """A user-facing error (bad report name, bad filter, no access)."""


def _seconds(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


@dataclass
class Settings:
    host: str = os.environ.get('REPORTS_HOST') or os.environ.get('DATABRICKS_HOST', '')
    warehouse_id: str = os.environ.get('REPORTS_WAREHOUSE_ID', '')
    output: str = os.environ.get('REPORTS_OUTPUT', '')            # catalog.schema; default from the registry
    export_dir: str = os.environ.get('REPORTS_EXPORT_DIR') or str(Path.home() / 'Documents' / 'Reports')
    auth: str = os.environ.get('REPORTS_AUTH', 'external-browser')  # 'external-browser' or 'profile:<name>'
    registry: str = os.environ.get('REPORTS_REGISTRY') or str(HERE / 'reports.json')
    # a statement still running after this many seconds is cancelled on the warehouse
    query_timeout: float = _seconds('REPORTS_QUERY_TIMEOUT', 600)


@dataclass
class Result:
    report: str
    columns: list[str]
    rows: list[list[Any]]
    total_rows: int | None
    truncated: bool
    sql: str
    extra: dict = field(default_factory=dict)


class ReportRegistry:
    def __init__(self, settings: Settings | None = None, client=None):
        self.s = settings or Settings()
        if not Path(self.s.registry).is_file():
            raise ReportError(f"Registry not found: {self.s.registry}. Copy reports.example.json to reports.json "
                              "or set REPORTS_REGISTRY.")
        try:
            with open(self.s.registry, encoding='utf-8') as f:
                self.reg = json.load(f)
            self.output = self.s.output or f"{self.reg['output_catalog']}.{self.reg['output_schema']}"
        except (ValueError, KeyError, TypeError) as e:
            raise ReportError(f"Registry {self.s.registry} is not valid: {e!r}. Start from reports.example.json.")
        self._w = client

    def _obj(self, r: dict) -> str:
        return f"{self.output}.{self.reg.get('output_prefix', '')}{r['output']}"

    # ---------------------------------------------------------------- registry
    def _find(self, report: str) -> dict:
        key = (report or '').strip().lower()
        for r in self.reg['reports']:
            if key in (r['id'].lower(), r['name'].lower(), r['output'].lower()):
                return r
        hits = [r for r in self.reg['reports'] if key and key in r['name'].lower()]
        if len(hits) == 1:
            return hits[0]
        names = ', '.join(f"{r['id']} {r['name']}" for r in (hits or self.reg['reports'])[:10])
        raise ReportError(f"Unknown or ambiguous report '{report}'. {'Matches' if hits else 'Examples'}: {names}")

    def list_reports(self, search: str | None = None) -> list[dict]:
        out = []
        for r in self.reg['reports']:
            if search and search.lower() not in (r['name'] + ' ' + r['id'] + ' ' + r['output']).lower():
                continue
            out.append(dict(id=r['id'], name=r['name'], object=f"{self._obj(r)}",
                            source_views=r['source_views'], notes=r['notes']))
        return out

    # ---------------------------------------------------------------- Databricks
    @staticmethod
    def _cli_on_path():
        """Profile auth asks the Databricks CLI for tokens; winget installs it outside PATH until a new shell."""
        import glob
        import shutil
        if shutil.which('databricks'):
            return
        base = os.environ.get('LOCALAPPDATA', '')
        for exe in glob.glob(os.path.join(base, 'Microsoft', 'WinGet', 'Packages', 'Databricks.DatabricksCLI_*', 'databricks.exe')):
            os.environ['PATH'] = os.path.dirname(exe) + os.pathsep + os.environ.get('PATH', '')
            return

    def _client(self):
        if self._w is None:
            from databricks.sdk import WorkspaceClient
            if not self.s.warehouse_id:
                raise ReportError('Set REPORTS_WAREHOUSE_ID to the Databricks SQL warehouse that runs the reports.')
            if self.s.auth.startswith('profile:'):
                self._cli_on_path()
                self._w = WorkspaceClient(profile=self.s.auth.split(':', 1)[1])
            else:
                if not self.s.host:
                    raise ReportError('Set REPORTS_HOST (or DATABRICKS_HOST) to the Databricks workspace URL.')
                self._w = WorkspaceClient(host=self.s.host, auth_type='external-browser')
        return self._w

    @staticmethod
    def _param(v: Any) -> str | None:
        """Parameter text as Spark writes the value with CAST(... AS STRING): booleans are lower case."""
        if v is None:
            return None
        if isinstance(v, bool):
            return 'true' if v else 'false'
        return str(v)

    def _execute(self, sql: str, params: list[tuple[str, Any]], row_cap: int
                 ) -> tuple[list[str], list[list[Any]], int, list[str]]:
        """(column names, rows as strings, total, column type names such as INT, DECIMAL, STRING)."""
        from databricks.sdk.service.sql import (Disposition, Format, StatementParameterListItem, StatementState)
        w = self._client()
        sx = w.statement_execution
        plist = [StatementParameterListItem(name=n, value=self._param(v)) for n, v in params]
        deadline = time.monotonic() + self.s.query_timeout
        try:
            resp = sx.execute_statement(statement=sql, warehouse_id=self.s.warehouse_id, parameters=plist or None,
                                        disposition=Disposition.INLINE, format=Format.JSON_ARRAY,
                                        wait_timeout='50s', row_limit=row_cap + 1)
        except Exception as e:  # noqa: BLE001 - surface a readable message
            raise self._readable(e)
        while resp.status and resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
            if time.monotonic() >= deadline:
                try:
                    sx.cancel_execution(resp.statement_id)
                except Exception:  # noqa: BLE001 - the timeout is the error to report
                    pass
                raise ReportError(f'The query was still running after {self.s.query_timeout:g} seconds and was '
                                  'cancelled. Add filters to read less data, or try again when the warehouse is less busy.')
            time.sleep(POLL_SECONDS)
            resp = sx.get_statement(resp.statement_id)
        if resp.status.state != StatementState.SUCCEEDED:
            msg = resp.status.error.message if resp.status and resp.status.error else str(resp.status.state)
            raise self._readable(Exception(msg))
        cols = [c.name for c in resp.manifest.schema.columns]
        types = [str(getattr(c.type_name, 'value', c.type_name) or '').upper() for c in resp.manifest.schema.columns]
        rows = list(resp.result.data_array or []) if resp.result else []
        chunk = resp.result.next_chunk_index if resp.result else None
        while chunk is not None and len(rows) <= row_cap:
            part = sx.get_statement_result_chunk_n(resp.statement_id, chunk)
            rows.extend(part.data_array or [])
            chunk = part.next_chunk_index
        total = resp.manifest.total_row_count or len(rows)
        return cols, rows, total, types

    def _readable(self, e: Exception) -> ReportError:
        m = str(e)
        if 'INSUFFICIENT_PERMISSIONS' in m or 'PERMISSION_DENIED' in m or 'does not have' in m:
            return ReportError('You do not have access to this report or its data. Ask '
                               f"{self.reg.get('access_contact') or 'the report owner'} for SELECT on {self.output}. "
                               'Detail: ' + m[:300])
        if 'TABLE_OR_VIEW_NOT_FOUND' in m:
            return ReportError('The report object does not exist in Databricks yet. Detail: ' + m[:300])
        return ReportError(m[:600])

    # ---------------------------------------------------------------- SQL building
    @staticmethod
    def _col(c: str) -> str:
        if not IDENT.match(c or ''):
            raise ReportError(f"Invalid column name '{c}': use the column names returned by describe_report.")
        return f'`{c}`'

    def _where(self, filters: dict[str, Any] | None) -> tuple[str, list[tuple[str, Any]]]:
        """{'col': value | [values] | {'from': a, 'to': b} | {'contains': text} | None (= IS NULL)} -> SQL + params."""
        parts, params = [], []
        for i, (col, cond) in enumerate((filters or {}).items()):
            c = self._col(col)
            p = f'p{i}'
            if cond is None:
                parts.append(f'{c} IS NULL')
            elif isinstance(cond, list):
                if not cond:
                    raise ReportError(f"Filter on {col}: empty list.")
                names = [f'{p}_{j}' for j in range(len(cond))]
                parts.append(f"CAST({c} AS STRING) IN ({', '.join(':' + n for n in names)})")
                params += list(zip(names, cond))
            elif isinstance(cond, dict):
                if 'contains' in cond:
                    parts.append(f"lower(CAST({c} AS STRING)) LIKE concat('%', lower(:{p}), '%')")
                    params.append((p, cond['contains']))
                if 'from' in cond:
                    parts.append(f'{c} >= :{p}_from'); params.append((f'{p}_from', cond['from']))
                if 'to' in cond:
                    parts.append(f'{c} <= :{p}_to'); params.append((f'{p}_to', cond['to']))
                if not ({'contains', 'from', 'to'} & cond.keys()):
                    raise ReportError(f"Filter on {col}: use a value, a list, {{'from','to'}} or {{'contains'}}.")
            else:
                parts.append(f'CAST({c} AS STRING) = :{p}')
                params.append((p, cond))
        return (' WHERE ' + ' AND '.join(parts)) if parts else '', params

    def _select(self, r: dict, filters, columns) -> tuple[str, list]:
        cols = ', '.join(self._col(c) for c in columns) if columns else '*'
        where, params = self._where(filters)
        return f"SELECT {cols} FROM {self._obj(r)}{where}", params

    # ---------------------------------------------------------------- tools
    def describe_report(self, report: str) -> dict:
        r = self._find(report)
        cols, rows, _, _ = self._execute(f"DESCRIBE TABLE {self._obj(r)}", [], 2000)
        fields = [dict(column=x[0], type=x[1], comment=(x[2] if len(x) > 2 else None)) for x in rows
                  if x and x[0] and not str(x[0]).startswith('#')]
        return dict(id=r['id'], name=r['name'], object=f"{self._obj(r)}", source_views=r['source_views'],
                    notes=r['notes'], columns=fields)

    def run_report(self, report: str, filters: dict | None = None, columns: list[str] | None = None,
                   limit: int = 200) -> Result:
        r = self._find(report)
        limit = max(1, min(int(limit or 200), MAX_ROWS_INLINE))
        sql, params = self._select(r, filters, columns)
        cols, rows, _, _ = self._execute(sql, params, limit)
        truncated = len(rows) > limit
        # with a row limit the warehouse cannot report the full count: total is known only when not truncated
        return Result(r['name'], cols, rows[:limit], None if truncated else len(rows), truncated, sql)

    def export_report(self, report: str, filters: dict | None = None, columns: list[str] | None = None,
                      fmt: str = 'xlsx') -> dict:
        r = self._find(report)
        fmt = (fmt or 'xlsx').lower()
        if fmt not in ('xlsx', 'csv'):
            raise ReportError("format must be 'xlsx' or 'csv'")
        sql, params = self._select(r, filters, columns)
        cols, rows, _, types = self._execute(sql, params, MAX_ROWS_EXPORT)
        total = len(rows)
        if total > MAX_ROWS_EXPORT:
            raise ReportError(f'More than {MAX_ROWS_EXPORT:,} rows: add filters to export a smaller part of the report.')
        Path(self.s.export_dir).mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S')
        path = self._new_file(Path(self.s.export_dir), f"{r['output']}_{stamp}", fmt)
        if fmt == 'csv':
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                wr = csv.writer(f); wr.writerow(cols); wr.writerows(rows)
        else:
            import openpyxl
            from openpyxl.styles import Font
            wb = openpyxl.Workbook(write_only=False)
            ws = wb.active; ws.title = r['id']
            ws.append(cols)
            for c in ws[1]:
                c.font = Font(bold=True)
            for row in rows:
                ws.append([_typed(v, t) for v, t in zip(row, types)] if types else row)
            ws.freeze_panes = 'A2'
            info = wb.create_sheet('About')
            for k, v in (('Report', r['name']), ('Report ID', r['id']), ('Source object', f"{self._obj(r)}"),
                         ('Filters', json.dumps(filters or {})), ('Rows', len(rows)),
                         ('Exported', dt.datetime.now().isoformat(timespec='seconds')), ('Notes', r['notes'])):
                info.append([k, v])
            wb.save(path)
        return dict(report=r['name'], path=str(path), rows=len(rows), columns=len(cols),
                    complete=len(rows) >= total, sql=sql)

    @staticmethod
    def _new_file(folder: Path, stem: str, ext: str) -> Path:
        """Claim a file name no other export has used: two exports in the same second get _2, _3, ..."""
        n = 1
        while True:
            path = folder / (f"{stem}.{ext}" if n == 1 else f"{stem}_{n}.{ext}")
            try:
                open(path, 'x').close()
                return path
            except FileExistsError:
                n += 1


def _typed(v: Any, type_name: str) -> Any:
    """A JSON_ARRAY value (always a string) as the number its column type says it is, for Excel."""
    if v is None or not isinstance(v, str):
        return v
    try:
        if type_name in INT_TYPES:
            return int(v)
        if type_name in FLOAT_TYPES:
            f = float(v)
            return f if f == f and f not in (float('inf'), float('-inf')) else v   # NaN / Infinity stay text
        if type_name == 'DECIMAL':
            return Decimal(v)
    except (ValueError, InvalidOperation):
        pass
    return v
