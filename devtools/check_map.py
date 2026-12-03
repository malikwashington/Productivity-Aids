"""Check a requirement-to-test map: every test it cites must exist.

A map is a Markdown file of tables, one row per requirement: the requirement id in the
first column, what is asserted, and the tests that assert it as `file::Class::method`
(several in one cell are fine, e.g. separated by `<br>`). See templates/test-map.md.
A map whose tests were renamed, moved or never written still reads as full coverage;
this check is what keeps it honest.

A cited file is found, in order, through a legend line in the map (`` - `S` =
`tests/store/test_store.py` ``, which lets a table write `S::Class::method`), as a path
from the root, as a path from the map's folder, or as a file name that only one file
under the root has. The class and method are looked up in the file's source, without
importing it, so the check runs without the project's dependencies; a method inherited
from a base class in the same file counts.

Citations of non-Python tests (`render.test.mjs::suite::name`) are left alone.
Reported, each as `MAP:LINE: ...`:
- a test that does not resolve (no file, no class, no method, or an ambiguous name);
- a test cited twice in one row;
- a cited method or class defined twice in its file: Python keeps the last definition,
  so the first never runs, however green the suite looks;
- a map that cites no test at all (usually a format the parser did not recognise);
- with --unique-requirements, a requirement id that heads two rows of one table (off by
  default: a table keyed by something else, such as Front/Back/Crossing, repeats it).

    python3 devtools/check_map.py MAP.md [MAP.md ...] [--root DIR] [--unique-requirements]

The root defaults to the working directory. Exit 0 when every map is clean, 1 otherwise.
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

__all__ = ["TestRef", "Problem", "parse_map", "check_map", "main"]

REF = re.compile(r"(?<![\w./-])([\w./-]+?)::([A-Za-z_]\w*)::([A-Za-z_]\w*)")
LEGEND = re.compile(r"`([\w.-]+)`\s*=\s*`([^`]+\.py)`")
SEPARATOR = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


@dataclass(frozen=True)
class TestRef:
    file: str
    cls: str
    method: str
    line: int

    def __str__(self) -> str:
        return f"{self.file}::{self.cls}::{self.method}"


@dataclass(frozen=True)
class Row:
    requirement: str
    refs: tuple
    line: int
    table: int


@dataclass(frozen=True)
class Problem:
    map: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.map}:{self.line}: {self.message}"


def _cells(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", body)]


def parse_map(text: str) -> tuple[dict, list[Row]]:
    """The map's legend (alias -> file) and its table rows. A table is a `|` line
    followed by a separator line; its first line is the header and is not a row."""
    legend = dict(LEGEND.findall(text))
    lines = text.splitlines()
    rows, table, i = [], 0, 0
    while i < len(lines):
        if (lines[i].lstrip().startswith("|") and i + 1 < len(lines)
                and SEPARATOR.match(lines[i + 1].strip())):
            table += 1
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = _cells(lines[i])
                refs = tuple(TestRef(f, c, m, i + 1)
                             for cell in cells[1:] for f, c, m in REF.findall(cell)
                             if f.endswith(".py") or f in legend)
                rows.append(Row(cells[0].strip("` "), refs, i + 1, table))
                i += 1
        else:
            i += 1
    return legend, rows


class _Resolver:
    """Finds cited files and reads their classes, caching each file's parse."""

    def __init__(self, root: Path):
        self.root = root
        self._by_name: dict | None = None
        self._parsed: dict = {}

    def candidates(self, ref: TestRef, legend: dict, map_dir: Path) -> list[Path]:
        name = legend.get(ref.file, ref.file)
        for base in (self.root, map_dir):
            path = base / name
            if path.is_file():
                return [path]
        if "/" in name or not name.endswith(".py"):
            return []
        if self._by_name is None:
            self._by_name = {}
            for path in sorted(self.root.rglob("*.py")):
                if not any(part.startswith(".") for part in path.relative_to(self.root).parts):
                    self._by_name.setdefault(path.name, []).append(path)
        return self._by_name.get(name, [])

    def classes(self, path: Path) -> dict:
        """{class name: [ClassDef, ...]} for the module's top-level classes."""
        if path not in self._parsed:
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            except (SyntaxError, UnicodeDecodeError, OSError) as error:
                self._parsed[path] = error
            else:
                found: dict = {}
                for node in tree.body:
                    if isinstance(node, ast.ClassDef):
                        found.setdefault(node.name, []).append(node)
                self._parsed[path] = found
        return self._parsed[path]


