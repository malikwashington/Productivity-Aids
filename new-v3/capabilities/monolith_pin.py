"""Pin a file that cannot be imported, by per-function AST digest.

Capability
    Digest each top-level function and class of a Python source file from its
    abstract syntax tree -- docstrings and comments stripped -- plus a
    control-flow-keyed digest of its module-level statements, so a file that
    cannot be imported can still be pinned and diffed.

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
    side effects live, and their *order* matters, so the digest is keyed on the
    sequence of statement kinds rather than on their text -- an inserted
    conditional at module scope is a behavioural change even if every function is
    untouched.

    This is shipped with the note that needing it is a smell: the real fix is a
    file that can be imported.

Shape
    pin(source, *, filename="<source>") -> Pin
    diff(before, after) -> [Change]

    A Pin maps each top-level definition name to a digest, plus a module-level
    digest and the frozen set of module-level assignment targets.

Deliberately not
    Does not import or execute the file.  Does not use the standard library's
    unparse where it is unavailable -- the digest is over a normalised dump, so it
    is stable on any supported version.  Does not pin line numbers or formatting.
    Does not claim to cover dynamic behaviour.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    against a file that could not be imported and therefore had no checks at all.
"""

from __future__ import annotations

import ast
import hashlib
from typing import Mapping, NamedTuple, Sequence, Tuple

ADDED = "added"
REMOVED = "removed"
CHANGED = "changed"
MODULE_LEVEL_CHANGED = "module-level-changed"
KEYS_CHANGED = "module-keys-changed"


class Pin(NamedTuple):
    definitions: Mapping[str, str]
    module_level_digest: str
    module_keys: Tuple[str, ...]


class Change(NamedTuple):
    kind: str
    name: str
    detail: str


def _strip_docstrings(node: ast.AST) -> ast.AST:
    """Remove docstrings in place.  Comments never reach the tree at all."""
    for child in ast.walk(node):
        if isinstance(
            child, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            body = getattr(child, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                child.body = body[1:] or [ast.Pass()]
    return node


def _digest(node: ast.AST) -> str:
    return hashlib.sha256(
        ast.dump(node, annotate_fields=True, include_attributes=False).encode("utf-8")
    ).hexdigest()[:32]


def _module_keys(tree: ast.Module) -> Tuple[str, ...]:
    keys = set()
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    keys.add(target.id)
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            keys.add(statement.target.id)
    return tuple(sorted(keys))


def pin(source: str, *, filename: str = "<source>") -> Pin:
    """Build a pin from source text.  Nothing is imported or executed."""
    tree = ast.parse(source or "", filename=filename)
    _strip_docstrings(tree)

    definitions = {}
    module_statements = []

    for statement in tree.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            definitions[statement.name] = _digest(statement)
        else:
            module_statements.append(statement)

    # Keyed on the sequence of statement kinds: module-level order is where
    # import-time side effects live, so an inserted conditional is a change even
    # when every function is untouched.
    flow = ast.Module(body=module_statements, type_ignores=[])
    module_digest = hashlib.sha256(
        ("|".join(type(s).__name__ for s in module_statements) + "||" + _digest(flow)).encode(
            "utf-8"
        )
    ).hexdigest()[:32]

    return Pin(definitions, module_digest, _module_keys(tree))


def diff(before: Pin, after: Pin) -> Sequence[Change]:
    """Report what changed between two pins."""
    changes = []

    for name in sorted(set(before.definitions) | set(after.definitions)):
        was = before.definitions.get(name)
        now = after.definitions.get(name)
        if was is None:
            changes.append(Change(ADDED, name, "new top-level definition"))
        elif now is None:
            changes.append(Change(REMOVED, name, "top-level definition removed"))
        elif was != now:
            changes.append(
                Change(CHANGED, name, "body changed (%s -> %s)" % (was[:8], now[:8]))
            )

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
    """Raise when anything behavioural changed.

    Needing this is a smell: the real fix is a file that can be imported.
    """
    changes = diff(before, after)
    if changes:
        lines = "\n".join("  [%s] %s: %s" % (c.kind, c.name, c.detail) for c in changes)
        raise ValueError("%d pinned change(s):\n%s" % (len(changes), lines))
