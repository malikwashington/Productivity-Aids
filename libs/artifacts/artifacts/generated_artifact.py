"""Capability: prove that a committed generated file is still what the generator would write --
including that files whose source has gone are gone too.

Design problem:
    Plenty of files in a repository are generated from a smaller source of truth: config fanned out
    per environment, JSON Schemas derived from models, client stubs, documentation tables,
    rate-limit files per tier. Committing the output is usually right -- it is reviewable, diffable,
    and consumable without running the generator. But a committed generated file has no mechanism
    keeping it true. Someone edits the output directly because it is quicker, or edits the source and
    forgets to regenerate, and from then on the repository contains a confident-looking file that
    nothing produces.

    A `--check` mode that regenerates in memory and compares is the fix, and it is the comparison
    that people get wrong, in three ways:

    - **Only checking the files the generator currently produces.** Delete an entry from the catalog
      and its output file stops being regenerated -- and keeps sitting in the tree, still committed,
      still read by whatever consumes that directory. Nothing reports it, because the check only
      iterates over what the generator emits. Orphans need to be found by looking at what is
      *present* and not claimed, which means the check has to know the generator's whole output
      surface, not just its current contents.
    - **Writing during the check.** A check that repairs is a check that never fails, so CI passes
      while the diff it would have produced is thrown away. Check and write have to be separate
      operations with separate names.
    - **Comparing text that was never meant to match byte-for-byte.** A generator emitting `\\n` and
      a checkout with `\\r\\n` differ on every line of every file, so the check fails everywhere, and
      the fastest way to make it pass is to delete it. Line-ending handling has to be a stated
      decision, not an accident of the platform the generator last ran on.

Shape:
    Comparison(stale, missing, orphaned, matching)
      .verdict -> PASS / INCONCLUSIVE / FAIL
      .clean   -> bool (the verdict is PASS)
      .summary -> one line for a CI log
    compare(rendered, present, *, normalise_newlines=True) -> Comparison

    The verdict: any stale, missing or orphaned file is FAIL; no differences and at least one matching
    file is PASS; nothing compared at all (both surfaces empty) is INCONCLUSIVE, not clean. A check
    over zero files has not shown that the generator and the tree agree about anything.

    Both `rendered` and `present` map a path to its bytes. `present` is every file currently in the
    generator's output surface -- read it by listing that surface, not by looking up `rendered`'s
    keys, or orphans are invisible by construction.

Deliberately not:
    - It does not render, read or write. The generator is the caller's and so is the filesystem; this
      is pure comparison, which is what lets a check mode and a write mode share one definition of
      "the same".
    - It does not decide the exit code. Returning the comparison and letting the caller map `clean`
      onto an exit status keeps it usable from a test as well as a CLI.
    - It does not diff contents. Which files are stale is what a check must report; what changed
      inside them is what `git diff` already answers better, after the caller writes.
    - It does not know the generator's output surface. Nothing can infer "every file this generator
      owns" from one run's output, and guessing it would either miss orphans or delete files the
      generator never owned.

Evidence:
    Failure class 3 (a committed artifact that does not describe what the source says). Drawn from a
    gateway config generator whose `--check` mode "exits 1 if any differs from what would be written"
    and runs as part of the repository's validate target, fanning one catalog out into per-tier files
    so that a tier removed from the catalog leaves a file behind.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Dict, List, NamedTuple

from ground_rules.errors import InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

__all__ = ["Comparison", "compare"]


class Comparison(NamedTuple):
    """What a check found, split by what the caller has to do about each group.

    stale    -- present and generated, but the bytes differ: regenerate.
    missing  -- generated but not present: regenerate (a new source entry, or a deleted output).
    orphaned -- present but no longer generated: delete, and this is the group a naive check misses.
    matching -- present and identical, listed so a clean run can say how much it actually checked.
    """

    stale: List[str]
    missing: List[str]
    orphaned: List[str]
    matching: List[str]

    @property
    def verdict(self) -> str:
        if self.stale or self.missing or self.orphaned:
            return FAIL
        return PASS if self.matching else INCONCLUSIVE

    @property
    def clean(self) -> bool:
        return self.verdict == PASS

    @property
    def summary(self) -> str:
        """One line for a CI log, naming counts and then the paths that need action."""
        if self.verdict == PASS:
            return f"{len(self.matching)} generated file(s) match the source"
        if self.verdict == INCONCLUSIVE:
            return "nothing was compared: no generated file and none present"
        parts = []
        for label, paths in (
            ("stale", self.stale),
            ("missing", self.missing),
            ("orphaned", self.orphaned),
        ):
            if paths:
                parts.append(f"{len(paths)} {label}: {', '.join(paths)}")
        return "; ".join(parts)


def compare(
    rendered: Mapping[str, bytes],
    present: Mapping[str, bytes],
    *,
    normalise_newlines: bool = True,
) -> Comparison:
    """Compare what the generator would write against what is in the output surface now.

    `normalise_newlines` defaults to True and collapses CRLF and lone CR to LF on both sides before
    comparing, because a generator emitting LF against a CRLF checkout otherwise reports every file
    as stale -- which is a platform artefact, not a drift, and the usual reason a check like this gets
    deleted. Set it False for a surface where the exact bytes are the contract: anything signed,
    hashed, or compared by digest elsewhere, where a newline really is a difference.

    Paths are returned sorted so a CI log is stable between runs. A surface that is not a mapping of
    path to bytes, or content that is not bytes, is an InputError (b2 D28).
    """
    if not isinstance(normalise_newlines, bool):
        raise InputError(f"normalise_newlines must be True or False, not {normalise_newlines!r}")
    rendered_bytes = _prepare(rendered, normalise_newlines, "rendered")
    present_bytes = _prepare(present, normalise_newlines, "present")

    rendered_paths = set(rendered_bytes)
    present_paths = set(present_bytes)

    stale: List[str] = []
    matching: List[str] = []
    for path in rendered_paths & present_paths:
        if rendered_bytes[path] == present_bytes[path]:
            matching.append(path)
        else:
            stale.append(path)

    return Comparison(
        stale=sorted(stale),
        missing=sorted(rendered_paths - present_paths),
        orphaned=sorted(present_paths - rendered_paths),
        matching=sorted(matching),
    )


def _prepare(files: Mapping[str, bytes], normalise_newlines: bool, what: str) -> Dict[str, bytes]:
    if not isinstance(files, Mapping):
        raise InputError(f"{what} must be a mapping of path to bytes, not {type(files).__name__}")
    prepared: Dict[str, bytes] = {}
    for path, content in files.items():
        if not isinstance(path, str):
            raise InputError(f"{what}: a path must be a string, not {type(path).__name__}")
        if not isinstance(content, (bytes, bytearray)):
            raise InputError(
                f"{path}: generated content must be bytes, not {type(content).__name__}; "
                "comparing decoded text hides an encoding difference that a consumer will hit"
            )
        data = bytes(content)
        if normalise_newlines:
            data = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        prepared[path] = data
    return prepared
