"""Capability: import a heavy or optional dependency where it is used, not at module level, so a
consumer that needs one constant does not pay for the whole library.

Design problem:
    A module grows two kinds of surface: the small, cheap part everyone uses -- a constant, a path
    helper, an id format -- and the expensive part a few callers need, which requires a large
    dependency. A top-level `import` makes every consumer pay for the expensive part, and the bill
    arrives somewhere unrelated:

    - **A deployment that never calls the expensive path still carries the dependency.** It has to
      be installed, which is a bigger bundle, a slower cold start, and one more thing to patch. A
      serverless bundle has a hard size cap and this is a common way to hit it.
    - **A missing or misconfigured dependency breaks an unrelated caller at import time.** The small
      consumer imports the module for its one constant; the top-level import runs; the library is
      absent, or present but not on this runtime's path, and the whole process fails to start. The
      traceback names the heavy library, which is nowhere in that caller's code and has nothing to do
      with what it was trying to do. This is a genuinely hard failure to diagnose, because the
      symptom and the cause share no vocabulary.
    - **Import-time side effects run in every process.** Reading an environment variable, opening a
      connection pool, registering a driver -- done at import, so it happens in processes that will
      never use it, and fails there.

    Deferring the import to the point of use fixes all three, and introduces the one problem that
    makes people not do it: the failure moves from startup to the first call, which is later and
    often in front of a user. So the deferred import has to produce an error that says what is
    missing and what to install, rather than a bare `ModuleNotFoundError` from three frames down --
    and there needs to be a way to ask "is it available" without triggering it, so a health check or
    a capability report can answer honestly at startup while the cost stays deferred.

Shape:
    MissingDependency                                 -- carries .module and .install_hint
    Requirement(module, install_hint, attribute=None)
      .load()      -> the module (or attribute); cached after the first call
      .available() -> bool, without raising
      .reset()     -> drop the cache, for tests

Deliberately not:
    - It does not install anything. Reporting what to install is useful; doing it from inside a
      running process is not.
    - It does not vendor, stub or mock the dependency. A fallback implementation that silently
      replaces a real one is worse than the error: the caller gets different behaviour and no notice.
    - It does not defer imports that are cheap. A stdlib import at module level is correct and
      clearer; this is for the large and the optional.
    - It does not make a module import-safe on its own. If a module has import-time side effects of
      its own, deferring when *it* is imported is the fix; this defers the dependency, not the
      consumer.

Evidence:
    Failure class 2 (a failure far from its cause). Drawn from a registry module where the analytics
    dependency "is imported where it is used, never at module level" because an unrelated API
    imported the module for a single id helper, and a top-level import of that dependency "took the
    whole function down -- the layer was attached but the process did not have it on its path".
"""
from __future__ import annotations

import importlib
from typing import Any, Optional

__all__ = ["MissingDependency", "Requirement"]


class MissingDependency(ImportError):
    """A deferred dependency could not be imported at the point it was needed.

    An ImportError subclass so existing handling still catches it, but with a message that names the
    dependency, the thing that needed it, and how to install it -- because the bare error arrives
    from inside a function whose caller has no idea the library was involved.
    """

    def __init__(self, module: str, install_hint: str, needed_for: str, cause: BaseException) -> None:
        self.module = module
        self.install_hint = install_hint
        self.needed_for = needed_for
        super().__init__(
            f"{needed_for} needs the optional dependency {module!r}, which could not be imported "
            f"({type(cause).__name__}). Install it with: {install_hint}"
        )


class Requirement:
    """One deferred dependency, imported on first use and cached after.

    `install_hint` is the command that fixes it, which is the single most useful thing the error can
    carry -- the person hitting it is usually not the person who chose the dependency.

    `needed_for` names what wanted it, so the error says "the graph export needs <library>" rather
    than just "<library> is missing". Without it, a process with several optional dependencies gives
    no clue which feature was being used.

    `attribute` loads one name out of the module instead of the module itself, for the common case of
    needing a single class or function.
    """

    def __init__(
        self,
        module: str,
        *,
        install_hint: str,
        needed_for: str = "this operation",
        attribute: Optional[str] = None,
    ) -> None:
        if not module:
            raise ValueError("module must be named")
        if not install_hint:
            raise ValueError(
                "install_hint must say how to fix it; the person hitting this error is usually not "
                "the person who chose the dependency"
            )
        self.module = module
        self.install_hint = install_hint
        self.needed_for = needed_for
        self.attribute = attribute
        self._loaded: Any = None
        self._failed: Optional[BaseException] = None

    def load(self) -> Any:
        """Import and return the dependency, raising MissingDependency if it is unavailable.

        Call this inside the function that needs it, not at module level -- that is the entire point.
        The result is cached, so the cost is paid once per process rather than once per call; a
        previous failure is cached too, so a process missing the library does not re-attempt the
        import on every call and bury the real error in repeated tracebacks.
        """
        if self._loaded is not None:
            return self._loaded
        if self._failed is not None:
            raise MissingDependency(
                self.module, self.install_hint, self.needed_for, self._failed
            )
        try:
            imported = importlib.import_module(self.module)
            self._loaded = getattr(imported, self.attribute) if self.attribute else imported
        except Exception as error:  # noqa: BLE001 - an import can fail in many ways, all of them this
            self._failed = error
            raise MissingDependency(
                self.module, self.install_hint, self.needed_for, error
            ) from error
        return self._loaded

    def available(self) -> bool:
        """Whether the dependency can be imported, without raising.

        For a health check or a capability report at startup: it answers honestly about what this
        process can do, and it does attempt the import -- so call it where paying that cost once is
        acceptable, which is exactly what a startup probe is for. Use `load()` everywhere else.
        """
        try:
            self.load()
        except MissingDependency:
            return False
        return True

    def reset(self) -> None:
        """Drop the cached module and the cached failure. For tests that patch the import path."""
        self._loaded = None
        self._failed = None
