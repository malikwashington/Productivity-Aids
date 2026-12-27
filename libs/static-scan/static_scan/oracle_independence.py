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

    Two more routes are closed (b2 D14). `from sys import path` and `import sys as s; s.path` change what
    every later import means exactly as `sys.path` does, so the check follows `sys` through an alias, a
    plain re-assignment and a from-import. And `subprocess`, `ctypes` and the `os` spawn functions
    (`system`, `popen`, `exec*`, `spawn*`, `posix_spawn*`, `fork*`) start code this check cannot read, so
    they are faults whether or not the allowlist names them.

    This is half the mechanism. The other half is a hermetic re-run -- copy the oracle to a temporary
    directory, execute it under an isolated interpreter, and compare the results at a tight tolerance --
    which this capability deliberately does not do, because running untrusted code is a different job
    with a different risk profile. What it provides is the cheap, fast, always-runnable half.

Shape:
    Fault(line, kind, detail)
    faults(source, *, allowed_top_level, filename="<oracle>") -> list[Fault]
    stdlib_names() -> frozenset[str]

    kinds: non-stdlib-import, relative-import, code-loader, dynamic-eval, sys-manipulation,
    process-spawn. Every kind is a FAIL when it is found; an empty oracle is an EmptyInput.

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
from typing import AbstractSet, FrozenSet, Iterable, List, NamedTuple, Set

from ground_rules.errors import EmptyInput, InputError
from ground_rules.require import require_sequence_not_str
from ground_rules.verdict import FAIL

from . import _stdlib
from ._parse import parse_python

__all__ = ["Fault", "faults", "stdlib_names", "LOADERS", "DYNAMIC", "SYS_ATTRIBUTES", "SPAWNERS",
           "OS_SPAWN", "NON_STDLIB", "RELATIVE", "CODE_LOADER", "DYNAMIC_EVAL", "SYS_MANIPULATION",
           "PROCESS_SPAWN", "VERDICT_OF"]

#: Modules that can load arbitrary code. A fault regardless of what they are used for, because what they
#: load cannot be determined statically -- which is the whole premise of a static check.
LOADERS: FrozenSet[str] = frozenset(
    {"importlib", "runpy", "imp", "pkgutil", "zipimport", "builtins", "site"}
)

#: Builtins that execute text as code.
DYNAMIC: FrozenSet[str] = frozenset({"__import__", "exec", "eval", "compile", "breakpoint"})

#: Attributes of `sys` that change what every later import resolves to.
SYS_ATTRIBUTES: FrozenSet[str] = frozenset({"path", "modules", "meta_path", "path_hooks"})

#: Modules whose import can start code this check cannot read.
SPAWNERS: FrozenSet[str] = frozenset({"subprocess", "ctypes"})

