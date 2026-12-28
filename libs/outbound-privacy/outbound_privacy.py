"""The privacy decision for text that leaves for a model: a redaction policy, or an approved opt-out.

`load(spec, sends=, base_dir=, who=)` reads a config's "privacy" value,
`{"policy": <policy file or null>, "approval_ref": "<decision id>"}`, and returns a `Gate`.
A caller that sends needs one, so `None` there is refused; a caller that sends nothing (mock,
replay) may have none. With a policy set, the gate rewrites text with redact's rule for
destination "llm"; with `"policy": null`, it passes text through unchanged, under the recorded
`approval_ref`. A malformed value raises `PrivacyConfigError`.

redact is found by name, and only once a policy is set. It is looked up through `load`'s
`resolver(name, export)`, so the caller's registry decides; without one, this lib's
`_kitpath.resolve` starting from this lib's folder. Every `load` with a policy looks redact up,
checks the file and executes it again: nothing of redact is kept between loads, so a redact, or a
module redact needs, that has gone missing or broken since an earlier load is refused. A missing
redact, or a LookupError redact raises for a module it needs, is LookupError (exit 2 in the
callers); an export that is not a readable file, or that fails otherwise while it is imported, is
PrivacyConfigError.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import pickle
import sys
from dataclasses import dataclass
from importlib.machinery import SourceFileLoader
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

DESTINATION = "llm"
# The bytes of this file as this module was imported. A caller that finds the module already
# imported can tell whether it is the file's current version (llm-client does).
SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
REDACT_MODULE = "outbound_privacy_redact"   # the name redact is imported under; the latest load holds it


class PrivacyConfigError(ValueError):
    """The "privacy" value is missing where it is required, or malformed."""


@dataclass(frozen=True)
class Gate:
    """One loaded privacy decision. `policy` is redact's policy object, or None for the opt-out."""
    approval_ref: str
    policy: object | None
    _redact: object | None

    def redact_counts(self, text: str) -> Tuple[str, Dict[str, int]]:
        """The text as it may be sent, and the number of spans replaced per label. The one
        redaction path: `redact_text` and `changes` go through it."""
        if self.policy is None:
            return text, {}
        return self._redact.redact_for(text, policy=self.policy, destination=DESTINATION)

    def redaction_spans(self, text: str) -> List[Tuple[int, int, str]]:
        """What redact_text replaces, as (start, end, replacement) on `text`, in order; none under the opt-out.
        A span the policy keeps is not listed."""
        if self.policy is None:
            return []
        return self._redact.spans_for(text, policy=self.policy, destination=DESTINATION)

    def redact_text(self, text: str) -> str:
        return self.redact_counts(text)[0]

    def changes(self, text: str) -> bool:
        """Whether the policy would rewrite `text`: an identifier that must be sent as it is cannot be."""
        return self.redact_text(text) != text

    def profile(self) -> str:
        if self.policy is None:
            return f"opt-out ({self.approval_ref})"
        return f"policy {self.policy.version} {self.policy.sha256}"

    def __reduce__(self):
        """A gate is a decision made in one process against one kit's redact and policy file, so it
        is not pickled: the receiver would have to trust it. Send the configuration instead."""
        raise pickle.PicklingError("a privacy Gate is not pickled: send the \"privacy\" configuration and "
                                   "its base folder, and call load() again where it is needed")

    def __getitem__(self, key: str):
        """Read `gate["policy"]` and `gate["approval_ref"]` as callers did when this was a dict."""
        if key not in ("approval_ref", "policy"):
            raise KeyError(key)
        return getattr(self, key)


def load(spec: dict | None, *, sends: bool, base_dir: Path, who: str,
         resolver: Optional[Callable[..., Path]] = None) -> Gate | None:
    """The gate for `spec`; None only when there is no spec and nothing is sent.

    A relative policy path is read from `base_dir`. `who` names the sender in the refusal when a
    sending caller has no spec, for example "mode live". `resolver(name, export)` returns the path
    of a module's export from the caller's registry, raising LookupError when there is none; None
    means this lib's own `resolve`, starting from this lib's folder.
    """
    if spec is None:
        if sends:
            raise PrivacyConfigError(
                f'{who} sends prompts to a provider, but "privacy" is not set. Set '
                '"privacy": {"policy": "<client policy file>", "approval_ref": "<decision id>"} to redact '
                'for destination llm, or opt out explicitly with {"policy": null, "approval_ref": '
                '"<decision id>"} (fail closed)')
        return None
    if not isinstance(spec, dict) or "policy" not in spec or set(spec) - {"policy", "approval_ref"}:
        raise PrivacyConfigError(f'privacy must be {{"policy": <path or null>, "approval_ref": "<decision id>"}}, '
                                 f"got {spec!r}")
    ref = spec.get("approval_ref")
    if not isinstance(ref, str) or not ref.strip():
        raise PrivacyConfigError("privacy.approval_ref must name the decision (an id, or who decided); it is "
                                 "recorded on every audit event")
    if spec["policy"] is None:
        return Gate(approval_ref=ref, policy=None, _redact=None)
    if not isinstance(spec["policy"], str) or not spec["policy"]:
        raise PrivacyConfigError(f"privacy.policy must be a policy file path or null, got {spec['policy']!r}")
    redact = _load_redact(resolver or _own_registry)
    path = Path(spec["policy"])
    if not path.is_absolute():
        path = Path(base_dir) / path
    try:
        policy = redact.load_policy(path)                          # data-classes' load_policy
        redact.redact_for("", policy=policy, destination=DESTINATION)   # every detector's class has a rule
    except (redact.PolicyError, redact.RedactError) as e:
        raise PrivacyConfigError(f"privacy.policy: {e}")
    return Gate(approval_ref=ref, policy=policy, _redact=redact)


def _own_registry(name: str, export: str) -> Path:
    return resolve(name, export, start=HERE)


def _load_redact(resolver):
    """redact, executed from the file `resolver` names. The path is used as the registry gives it
    (a link is not followed to pick the loader), and nothing is kept between calls."""
    path = Path(resolver("redact", "redact"))
    if not path.is_file():
        raise PrivacyConfigError(f"module file not found: {path}")
    if not os.access(path, os.R_OK):
        raise PrivacyConfigError(f"cannot read module file {path}: permission denied")
    spec = importlib.util.spec_from_file_location(REDACT_MODULE, str(path),
                                                  loader=SourceFileLoader(REDACT_MODULE, str(path)))
    mod = importlib.util.module_from_spec(spec)
    missing = object()
    before = sys.modules.get(REDACT_MODULE, missing)
    sys.modules[REDACT_MODULE] = mod    # dataclasses in redact look their module up by name
    try:
        spec.loader.exec_module(mod)
    except BaseException as e:
        if before is missing:           # no half-built module is left under the name
            sys.modules.pop(REDACT_MODULE, None)
        else:
            sys.modules[REDACT_MODULE] = before
        if isinstance(e, LookupError) or not isinstance(e, Exception):
            raise                       # a module redact needs is missing: the caller's exit 2, as it is
        if isinstance(e, OSError):
            raise PrivacyConfigError(f"cannot read module file {path}: {e}")
        raise PrivacyConfigError(f"cannot load module file {path}: {type(e).__name__}: {e}")
    return mod
