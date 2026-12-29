"""Report registry core: list, describe, run and export registered reports from Databricks, as the signed-in user.

Shared by the Claude Desktop extension (server.py) and the command line (../cli.py).
Reports are objects <output_catalog>.<output_schema>.<output_prefix><output>; the registry (reports.json) is
the list of record. Filters are passed as statement parameters, never pasted into SQL.
"""
from __future__ import annotations

import csv
import datetime as dt
import importlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:      # the contract and template files sit beside this one
    sys.path.insert(0, str(HERE))
report_contract = importlib.import_module('report_contract')
param_template = importlib.import_module('param_template')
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
    basis: str = ''      # report_contract's label: certified, governed, or ad hoc: variant of <id>


def _returned_type(column) -> str:
    """The type the driver gave for a result column, upper-cased: type_name, else type_text, else "" (no
    type returned, which the check accepts). A column object without either attribute is not an error."""
    name = getattr(column, 'type_name', None)
    name = getattr(name, 'value', name)
    return str(name or getattr(column, 'type_text', None) or '').upper()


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
        types = [_returned_type(c) for c in resp.manifest.schema.columns]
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

    @staticmethod
    def _declared_col(c: str) -> str:
        """A column the contract declares, quoted for the projection: a declared warehouse name may hold spaces."""
        return '`' + c.replace('`', '``') + '`'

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

    @staticmethod
    def _triples(filters: dict | None) -> list[tuple[str, str, Any]]:
        """The registry's filter shape as report_contract's (column, operator, value) triples."""
        out = []
        for col, cond in (filters or {}).items():
            if cond is None:
                out.append((col, 'IS NULL', None))
            elif isinstance(cond, list):
                out.append((col, 'IN', cond))
            elif isinstance(cond, dict):
                if 'contains' in cond:
                    out.append((col, 'LIKE', cond['contains']))
                if 'from' in cond:
                    out.append((col, '>=', cond['from']))
                if 'to' in cond:
                    out.append((col, '<=', cond['to']))
            else:
                out.append((col, '=', cond))
        return out

    @staticmethod
    def _by_column(r: dict, filters: dict | None) -> dict | None:
        """Filter keys may be a column or a filter_id; the SQL and the contract must name the same column."""
        if not filters:
            return filters
        rpt = report_contract.Report(r)
        out: dict = {}
        for key, cond in filters.items():
            flt = rpt.filter_for(str(key))
            col = str(flt.get('column')) if flt else key
            if col in out:
                raise ReportError(f"Filter on {col} is given twice (by column and by filter_id).")
            out[col] = cond
        return out

    def _admit(self, r: dict, filters: dict | None, columns: list | None, params: dict | None):
        """The one entry point every run goes through: nothing reads columns, parameters, approved_filters or
        template of the raw definition before this has checked its shape. The contract decides before any SQL
        exists: a refusal is a ReportError, a pass is (Binding, filters keyed by column)."""
        missing = [k for k in ('status', 'columns') if not r.get(k)]
        if missing:
            raise ReportError(
                f"Report {r['id']} has no contract fields ({', '.join(missing)}), so it cannot be run. "
                "Each report in reports.json needs status, runnable, columns, parameters, approved_filters and "
                "missing_columns; see reports.example.json.")
        # The contract cannot read a malformed definition, so everything below works on a copy holding only the
        # readable entries: its own refusals (blocked, not runnable, status) come first, then the shape is refused.
        problem, shown = self._shape(r)
        try:
            filters = self._by_column(shown, filters)
            binding = report_contract.Report(shown).resolve(params=params, filters=self._triples(filters),
                                                            columns=columns)
        except report_contract.ContractError as e:
            raise ReportError(f"{e} ({problem})" if problem else str(e))
        if problem:
            raise ReportError(problem)
        if not binding.columns:
            raise ReportError(f"Report {r['id']} resolves to no columns, so it cannot be run.")
        return binding, filters

    @staticmethod
    def _shape(r: dict) -> tuple[str | None, dict]:
        """(first shape problem or None, a copy of the report holding only list fields of object entries).
        The declaration is the evidence for the result check, so it must be unambiguous: a column name
        declared twice (exactly equal; names differing only by case are two columns, looked up by exact
        name) is refused."""
        problem, clean, seen = None, {}, set()
        for field_ in ('columns', 'parameters', 'approved_filters'):
            value = r.get(field_)
            if value is None and field_ != 'columns':
                continue
            if field_ == 'parameters' and value == {}:      # an empty collection of named parameters: nothing to bind
                continue
            if not isinstance(value, list):
                problem = problem or f"Report {r['id']}: {field_} is not a list"
                clean[field_] = []
                continue
            kept = []
            for i, entry in enumerate(value):
                if not isinstance(entry, dict):
                    problem = problem or f"Report {r['id']}: {field_}[{i}] is not an object"
                elif field_ == 'columns' and not (isinstance(entry.get('name'), str) and entry['name']):
                    problem = problem or f"Report {r['id']}: columns[{i}].name is not a non-empty string"
                elif field_ == 'columns' and entry['name'] in seen:
                    problem = problem or f"Report {r['id']}: columns[{i}].name {entry['name']!r} is declared twice"
                else:
                    if field_ == 'columns':
                        seen.add(entry['name'])
                    kept.append(entry)
            clean[field_] = kept
        if r.get('template') is not None and not isinstance(r['template'], str):
            problem = problem or f"Report {r['id']}: template is not a string"
            clean['template'] = None
        return problem, dict(r, **clean)

    def _template(self, r: dict) -> str:
        path = Path(self.s.registry).parent / r['template']
        try:
            return path.read_text(encoding='utf-8')
        except OSError as e:
            raise ReportError(f"Report {r['id']}: template {r['template']} could not be read ({e.strerror or e}).")

    def _select(self, r: dict, filters, columns, binding) -> tuple[str, list]:
        cols = ', '.join(self._declared_col(c) for c in columns)
        where, params = self._where(filters)
        conds = []
        if r.get('template'):
            try:
                out = param_template.render(self._template(r), binding.named, mode='named')
            except param_template.TemplateError as e:
                raise ReportError(f"Report {r['id']}: {e}")
            source = f"({out.sql}) q"
            bound = list(out.bound.items())
        else:
            source = self._obj(r)
            bound = [(name, value) for name, (_col, value) in binding.parameters.items()]
        for n, _v in bound:
            if not IDENT.match(n):
                raise ReportError(f"Report {r['id']}: parameter name '{n}' is not an identifier.")
        clash = sorted({n for n, _v in bound} & {n for n, _v in params})
        if clash:
            raise ReportError(f"Report {r['id']}: parameter name(s) {', '.join(clash)} collide with filter bind "
                              "names (p0, p1_from, ...); rename the parameter.")
        if not r.get('template'):
            conds = [f"{self._col(col)} = :{name}" for name, (col, _v) in binding.parameters.items()]
            if conds:
                where = (where + ' AND ' if where else ' WHERE ') + ' AND '.join(conds)
        return f"SELECT {cols} FROM {source}{where}", bound + params

    def _check_returned(self, r: dict, binding, cols: list[str], types: list | None, rows=()) -> None:
        """Refuse a result whose shape differs from the contract: names, order, and declared types."""
        want = list(binding.columns)
        shown = [c if isinstance(c, str) and c else f"column {i} has no name" for i, c in enumerate(cols, 1)]
        if shown != list(cols):
            self._changed_view(r, binding, shown, want)
        if [c.lower() for c in cols] != [c.lower() for c in want]:
            self._changed_view(r, binding, cols, want)
        for row in rows:
            if not isinstance(row, (list, tuple)):
                self._changed_view(r, binding, [f"a row that is a {type(row).__name__}, not a list of values"], want)
            if len(row) != len(want):
                self._changed_view(r, binding, [f"a row of {len(row)} values"], [f"{len(want)} columns"])
        # _admit has already refused a definition whose columns are not a list of objects
        declared = [c for c in r.get('columns') or [] if c.get('name')]
        if [str(c['name']) for c in declared] != want:      # a picked subset: look each up by its exact name
            by_name = {str(c['name']): c for c in declared}
            declared = [by_name[n] for n in want]
        for name, col, got in zip(want, declared, types or []):
            decl = col.get('type')
            if decl and got and not report_contract.same_type(got, decl):
                self._changed_view(r, binding, [f"{name} {got}"], [f"{name} {decl}"])

    @staticmethod
    def _changed_view(r: dict, binding, got: list[str], want: list[str]):
        raise ReportError(f"Report {r['id']}: the warehouse returned {', '.join(got)}, the contract declares "
                          f"{', '.join(want)}; the view has changed — refusing to label this result {binding.basis}.")

    # ---------------------------------------------------------------- tools
    def describe_report(self, report: str) -> dict:
        r = self._find(report)
        cols, rows, _, _ = self._execute(f"DESCRIBE TABLE {self._obj(r)}", [], 2000)
        fields = [dict(column=x[0], type=x[1], comment=(x[2] if len(x) > 2 else None)) for x in rows
                  if x and x[0] and not str(x[0]).startswith('#')]
        return dict(id=r['id'], name=r['name'], object=f"{self._obj(r)}", source_views=r['source_views'],
                    notes=r['notes'], columns=fields)

    def run_report(self, report: str, filters: dict | None = None, columns: list[str] | None = None,
                   limit: int = 200, params: dict | None = None) -> Result:
        r = self._find(report)
        limit = max(1, min(int(limit or 200), MAX_ROWS_INLINE))
        binding, filters = self._admit(r, filters, columns, params)
        sql, bound = self._select(r, filters, binding.columns, binding)
        cols, rows, _, types = self._execute(sql, bound, limit)
        self._check_returned(r, binding, cols, types, rows)
        truncated = len(rows) > limit
        # with a row limit the warehouse cannot report the full count: total is known only when not truncated
        return Result(r['name'], cols, rows[:limit], None if truncated else len(rows), truncated, sql,
                      basis=binding.basis)

    def export_report(self, report: str, filters: dict | None = None, columns: list[str] | None = None,
                      fmt: str = 'xlsx', params: dict | None = None) -> dict:
        r = self._find(report)
        fmt = (fmt or 'xlsx').lower()
        if fmt not in ('xlsx', 'csv'):
            raise ReportError("format must be 'xlsx' or 'csv'")
        binding, filters = self._admit(r, filters, columns, params)
        sql, bound = self._select(r, filters, binding.columns, binding)
        cols, rows, _, types = self._execute(sql, bound, MAX_ROWS_EXPORT)
        self._check_returned(r, binding, cols, types, rows)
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
                         ('Filters', json.dumps(filters or {})), ('Parameters', json.dumps(params or {})),
                         ('Basis', binding.basis), ('Rows', len(rows)),
                         ('Exported', dt.datetime.now().isoformat(timespec='seconds')), ('Notes', r['notes'])):
                info.append([k, v])
            wb.save(path)
        return dict(report=r['name'], path=str(path), rows=len(rows), columns=len(cols),
                    complete=len(rows) >= total, sql=sql, basis=binding.basis)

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