def _methods(node: ast.ClassDef) -> dict:
    counts: dict = {}
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            counts[item.name] = counts.get(item.name, 0) + 1
    return counts


def _find_method(classes: dict, cls: str, method: str, seen=()) -> int:
    """How many times `method` is defined on `cls` or, failing that, on its first base
    class in the same file that defines it. 0 when not found."""
    if cls not in classes or cls in seen:
        return 0
    node = classes[cls][-1]
    count = _methods(node).get(method, 0)
    if count:
        return count
    for base in node.bases:
        if isinstance(base, ast.Name):
            count = _find_method(classes, base.id, method, (*seen, cls))
            if count:
                return count
    return 0


def _resolve(ref: TestRef, resolver: _Resolver, legend: dict, map_dir: Path) -> tuple[str | None, list[str]]:
    """(why it does not resolve, or None; warnings about duplicate definitions)."""
    paths = resolver.candidates(ref, legend, map_dir)
    if not paths:
        return f"no file {legend.get(ref.file, ref.file)}", []
    hits = []
    for path in paths:
        classes = resolver.classes(path)
        if isinstance(classes, Exception):
            if len(paths) == 1:
                return f"cannot parse {path}: {classes}", []
            continue
        count = _find_method(classes, ref.cls, ref.method)
        if count:
            hits.append((path, classes, count))
    if not hits:
        if len(paths) == 1:
            classes = resolver.classes(paths[0])
            if ref.cls not in classes:
                return f"no class {ref.cls} in {_rel(paths[0], resolver.root)}", []
            return f"no method {ref.method} on {ref.cls} in {_rel(paths[0], resolver.root)}", []
        return f"no {ref.cls}::{ref.method} in any of {len(paths)} files named {ref.file}", []
    if len(hits) > 1:
        return f"ambiguous: {ref.file} matches {', '.join(_rel(p, resolver.root) for p, _, _ in hits)}", []
    path, classes, count = hits[0]
    notes = []
    if len(classes[ref.cls]) > 1:
        notes.append(f"class {ref.cls} is defined {len(classes[ref.cls])} times in {_rel(path, resolver.root)}; "
                     f"only the last one runs")
    if count > 1:
        notes.append(f"{ref.cls}.{ref.method} is defined {count} times; only the last one runs")
    return None, notes


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def check_map(path, root=".", *, unique_requirements: bool = False) -> tuple[list[Problem], int]:
    """(problems, number of test citations) for one map file."""
    path, root = Path(path), Path(root).resolve()
    label = str(path)
    legend, rows = parse_map(path.read_text(encoding="utf-8"))
    resolver = _Resolver(root)
    problems: list[Problem] = []
    first_row: dict = {}
    total = 0
    for row in rows:
        key = (row.table, row.requirement)
        if unique_requirements and row.requirement and key in first_row:
            problems.append(Problem(label, row.line, f"duplicate requirement {row.requirement!r} "
                                                     f"(first at line {first_row[key]})"))
        first_row.setdefault(key, row.line)
        cited = set()
        for ref in row.refs:
            total += 1
            text = str(ref)
            if text in cited:
                problems.append(Problem(label, row.line, f"duplicate test {text} in one row"))
                continue
            cited.add(text)
            reason, notes = _resolve(ref, resolver, legend, path.parent)
            if reason:
                problems.append(Problem(label, row.line, f"unresolved {text}: {reason}"))
            problems.extend(Problem(label, row.line, f"{text}: {note}") for note in notes)
    if total == 0:
        problems.append(Problem(label, 1, "no test cited (expected `file::Class::method` in a table)"))
    return problems, total


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("maps", nargs="+", type=Path)
    parser.add_argument("--root", type=Path, default=Path("."),
                        help="folder test paths are relative to (default: the working directory)")
    parser.add_argument("--unique-requirements", action="store_true",
                        help="also fail when a requirement id heads two rows of one table")
    args = parser.parse_args(argv)
    failed = False
    for map_path in args.maps:
        if not map_path.is_file():
            print(f"{map_path}: no such file", file=sys.stderr)
            failed = True
            continue
        problems, total = check_map(map_path, args.root, unique_requirements=args.unique_requirements)
        for problem in problems:
            print(problem)
        print(f"{map_path}: {total} test citations, {len(problems)} problems", file=sys.stderr)
        failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
