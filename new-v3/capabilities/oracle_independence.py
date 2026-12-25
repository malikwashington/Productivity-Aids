"""Capability: prove an answer key was not computed by the thing it judges.

Design problem:
    A check is only evidence if it is independent of its subject. Three common arrangements are not, and
    all three pass:

    - **A transform validated against its own output.** The expected values are produced by calling the
      code under test, so the test asserts that the code agrees with itself. It passes through every
      refactor and every regression.
    - **An evaluation on self-generated labels.** The answer key was produced by the same model, prompt
      or pipeline being scored. The score measures consistency, which is a real property and not the one
      being reported.
    - **Documentation certifying code, generated from that code.** The doc cannot disagree, so the check
      that they agree is vacuous.

    The dependency is rarely declared -- nobody writes "this oracle imports the system". It arrives as an
    import added during a refactor, a helper moved into a shared module, or a dynamic load that no import
    graph shows. So the check is static and structural: parse the oracle and enumerate every route by
    which it could reach the subject. An import outside a declared allowlist is one. A code loader --
    `importlib`, `runpy`, `pkgutil`, `zipimport` -- is one regardless of what it loads, because what it
    loads is not statically knowable. `exec`, `eval`, `compile` and `__import__` are the same. And
    `sys.path` or `sys.modules` manipulation is one, because it changes what every later import means.

    A relative import is always a fault in an oracle: it means the answer key lives inside the package it
    is judging, which is the arrangement regardless of what it imports.

    This is half the mechanism. The other half is a hermetic re-run -- copy the oracle to a temporary
    directory, execute it under an isolated interpreter, and compare the results at a tight tolerance --
    which this capability deliberately does not do, because running untrusted code is a different job
    with a different risk profile. What it provides is the cheap, fast, always-runnable half.

Shape:
    Fault(line, kind, detail)
    faults(source, *, allowed_top_level, filename="<oracle>") -> list[Fault]
    stdlib_names() -> frozenset[str]

    kinds: non-stdlib-import, relative-import, code-loader, dynamic-eval, sys-manipulation

Deliberately not:
    - It does not run anything. Static analysis only; the hermetic re-run is the caller's.
    - It does not compare outputs. Whether the oracle and the subject agree is the test; this is whether
      the oracle could have cheated.
    - It does not decide what "stdlib" means. The allowlist is a parameter, because a project may
      legitimately permit a numeric library in an oracle while forbidding its own package.
    - It does not read files. Hand it source text, so it works on a string, a blob from git, or a file the
      caller read.

Evidence:
    Failure class 5 (a check asserting more than it can know). Drawn from a survey where the principle
    was stated almost verbatim in a module docstring and enforced nowhere -- no import allowlist and no
    isolated re-run existed anywhere in the estate. Existing pins attested that a table was not
    hand-edited; nothing attested that the answer key was not computed by the thing it judges.
"""
from __future__ import annotations

import ast
import sys
from typing import FrozenSet, List, NamedTuple

__all__ = ["Fault", "faults", "stdlib_names", "LOADERS", "DYNAMIC"]

#: Modules that can load arbitrary code. A fault regardless of what they are used for, because what they
#: load cannot be determined statically -- which is the whole premise of a static check.
LOADERS: FrozenSet[str] = frozenset(
    {"importlib", "runpy", "imp", "pkgutil", "zipimport", "builtins", "site"}
)

#: Builtins that execute text as code.
DYNAMIC: FrozenSet[str] = frozenset({"__import__", "exec", "eval", "compile", "breakpoint"})

NON_STDLIB = "non-stdlib-import"
RELATIVE = "relative-import"
CODE_LOADER = "code-loader"
DYNAMIC_EVAL = "dynamic-eval"
SYS_MANIPULATION = "sys-manipulation"


class Fault(NamedTuple):
    """One route by which the oracle could reach its subject."""

    line: int
    kind: str
    detail: str

    def describe(self) -> str:
        return f"line {self.line}: {self.kind} ({self.detail})"


def stdlib_names() -> FrozenSet[str]:
    """The interpreter's own list of standard-library module names, where it publishes one.

    Empty on an interpreter without `sys.stdlib_module_names`, which makes every import a fault -- the
    conservative direction, and visible immediately rather than silently permissive.
    """
    return frozenset(getattr(sys, "stdlib_module_names", ()))


def faults(
    source: str,
    *,
    allowed_top_level: FrozenSet[str],
    filename: str = "<oracle>",
) -> List[Fault]:
    """Every route by which this source could reach the system it judges. Empty means clean.

    `allowed_top_level` is the set of top-level module names the oracle may import -- typically the
    standard library, sometimes plus one numeric package. A module in `LOADERS` is a fault even if it is
    in the allowlist, because the allowlist governs *what* is imported and a loader governs what *else*
    can be.

    Raises SyntaxError, from `ast.parse`, for source that does not parse. Deliberately not caught: an
    oracle that does not parse has not been shown to be independent, and returning "no faults" for it
    would be the worst possible answer.
    """
    tree = ast.parse(source, filename=filename)
    found: List[Fault] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.extend(_import_faults(node.lineno, alias.name, allowed_top_level))
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                found.append(
                    Fault(
                        node.lineno,
                        RELATIVE,
                        "a relative import means the oracle lives inside the package it judges",
                    )
                )
            else:
                found.extend(_import_faults(node.lineno, node.module or "", allowed_top_level))
        elif isinstance(node, ast.Name) and node.id in DYNAMIC:
            found.append(Fault(node.lineno, DYNAMIC_EVAL, node.id))
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in {"path", "modules", "meta_path", "path_hooks"}
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
        ):
            found.append(
                Fault(
                    node.lineno,
                    SYS_MANIPULATION,
                    f"sys.{node.attr} changes what every later import resolves to",
                )
            )

    return sorted(found, key=lambda fault: (fault.line, fault.kind, fault.detail))


def _import_faults(line: int, module: str, allowed: FrozenSet[str]) -> List[Fault]:
    if not module:
        return []
    top = module.split(".")[0]
    if top in LOADERS:
        return [Fault(line, CODE_LOADER, f"{module} can load code this check cannot see")]
    if top not in allowed:
        return [Fault(line, NON_STDLIB, module)]
    return []
