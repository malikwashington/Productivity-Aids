"""The stable-prefix rule: what part of a prompt is cacheable, and one run's cache state.

A prompt built with `join_prompt(prefix, suffix)` carries `PREFIX_MARKER` between a
byte-stable prefix (instructions, rubric, shared context) and the per-call suffix.
`PrefixTracker` hashes the prefix on every call, holds the run's canonical hash and the
measured prefix size, and names each call's cache outcome (see `outcome`). A prompt
without the marker still runs, it just is not attributed.
"""
from __future__ import annotations

import threading
from typing import Callable, Mapping, Optional

from . import outcome as _outcome

__all__ = ["PREFIX_MARKER", "PrefixChanged", "PrefixTracker", "join_prompt", "split_prompt"]

#: Not prose a document could plausibly contain. It sits inside the cached prefix, so
#: it costs nothing after the first call.
PREFIX_MARKER = "\n<<<LLMKIT:END-OF-PREFIX>>>\n"

#: Record fields the tracker owns. `extra` may not set them, so the ledger cannot
#: contradict the outcome `observe` returns. `prompt_tokens` is the one a caller may
#: override (a provider's own prompt total).
_CORE_KEYS = frozenset({"run", "call", "prefix_hash", "canonical", "expected", "hit",
                        "miss", "outcome"})


class PrefixChanged(RuntimeError):
    """The cacheable prefix differs from the run's first one. Every remaining call
    would miss, so the run stops instead of paying full prefill on each."""


def join_prompt(prefix: str, suffix: str) -> str:
    """Build the prefix from raw strings (file contents read as text), not from
    `json.dumps` of parsed data: a re-serialization that moves one key or one space
    changes the hash and costs the whole cached prefix."""
    return prefix + PREFIX_MARKER + suffix


def split_prompt(prompt: str) -> tuple:
    """`(prefix, suffix)`; a prompt with no marker is all suffix."""
    idx = prompt.find(PREFIX_MARKER)
    if idx < 0:
        return "", prompt
    return prompt[:idx], prompt[idx + len(PREFIX_MARKER):]


class PrefixTracker:
    """One run's cache state: the canonical prefix hash and the calibrated prefix size.
    Build a fresh tracker per run. Safe to call from several threads; the state is
    updated under a lock.

    `ledger_path` appends one record per call. `guard`, when given, is called with the
    ledger path before each write (llmkit and llm-client pass
    `fsio.assert_write_allowed`); without one the path is not checked."""

    def __init__(self, *, ledger_path: Optional[str] = None, run_label: str = "",
                 stop_on_prefix_change: bool = False,
                 guard: Optional[Callable[[str], object]] = None):
        self.ledger_path, self.run_label = ledger_path, run_label
        self.stop_on_prefix_change = stop_on_prefix_change
        self._guard = guard
        self._lock = threading.Lock()
        self.canonical_prefix_hash: Optional[str] = None
        self.expected_prefix_tokens: Optional[int] = None
        self._seen_prompts: set = set()
        self.calls = 0
        self.records: list = []

    def observe(self, prompt: str, usage: Mapping[str, int],
                extra: Optional[Mapping] = None) -> Optional[str]:
        """The outcome of one call, or None when the prompt has no marker or the
        provider reported no cache figures. `usage` is llm-client's normalised shape:
        `input_tokens` (what was not read from cache) and `cache_read`; a missing
        `cache_read` means "not reported", which is not the same as 0.

        One record is appended per call when `ledger_path` is set; `extra` fields are
        merged into it (a label, a model, a cost). On a defect outcome, with
        `stop_on_prefix_change`, the record is written first and then `PrefixChanged`
        is raised. An `extra` key that is one of the tracker's own fields (anything but
        `prompt_tokens`) raises `ValueError` before anything is recorded."""
        clash = sorted(_CORE_KEYS.intersection(extra or ()))
        if clash:
            raise ValueError("extra may not set the tracker's own fields: " + ", ".join(clash))
        prefix, _ = split_prompt(prompt)
        observed = _outcome.prefix_hash(prefix) if prefix else None
        whole = _outcome.prefix_hash(prompt)
        hit = _count(usage.get("cache_read"))
        miss = _count(usage.get("input_tokens"))

        with self._lock:
            self.calls += 1
            expected, result = self.expected_prefix_tokens, None
            if observed is not None:
                result = _outcome.classify(expected=expected, hit=hit,
                                           canonical=self.canonical_prefix_hash,
                                           observed=observed)
                if self.canonical_prefix_hash is None:
                    self.canonical_prefix_hash = observed
                # Calibrate only on prompts not sent before: a retried identical prompt
                # can be served whole from cache, suffix included, and that is not the
                # prefix size. The first call's miss count is not used either, because
                # it covers the suffix too.
                if (hit and whole not in self._seen_prompts
                        and observed == self.canonical_prefix_hash):
                    self.expected_prefix_tokens = max(expected or 0, hit)
            self._seen_prompts.add(whole)
            record = {"run": self.run_label, "call": self.calls,
                      "prefix_hash": observed, "canonical": self.canonical_prefix_hash,
                      "expected": expected, "hit": hit, "miss": miss,
                      "prompt_tokens": miss + hit if miss is not None and hit is not None else None,
                      "outcome": result}
            record.update(extra or {})
            self.records.append(record)
            canonical = self.canonical_prefix_hash
        if self.ledger_path:
            _outcome.append(record, path=self.ledger_path, guard=self._guard)

        if self.stop_on_prefix_change and _outcome.is_defect(result):
            label = record.get("label")
            raise PrefixChanged(
                (f"{label}: " if label else "") +
                f"the cacheable prefix changed ({canonical} -> {observed}). "
                "Something volatile (a path, a count, an id, a re-serialized dict) is "
                "in the prefix; every remaining call would miss.")
        return result


def _count(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