#: Names in `os` that start a process or replace this one.
OS_SPAWN: FrozenSet[str] = frozenset(
    {"system", "popen", "fork", "forkpty", "posix_spawn", "posix_spawnp", "startfile"}
    | {"exec" + tail for tail in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
    | {"spawn" + tail for tail in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
)

NON_STDLIB = "non-stdlib-import"
RELATIVE = "relative-import"
CODE_LOADER = "code-loader"
DYNAMIC_EVAL = "dynamic-eval"
SYS_MANIPULATION = "sys-manipulation"
PROCESS_SPAWN = "process-spawn"

# Every fault means the oracle was not shown independent.
VERDICT_OF = {kind: FAIL for kind in (NON_STDLIB, RELATIVE, CODE_LOADER, DYNAMIC_EVAL, SYS_MANIPULATION,
                                       PROCESS_SPAWN)}


class Fault(NamedTuple):
    """One route by which the oracle could reach its subject."""

    line: int
    kind: str
    detail: str

    def describe(self) -> str:
        return f"line {self.line}: {self.kind} ({self.detail})"


def stdlib_names() -> FrozenSet[str]:
    """The interpreter's own list of standard-library module names, where it publishes one.

    Before 3.10 there is no such list, so a frozen one (`_stdlib.NAMES`) stands in.
    """
    return frozenset(getattr(sys, "stdlib_module_names", None) or _stdlib.NAMES)


def _aliases_of(tree: ast.AST, module: str) -> Set[str]:
    """Every name bound to `module` by `import module [as x]`, or by `y = x` of such a name."""
    names: Set[str] = set()
    assignments = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            # `import os.path` binds `os`; `import os.path as p` binds `p` to the submodule, not to os.
            names |= {a.asname or module for a in node.names
                      if a.name.split(".")[0] == module and (a.asname is None or a.name == module)}
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
            assignments.append(node)
    changed = True
    while changed:
        changed = False
        for node in assignments:
            if node.value.id in names:
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id not in names:
                        names.add(target.id)
                        changed = True
    return names


def faults(
    source: str,
    *,
    allowed_top_level: Iterable[str],
    filename: str = "<oracle>",
) -> List[Fault]:
    """Every route by which this source could reach the system it judges. Empty means clean.

    `allowed_top_level` is the set of top-level module names the oracle may import -- typically the
    standard library, sometimes plus one numeric package. A module in `LOADERS` or `SPAWNERS` is a fault
    even if it is in the allowlist, because the allowlist governs *what* is imported and these govern
    what *else* can run.

    Raises InputError for a source that is not a str, and its subclass `Unparseable` for one that does
    not parse: an oracle that does not parse has not been shown to be independent, and returning "no
    faults" for it would be the worst possible answer. A source with no statements raises EmptyInput,
    since an empty answer key has computed nothing.
    """
    allowed = frozenset(_names(allowed_top_level))
    tree = parse_python(source, filename=filename)
    if not tree.body:
        raise EmptyInput("the oracle %s has no statements; an empty answer key is not independent of anything" % filename)
    sys_names = _aliases_of(tree, "sys")
    os_names = _aliases_of(tree, "os")
    found: List[Fault] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.extend(_import_faults(node.lineno, alias.name, allowed))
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
                found.extend(_import_faults(node.lineno, node.module or "", allowed))
                found.extend(_from_import_faults(node))
        elif isinstance(node, ast.Name) and node.id in DYNAMIC:
            found.append(Fault(node.lineno, DYNAMIC_EVAL, node.id))
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in sys_names and (node.attr in SYS_ATTRIBUTES or node.attr == "__dict__"):
                found.append(
                    Fault(
                        node.lineno,
                        SYS_MANIPULATION,
                        f"sys.{node.attr} changes what every later import resolves to",
                    )
                )
            elif node.value.id in os_names and node.attr in OS_SPAWN:
                found.append(Fault(node.lineno, PROCESS_SPAWN, f"os.{node.attr} starts code this check cannot read"))

    found.extend(_sys_passed_as_value(tree, sys_names))
    return sorted(set(found), key=lambda fault: (fault.line, fault.kind, fault.detail))


def _names(value: object) -> List[str]:
    items = require_sequence_not_str(value, what="allowed_top_level")
    for item in items:
        if not isinstance(item, str):
            raise InputError("allowed_top_level holds module names, not %r" % (item,))
    return list(items)


def _import_faults(line: int, module: str, allowed: AbstractSet[str]) -> List[Fault]:
    if not module:
        return []
    top = module.split(".")[0]
    if top in LOADERS:
        return [Fault(line, CODE_LOADER, f"{module} can load code this check cannot see")]
    if top in SPAWNERS:
        return [Fault(line, PROCESS_SPAWN, f"{module} starts code this check cannot read")]
    if top not in allowed:
        return [Fault(line, NON_STDLIB, module)]
    return []


def _from_import_faults(node: ast.ImportFrom) -> List[Fault]:
    """`from sys import path` and `from os import system`: the fault is in the names, not the module."""
    module = node.module or ""
    found = []
    for alias in node.names:
        if module == "sys" and (alias.name in SYS_ATTRIBUTES or alias.name == "*"):
            found.append(Fault(node.lineno, SYS_MANIPULATION,
                               f"from sys import {alias.name} changes what every later import resolves to"))
        elif module == "os" and (alias.name in OS_SPAWN or alias.name == "*"):
            found.append(Fault(node.lineno, PROCESS_SPAWN, f"from os import {alias.name} starts code this check cannot read"))
    return found


def _sys_passed_as_value(tree: ast.AST, sys_names: Set[str]) -> List[Fault]:
    """`getattr(sys, "path")` and `vars(sys)` reach the same attributes without writing `sys.path`: any
    use of the module itself, other than reading an attribute of it, is a fault."""
    attribute_bases = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    return [
        Fault(node.lineno, SYS_MANIPULATION, "the sys module is used as a value, so any attribute of it is reachable")
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id in sys_names and isinstance(node.ctx, ast.Load)
        and id(node) not in attribute_bases
    ]
