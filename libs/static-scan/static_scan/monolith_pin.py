"""Pin a file that cannot be imported, by per-function digest of its normalised syntax tree.

Capability
    Digest each top-level function and class of a Python source file from a
    normalised walk of its syntax tree -- docstrings and comments stripped -- plus
    a digest of its module-level statements, so a file that cannot be imported can
    still be pinned and diffed.

Design problem
    Some files cannot be imported to be checked: they execute on import, they
    need credentials, they are generated, they are too large, or importing them
    is the thing under test.  They are also exactly the files most likely to be
    edited carelessly, because nothing checks them.

    A whole-file hash is useless here -- reformatting, a typo fix in a docstring,
    or a comment makes it change, so the pin gets updated reflexively and stops
    carrying information.  Per-function digests over the parsed tree, with
    docstrings and comments stripped, change only when behaviour changes, which
    is what makes the pin worth reading.

    Module-level statements need their own treatment.  They are where import-time
    side effects live, and their *order* matters, so the digest covers the
    statements in sequence -- an inserted conditional at module scope is a
    behavioural change even if every function is untouched.

    The digest must not depend on the interpreter.  `ast.dump` is not stable: a
    node gains a field (`type_params` in 3.12) and every digest made before it
    changes.  So the digest is over `_walk`, a walk of the tree over an explicit
    allowlist of fields per node type (`FIELDS`).  A field that is empty or absent
    (`type_params=[]`, `type_comment=None`) is dropped, so a tree digests the same
    on every supported version.  `NORMALISER` names the walk and is recorded in
    the Pin; two pins made by different walks cannot be diffed (b2 D12).

    This is shipped with the note that needing it is a smell: the real fix is a
    file that can be imported.

Shape
    pin(source, *, filename="<source>") -> Pin
    diff(before, after) -> [Change]
    assert_unchanged(before, after) -> None

    A Pin maps each top-level definition name to a digest, plus a module-level
    digest, the sorted module-level assignment targets (tuple targets and
    augmented assignments included) and the normaliser.  A name defined twice is
    pinned twice, the first as `name`, the later ones as `name#2`, `name#3`.  A
    source that does not parse raises InputError.  Two empty pins are not
    comparable: a diff over nothing says nothing.

Deliberately not
    Does not import or execute the file.  Does not use the standard library's
    unparse or dump.  Does not pin line numbers or formatting.  Does not claim to
    cover dynamic behaviour.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    against a file that could not be imported and therefore had no checks at all.
"""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Mapping, NamedTuple, Sequence, Tuple

from ground_rules import canonical
from ground_rules.errors import InputError, Unsatisfied
from ground_rules.verdict import FAIL

from ._parse import parse_python

__all__ = ["ADDED", "REMOVED", "CHANGED", "MODULE_LEVEL_CHANGED", "KEYS_CHANGED", "NORMALISER", "FIELDS",
           "DROPPED_FIELDS", "VERDICT_OF", "Pin", "Change", "Changed", "pin", "diff", "assert_unchanged"]

ADDED = "added"
REMOVED = "removed"
CHANGED = "changed"
MODULE_LEVEL_CHANGED = "module-level-changed"
KEYS_CHANGED = "module-keys-changed"

STATES = (ADDED, REMOVED, CHANGED, MODULE_LEVEL_CHANGED, KEYS_CHANGED)
# Any change at all means the pinned file is not what was pinned.
VERDICT_OF = {state: FAIL for state in STATES}

NORMALISER = "ast-fields-v1"

#: Fields no walk reads: the context a name is used in follows from where it sits, and the others are
#: comments or bookkeeping that never change what runs.
DROPPED_FIELDS = frozenset({"ctx", "type_comment", "kind", "type_ignores"})

