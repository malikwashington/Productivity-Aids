"""Capability: validate against the schema the pinned tool itself publishes, so the check cannot
drift from the tool it is checking.

Design problem:
    A repository full of declarative config -- infrastructure, gateway resources, pipeline
    definitions, manifests -- wants its files checked before anything is applied. The tool that
    consumes them can usually validate, but only with credentials and a network call to the control
    plane, which is exactly what CI does not have and exactly when you most want the answer.

    So someone writes an offline validator, and it is wrong within a quarter. It is wrong because the
    rules were *copied*: a hand-maintained JSON Schema, or a set of hand-written assertions, that
    described the tool's accepted shape on the day it was written. The tool is then upgraded, gains a
    field, renames another, tightens an enum -- and the validator keeps passing files the tool will
    reject, and rejecting files it would accept. The second kind is worse: it trains everyone to
    ignore the validator, after which it is decoration.

    The fix is to stop copying. Most such tools can emit their own schema -- an `explain`, `schema`,
    `--dump-schema` or introspection subcommand. Ask the pinned binary for it, and the validator's
    rules now move with the pin automatically: upgrading the tool changes the checks in the same
    commit that changes the version, with no human remembering to.

    That leaves one failure, and it is the whole reason this is a capability rather than a one-liner.
    The schema has to be cached -- invoking a binary once per resource is far too slow -- and a cache
    is a copy, which is the thing that just went wrong. So the cache must be keyed by the tool's
    version and must *refuse* to serve an entry produced by a different one. A stale schema that
    silently answers is strictly worse than no cache, because it reintroduces the original bug while
    looking like it solved it.

    And the result has to be able to say which version produced it, so a report can state what the
    files were actually checked against instead of merely asserting they passed.

Shape:
    StaleSchema
    VersionedSchemas(tool_version)
      .get(kind, fetch)   -> the schema for one resource kind, fetched once
      .evidence()         -> {"tool_version": ..., "kinds": [...]} for the report
      .rebind(version)    -> a new instance for a different tool version (never mutates)

    fetch(kind) -> the parsed schema. Invoking the binary is the caller's; this never spawns.

Deliberately not:
    - It does not run the tool, and it does not validate anything. Spawning a subprocess and
      validating a document against a schema are both jobs with their own libraries; this owns only
      the rule that the schema in hand came from the binary in use.
    - It does not resolve references inside the documents being checked. A structural check must stay
      runnable without the credentials that resolving a `!secret` or `!ref` would require, and an
      unresolvable reference still has a shape worth checking.
    - It does not determine the tool's version. Reading it out of a lockfile, a pin file or
      `--version` is the caller's, and which of those is authoritative differs per project.
    - It does not persist the cache between runs. An on-disk cache would need its own invalidation
      story, which is the bug all over again; in-process is enough, because the cost being avoided is
      per-resource, not per-run.

Evidence:
    Failure class 5 (a check asserting more than it can know) and class 3 (evidence that does not
    describe what was actually checked). Drawn from an offline validator for a declarative gateway
    config, which validates every resource "against the JSON Schema the tool itself publishes, so the
    check moves with the pinned version", explicitly because the tool's own validation needs a
    control-plane token and network that CI does not have.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping

__all__ = ["StaleSchema", "VersionedSchemas"]


class StaleSchema(RuntimeError):
    """A cached schema was produced by a different version of the tool than the one in use.

    Raised rather than refreshed, because the mismatch means the surrounding code holds two different
    beliefs about which binary is pinned -- and guessing which is right is how a validator ends up
    checking against a version nobody is running.
    """


class VersionedSchemas:
    """Schemas fetched from one pinned tool version, cached per resource kind.

    The version is fixed at construction. Everything the instance serves was produced by that
    version, which is what makes `evidence()` a true statement rather than an assumption.
    """

    def __init__(self, tool_version: str) -> None:
        if not str(tool_version).strip():
            raise ValueError(
                "tool_version must identify the binary in use; an empty version makes the cache "
                "unkeyed, which is the drift this exists to prevent"
            )
        self.tool_version = str(tool_version).strip()
        self._schemas: Dict[str, Any] = {}
        self._fetched_under: Dict[str, str] = {}

    def get(self, kind: str, fetch: Callable[[str], Any]) -> Any:
        """The schema for `kind`, fetched through `fetch` the first time and cached after.

        `fetch` is called with the kind and must return the parsed schema -- typically by invoking
        the pinned binary's own schema subcommand. It is called at most once per kind.

        Raises StaleSchema if a cached entry was recorded under a different tool version, which can
        only happen if the cache was shared across versions; raises ValueError when `fetch` returns
        None, since a tool that cannot describe a kind must not be read as "this kind has no rules".
        """
        if kind in self._schemas:
            recorded = self._fetched_under[kind]
            if recorded != self.tool_version:
                raise StaleSchema(
                    f"the cached schema for {kind!r} came from tool version {recorded!r}, "
                    f"but {self.tool_version!r} is pinned; the check would not match the tool"
                )
            return self._schemas[kind]

        schema = fetch(kind)
        if schema is None:
            raise ValueError(
                f"the tool returned no schema for {kind!r}; an absent schema is not an empty one, "
                "and treating it as 'no rules' would pass every document of that kind"
            )
        self._schemas[kind] = schema
        self._fetched_under[kind] = self.tool_version
        return schema

    def evidence(self) -> Mapping[str, Any]:
        """What a report should state: the version checked against, and the kinds it covered.

        Worth printing even on a clean run. "Passed" without this is an assertion; with it, a reader
        can see that the files were checked against the version that is actually deployed -- and can
        notice when they were not.
        """
        return {
            "tool_version": self.tool_version,
            "kinds": sorted(self._schemas),
        }

    def kinds(self) -> List[str]:
        """The resource kinds fetched so far, sorted."""
        return sorted(self._schemas)

    def rebind(self, tool_version: str) -> "VersionedSchemas":
        """A fresh instance for a different tool version, with nothing carried over.

        Returning a new object rather than clearing this one keeps an in-flight validation that still
        holds a reference to the old instance internally consistent: it continues to report the
        version it really used.
        """
        return VersionedSchemas(tool_version)
