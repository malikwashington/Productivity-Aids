"""_template.py - the strict, standard-library template engine behind forge.py.

Answers "can I render a project template with no Jinja, no surprises, and no silent blanks?".

Syntax:
    {{var}}                      a value; dotted paths reach into objects ({{this.name}})
    {{var|kebab|upper}}          filters, applied left to right: lower upper kebab snake
    {{#if var}}..{{else}}..{{/if}}   truthy test; "", "false", "0", "no", [], {} and null are false
    {{#each list}}..{{/each}}    repeat; inside: {{this}}, {{@index}}, {{@first}}, {{@last}}, and the
                                 keys of an object item directly ({{name}} for {"name": ...})
Never touched:
    ${{ ... }}                   GitHub Actions / Azure DevOps expressions (the "$" exempts them)
    {{ anything-not-a-tag }}     JSON such as {{}} or {{"a": 1}} is literal text

Strict: an unknown variable, an unknown filter or an unbalanced block raises TemplateError listing
EVERY problem in the template, so a caller can refuse to write anything (exit 2).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

TAG = re.compile(
    r"(?<!\$)\{\{\s*(?:(?P<open>#)(?P<block>if|each)\s+(?P<arg>[A-Za-z_@][\w.@-]*)"
    r"|(?P<close>/)(?P<cblock>if|each)|(?P<else>else)"
    r"|(?P<var>[A-Za-z_@][\w.@-]*)(?P<filters>(?:\s*\|\s*[A-Za-z_]\w*)*))\s*\}\}"
)
FALSY = {"", "false", "0", "no", "off", "none", "null"}


class TemplateError(Exception):
    def __init__(self, problems: List[str], where: str = ""):
        self.problems = problems
        self.where = where
        prefix = f"{where}: " if where else ""
        super().__init__("; ".join(prefix + p for p in problems))


def _words(s: str) -> List[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(s))
    return [w for w in re.split(r"[^A-Za-z0-9]+", s) if w]


FILTERS = {
    "lower": lambda s: str(s).lower(),
    "upper": lambda s: str(s).upper(),
    "kebab": lambda s: "-".join(w.lower() for w in _words(s)),
    "snake": lambda s: "_".join(w.lower() for w in _words(s)),
}


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def parse(text: str) -> List[Any]:
    """Return a node list: str | ("var", name, filters, line) | ("if"/"each", arg, body, else, line)."""
    problems: List[str] = []
    root: List[Any] = []
    stack: List[Any] = []  # frames: [kind, arg, body, else_body, line, in_else]
    cur = root
    pos = 0
    for m in TAG.finditer(text):
        if m.start() > pos:
            cur.append(text[pos:m.start()])
        pos = m.end()
        ln = _line(text, m.start())
        if m.group("open"):
            frame = [m.group("block"), m.group("arg"), [], [], ln, False]
            cur.append(frame)
            stack.append(frame)
            cur = frame[2]
        elif m.group("close"):
            if not stack or stack[-1][0] != m.group("cblock"):
                problems.append(f"line {ln}: {{{{/{m.group('cblock')}}}}} without a matching open block")
                continue
            stack.pop()
            cur = (stack[-1][3] if stack[-1][5] else stack[-1][2]) if stack else root
        elif m.group("else"):
            if not stack or stack[-1][0] != "if" or stack[-1][5]:
                problems.append(f"line {ln}: {{{{else}}}} outside an {{{{#if}}}} block")
                continue
            stack[-1][5] = True
            cur = stack[-1][3]
        else:
            filters = [f.strip() for f in m.group("filters").split("|") if f.strip()]
            for f in filters:
                if f not in FILTERS:
                    problems.append(f"line {ln}: unknown filter '{f}' (known: {', '.join(sorted(FILTERS))})")
            cur.append(("var", m.group("var"), filters, ln))
    if pos < len(text):
        cur.append(text[pos:])
    for frame in stack:
        problems.append(f"line {frame[4]}: {{{{#{frame[0]} {frame[1]}}}}} is never closed")
    if problems:
        raise TemplateError(problems)
    return root


def _lookup(scopes: List[Dict[str, Any]], name: str):
    head, *rest = name.split(".")
    for scope in reversed(scopes):
        if head in scope:
            val = scope[head]
            for part in rest:
                if isinstance(val, dict) and part in val:
                    val = val[part]
                else:
                    return False, None
            return True, val
    return False, None


def truthy(v: Any) -> bool:
    if v is None or v is False:
        return False
    if isinstance(v, str):
        return v.strip().lower() not in FALSY
    if isinstance(v, (list, dict, tuple)):
        return len(v) > 0
    return bool(v)


def _render(nodes: List[Any], scopes: List[Dict[str, Any]], out: List[str], problems: List[str]) -> None:
    for n in nodes:
        if isinstance(n, str):
            out.append(n)
        elif isinstance(n, tuple):
            _, name, filters, ln = n
            found, val = _lookup(scopes, name)
            if not found or val is None:
                problems.append(f"line {ln}: unknown or unset variable '{name}'")
                continue
            if isinstance(val, bool):
                val = "true" if val else "false"
            s = str(val)
            for f in filters:
                if f in FILTERS:
                    s = FILTERS[f](s)
            out.append(s)
        else:
            kind, arg, body, else_body, ln, _ = n
            found, val = _lookup(scopes, arg)
            if not found:
                problems.append(f"line {ln}: unknown or unset variable '{arg}' in {{{{#{kind}}}}}")
                continue
            if kind == "if":
                _render(body if truthy(val) else else_body, scopes, out, problems)
                continue
            if val is None:
                val = []
            if not isinstance(val, (list, tuple)):
                problems.append(f"line {ln}: {{{{#each {arg}}}}} needs a list, got {type(val).__name__}")
                continue
            for i, item in enumerate(val):
                scope = dict(item) if isinstance(item, dict) else {}
                scope.update({"this": item, "@index": i, "@first": i == 0, "@last": i == len(val) - 1})
                _render(body, scopes + [scope], out, problems)


def render(text: str, variables: Dict[str, Any], where: str = "") -> str:
    """Render strictly. Raises TemplateError with every problem found."""
    try:
        nodes = parse(text)
    except TemplateError as e:
        raise TemplateError(e.problems, where)
    out: List[str] = []
    problems: List[str] = []
    _render(nodes, [dict(variables)], out, problems)
    if problems:
        raise TemplateError(problems, where)
    return "".join(out)


def variables_used(text: str) -> List[str]:
    """Top-level variable names a template references (for plan output and docs)."""
    names = []
    for m in TAG.finditer(text):
        name = m.group("arg") or m.group("var")
        if name and not name.startswith("@") and name.split(".")[0] != "this":
            head = name.split(".")[0]
            if head not in names:
                names.append(head)
    return names


def has_tags(text: str) -> bool:
    return TAG.search(text) is not None


def render_path(path: str, variables: Dict[str, Any]) -> str:
    """Templated file names: 'loads/{{name|snake}}_load.json'. Blocks are not allowed in paths."""
    if "{{#" in path:
        raise TemplateError([f"blocks are not allowed in file names: {path}"])
    return render(path, variables, where=path)


def render_value(value: Any, variables: Dict[str, Any], where: str = "") -> Any:
    """Render every string inside a JSON-like value (recipe vars, project blocks)."""
    if isinstance(value, str):
        return render(value, variables, where) if has_tags(value) else value
    if isinstance(value, list):
        return [render_value(v, variables, where) for v in value]
    if isinstance(value, dict):
        return {k: render_value(v, variables, where) for k, v in value.items()}
    return value


__all__ = ["TemplateError", "render", "render_path", "render_value", "parse", "truthy",
           "variables_used", "has_tags", "FILTERS"]