#: The fields read from each node type, in order. A node type missing from this table is refused rather
#: than digested by guess, so new syntax cannot slip into a pin unexamined.
FIELDS: Mapping[str, Tuple[str, ...]] = {
    "Add": (),
    "And": (),
    "AnnAssign": ("target", "annotation", "value", "simple"),
    "Assert": ("test", "msg"),
    "Assign": ("targets", "value"),
    "AsyncFor": ("target", "iter", "body", "orelse"),
    "AsyncFunctionDef": ("name", "args", "body", "decorator_list", "returns", "type_params"),
    "AsyncWith": ("items", "body"),
    "Attribute": ("value", "attr"),
    "AugAssign": ("target", "op", "value"),
    "Await": ("value",),
    "BinOp": ("left", "op", "right"),
    "BitAnd": (),
    "BitOr": (),
    "BitXor": (),
    "BoolOp": ("op", "values"),
    "Break": (),
    "Call": ("func", "args", "keywords"),
    "ClassDef": ("name", "bases", "keywords", "body", "decorator_list", "type_params"),
    "Compare": ("left", "ops", "comparators"),
    "Constant": ("value",),
    "Continue": (),
    "Delete": ("targets",),
    "Dict": ("keys", "values"),
    "DictComp": ("key", "value", "generators"),
    "Div": (),
    "Eq": (),
    "ExceptHandler": ("type", "name", "body"),
    "Expr": ("value",),
    "FloorDiv": (),
    "For": ("target", "iter", "body", "orelse"),
    "FormattedValue": ("value", "conversion", "format_spec"),
    "FunctionDef": ("name", "args", "body", "decorator_list", "returns", "type_params"),
    "GeneratorExp": ("elt", "generators"),
    "Global": ("names",),
    "Gt": (),
    "GtE": (),
    "If": ("test", "body", "orelse"),
    "IfExp": ("test", "body", "orelse"),
    "Import": ("names",),
    "ImportFrom": ("module", "names", "level"),
    "In": (),
    "Interpolation": ("value", "str", "conversion", "format_spec"),
    "Invert": (),
    "Is": (),
    "IsNot": (),
    "JoinedStr": ("values",),
    "LShift": (),
    "Lambda": ("args", "body"),
    "List": ("elts",),
    "ListComp": ("elt", "generators"),
    "Lt": (),
    "LtE": (),
    "MatMult": (),
    "Match": ("subject", "cases"),
    "MatchAs": ("pattern", "name"),
    "MatchClass": ("cls", "patterns", "kwd_attrs", "kwd_patterns"),
    "MatchMapping": ("keys", "patterns", "rest"),
    "MatchOr": ("patterns",),
    "MatchSequence": ("patterns",),
    "MatchSingleton": ("value",),
    "MatchStar": ("name",),
    "MatchValue": ("value",),
    "Mod": (),
    "Module": ("body",),
    "Mult": (),
    "Name": ("id",),
    "NamedExpr": ("target", "value"),
    "Nonlocal": ("names",),
    "Not": (),
    "NotEq": (),
    "NotIn": (),
    "Or": (),
    "ParamSpec": ("name", "default_value"),
    "Pass": (),
    "Pow": (),
    "RShift": (),
    "Raise": ("exc", "cause"),
    "Return": ("value",),
    "Set": ("elts",),
    "SetComp": ("elt", "generators"),
    "Slice": ("lower", "upper", "step"),
    "Starred": ("value",),
    "Sub": (),
    "Subscript": ("value", "slice"),
    "TemplateStr": ("values",),
    "Try": ("body", "handlers", "orelse", "finalbody"),
    "TryStar": ("body", "handlers", "orelse", "finalbody"),
    "Tuple": ("elts",),
    "TypeAlias": ("name", "type_params", "value"),
    "TypeVar": ("name", "bound", "default_value"),
    "TypeVarTuple": ("name", "default_value"),
    "UAdd": (),
    "USub": (),
    "UnaryOp": ("op", "operand"),
    "While": ("test", "body", "orelse"),
    "With": ("items", "body"),
    "Yield": ("value",),
    "YieldFrom": ("value",),
    "alias": ("name", "asname"),
    "arg": ("arg", "annotation"),
    "arguments": ("posonlyargs", "args", "vararg", "kwonlyargs", "kw_defaults", "kwarg", "defaults"),
    "comprehension": ("target", "iter", "ifs", "is_async"),
    "keyword": ("arg", "value"),
    "match_case": ("pattern", "guard", "body"),
    "withitem": ("context_expr", "optional_vars"),
}

# A literal None is a value here, not an empty field.
_VALUED = frozenset({"Constant", "MatchSingleton"})
_BODIES = ("Module", "FunctionDef", "AsyncFunctionDef", "ClassDef")
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class Pin(NamedTuple):
    definitions: Mapping[str, str]
    module_level_digest: str
    module_keys: Tuple[str, ...]
    normaliser: str = NORMALISER

    @property
    def digest(self) -> str:
        """One digest over the whole pin."""
        return canonical.digest({"normaliser": self.normaliser, "definitions": dict(self.definitions),
                                 "module": self.module_level_digest, "keys": list(self.module_keys)})


class Change(NamedTuple):
    kind: str
    name: str
    detail: str


class Changed(Unsatisfied):
    """The file is no longer what was pinned. `.result` is the tuple of Changes."""


def _scalar(value: Any) -> Dict[str, str]:
    """A tagged scalar, so 1, 1.0, True and "1" stay distinct, and a lone surrogate encodes."""
    if value is None:
        return {"t": "None"}
    if value is Ellipsis:
        return {"t": "Ellipsis"}
    if isinstance(value, bool):
        return {"t": "bool", "v": str(value)}
    if isinstance(value, int):
        return {"t": "int", "v": str(value)}
    if isinstance(value, (float, complex)):
        return {"t": type(value).__name__, "v": repr(value)}
    if isinstance(value, str):
        return {"t": "str", "v": value.encode("utf-8", "surrogatepass").hex()}
    if isinstance(value, bytes):
        return {"t": "bytes", "v": value.hex()}
    raise InputError("the syntax tree holds a %s value, which this normaliser does not read" % type(value).__name__)


def _is_docstring(statement: ast.stmt) -> bool:
    return (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str))


def _without_docstring(body: Sequence[ast.stmt]) -> List[ast.stmt]:
    """The statements minus a leading docstring; a body of nothing else is `pass`, which it equals."""
    if body and _is_docstring(body[0]):
        return list(body[1:]) or [ast.Pass()]
    return list(body)


def _walk(node: Any) -> Any:
    if isinstance(node, list):
        return [_walk(item) for item in node]
    if not isinstance(node, ast.AST):
        return _scalar(node)
    kind = type(node).__name__
    if kind not in FIELDS:
        raise InputError("the syntax tree holds a %s node, which this normaliser does not read" % kind)
    out: Dict[str, Any] = {"_": kind}
    for name in FIELDS[kind]:
        value = getattr(node, name, None)
        if kind in _BODIES and name == "body":
            value = _without_docstring(value)
        if value is None and kind not in _VALUED:
            continue
        if isinstance(value, list) and not value:
            continue
        out[name] = _walk(value)
    return out


def _digest(node: Any) -> str:
    try:
        return canonical.digest(_walk(node))
    except RecursionError as exc:
        raise InputError("the source nests too deeply to pin") from exc


def _targets(target: ast.AST) -> List[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for element in target.elts for name in _targets(element)]
    if isinstance(target, ast.Starred):
        return _targets(target.value)
    return []


def _module_keys(tree: ast.Module) -> Tuple[str, ...]:
    keys = set()
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                keys.update(_targets(target))
        elif isinstance(statement, (ast.AnnAssign, ast.AugAssign)):
            keys.update(_targets(statement.target))
    return tuple(sorted(keys))


def pin(source: str, *, filename: str = "<source>") -> Pin:
    """Build a pin from source text.  Nothing is imported or executed."""
    tree = parse_python(source, filename=filename)

    definitions: Dict[str, str] = {}
    seen: Dict[str, int] = {}
    module_statements = []
    for statement in tree.body[1:] if tree.body and _is_docstring(tree.body[0]) else tree.body:
        if isinstance(statement, _DEFINITIONS):
            seen[statement.name] = seen.get(statement.name, 0) + 1
            count = seen[statement.name]
            definitions[statement.name if count == 1 else "%s#%d" % (statement.name, count)] = _digest(statement)
        else:
            module_statements.append(statement)
    module_digest = _digest(module_statements)

    return Pin(definitions, module_digest, _module_keys(tree))


def _is_empty(one: Pin) -> bool:
    return not one.definitions and not one.module_keys and one.module_level_digest == _EMPTY_MODULE


def _short(digest: str) -> str:
    return digest.split(":", 1)[-1][:8]


def diff(before: Pin, after: Pin) -> Sequence[Change]:
    """Report what changed between two pins.

    Two pins made by different normalisers raise InputError, and so do two pins with nothing in them:
    "no changes" over nothing is not a finding.
    """
    for label, one in (("before", before), ("after", after)):
        if not isinstance(one, Pin):
            raise InputError("%s must be a Pin, not %s" % (label, type(one).__name__))
    if before.normaliser != after.normaliser:
        raise InputError("these pins were made by different normalisers (%s and %s) and cannot be compared"
                         % (before.normaliser, after.normaliser))
    if _is_empty(before) and _is_empty(after):
        raise InputError("both pins are empty: there is nothing to compare")
    changes = []

    for name in sorted(set(before.definitions) | set(after.definitions)):
        was = before.definitions.get(name)
        now = after.definitions.get(name)
        if was is None:
            changes.append(Change(ADDED, name, "new top-level definition"))
        elif now is None:
            changes.append(Change(REMOVED, name, "top-level definition removed"))
        elif was != now:
            changes.append(Change(CHANGED, name, "body changed (%s -> %s)" % (_short(was), _short(now))))

    if before.module_level_digest != after.module_level_digest:
        changes.append(
            Change(
                MODULE_LEVEL_CHANGED,
                "<module>",
                "module-level statements changed; this is where import-time side "
                "effects live, and their order matters",
            )
        )

    if before.module_keys != after.module_keys:
        added = sorted(set(after.module_keys) - set(before.module_keys))
        removed = sorted(set(before.module_keys) - set(after.module_keys))
        changes.append(
            Change(
                KEYS_CHANGED,
                "<module>",
                "module-level names changed (added: %s; removed: %s)"
                % (", ".join(added) or "none", ", ".join(removed) or "none"),
            )
        )

    return tuple(changes)


def assert_unchanged(before: Pin, after: Pin) -> None:
    """Raise `Changed` when anything behavioural changed.

    Needing this is a smell: the real fix is a file that can be imported.
    """
    changes = diff(before, after)
    if changes:
        lines = "\n".join("  [%s] %s: %s" % (c.kind, c.name, c.detail) for c in changes)
        raise Changed("%d pinned change(s):\n%s" % (len(changes), lines), verdict=FAIL, result=changes)


_EMPTY_MODULE = _digest([])
