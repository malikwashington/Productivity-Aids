"""Prove the descriptor you reviewed is the one the deployer will read.

Capability
    Compare the descriptor in hand against the copy at the reference a deployer
    will actually read, require every artifact it references to exist on that
    same reference, and compare secret-bearing fields by key name without
    reproducing their values.

Design problem
    A deployment is driven by a descriptor: a manifest, a job specification, a
    template.  It is reviewed in one place and read from another -- a branch, a
    tag, a bucket prefix, a registry.  Three things go wrong between the two, and
    all three survive every check usually applied:

      * the two copies differ.  The reviewed descriptor and the fetched one are
        not the same bytes, because the reference moved after review, or because
        the review happened against a working copy that was never pushed.
      * a referenced artifact exists *somewhere* but not on that reference.  The
        check that resolves artifacts resolves them against the local tree or the
        latest revision, so an artifact added after the reference was cut
        resolves and will not be there at deploy time.
      * the fetch fails and the failure is a warning.  A comparison that could
        not fetch the other side reports "no differences found", which is the
        same words as a clean comparison and means the opposite.

    A message that quotes a differing value can itself leak: a value nobody declared secret may be one.
    So a difference in a non-secret field names the key and gives both digests, never the values.
    Secrets need their own rule.  They must be compared -- a changed secret
    reference is a real difference -- and they must not be printed.  Comparing
    presence and key name, with the values masked, gives both.

Shape
    compare(local, remote, *, reference, artifacts_present, secret_keys=()) -> Report
    digest(document, *, secret_keys=()) -> str
    require_identical(...) -> Report, or raises Unsatisfied

    ``remote`` is the fetched copy or ``None`` for a fetch that failed, which is
    fatal rather than empty.  ``artifacts_present(path)`` answers existence *on
    that reference* and is injected for that reason.

Deliberately not
    Does not fetch -- the caller fetches, and a failed fetch is passed as None so
    it cannot be confused with an empty document.  Does not print a secret value,
    ever: a difference in a secret-bearing field reports the key name only.  Does
    not deploy or repair.  Does not resolve an artifact against anything but the
    supplied reference.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 6
    (trusting a channel that does not carry the guarantee).  Observed where a
    fetch failure was logged as a warning and the comparison reported clean.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, NamedTuple, Optional, Sequence, Tuple

from ground_rules import canonical as _canonical
from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.require import require_names
from ground_rules.verdict import FAIL, PASS, UNREADABLE, worst

from ._inputs import require_mapping

__all__ = [
    "EQUAL",
    "FETCH_FAILED",
    "DESCRIPTOR_DIFFERS",
    "ARTIFACT_ABSENT",
    "SECRET_DIFFERS",
    "SECRET_ABSENT",
    "VERDICT_OF",
    "Defect",
    "Report",
    "digest",
    "compare",
    "require_identical",
]

EQUAL = "equal"
FETCH_FAILED = "fetch-failed"
DESCRIPTOR_DIFFERS = "descriptor-differs"
ARTIFACT_ABSENT = "artifact-absent"
SECRET_DIFFERS = "secret-differs"
SECRET_ABSENT = "secret-absent"
MASK = "<masked>"

VERDICT_OF = {
    EQUAL: PASS,
    FETCH_FAILED: UNREADABLE,
    DESCRIPTOR_DIFFERS: FAIL,
    ARTIFACT_ABSENT: FAIL,
    SECRET_DIFFERS: FAIL,
    SECRET_ABSENT: FAIL,
}


class Defect(NamedTuple):
    kind: str
    subject: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    reference: str
    local_digest: str
    remote_digest: Optional[str]
    artifacts_checked: int

    @property
    def ok(self) -> bool:
        return not self.defects

    @property
    def verdict(self) -> str:
        """PASS when equal; otherwise the worst verdict among the defects (fetch-failed is UNREADABLE)."""
        return worst(VERDICT_OF[d.kind] for d in self.defects) if self.defects else VERDICT_OF[EQUAL]

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def digest(document: Mapping[str, Any], *, secret_keys: Sequence[str] = ()) -> str:
    """A digest over the descriptor with secrets masked, so it is printable."""
    require_mapping(document, what="document")
    secret = frozenset(require_names(secret_keys, what="secret_keys", allow_empty=True))
    masked = {key: (MASK if str(key) in secret else value) for key, value in document.items()}
    return _canonical.digest(masked)


def _digest_of_value(value: Any) -> str:
    return _canonical.digest(value)


def compare(
    local: Mapping[str, Any],
    remote: Optional[Mapping[str, Any]],
    *,
    reference: str,
    artifacts_present: Callable[[str], bool],
    artifact_keys: Sequence[str] = ("artifacts",),
    secret_keys: Sequence[str] = (),
) -> Report:
    """Compare the descriptor in hand against the copy at ``reference``.

    ``remote=None`` means the fetch failed.  That is fatal: a comparison that
    could not reach the other side has not compared anything, and reporting it as
    clean uses the same words as a real pass.

    A difference in a non-secret field reports the key and both digests, never the values.
    """
    if not isinstance(reference, str) or not reference.strip():
        raise InputError(
            "a comparison needs the reference it is comparing against; without one "
            "an artifact resolves against whatever is newest"
        )
    require_mapping(local, what="local")
    if not local:
        raise EmptyInput("the local descriptor is empty; an empty descriptor compared with itself proves nothing")
    if remote is not None:
        require_mapping(remote, what="remote")
    if not callable(artifacts_present):
        raise InputError("artifacts_present must be callable")
    secret_set = tuple(require_names(secret_keys, what="secret_keys", allow_empty=True))
    keys_of_artifacts = tuple(require_names(artifact_keys, what="artifact_keys", allow_empty=True))
    local_digest = digest(local, secret_keys=secret_set)

    if remote is None:
        return Report(
            (
                Defect(
                    FETCH_FAILED,
                    reference,
                    "the descriptor could not be fetched from the reference the "
                    "deployer will read; nothing was compared, which is not a pass",
                ),
            ),
            reference,
            local_digest,
            None,
            0,
        )

    remote_digest = digest(remote, secret_keys=secret_set)
    defects = []
    for key in sorted(set(local) | set(remote), key=str):
        in_local = key in local
        in_remote = key in remote
        name = str(key)
        if name in secret_set:
            if in_local != in_remote:
                defects.append(
                    Defect(
                        SECRET_ABSENT,
                        name,
                        "the secret-bearing field is present on %s only"
                        % ("the local copy" if in_local else "the reference"),
                    )
                )
            elif in_local and _digest_of_value(local[key]) != _digest_of_value(remote[key]):
                defects.append(
                    Defect(
                        SECRET_DIFFERS,
                        name,
                        "the secret-bearing field differs between the copies "
                        "(values not reproduced)",
                    )
                )
            continue
        if in_local != in_remote:
            defects.append(
                Defect(
                    DESCRIPTOR_DIFFERS,
                    name,
                    "present on %s only" % ("the local copy" if in_local else "the reference"),
                )
            )
        else:
            was, now = _digest_of_value(local[key]), _digest_of_value(remote[key])
            if was != now:
                defects.append(
                    Defect(
                        DESCRIPTOR_DIFFERS,
                        name,
                        "the local copy has digest %s and the reference has digest %s (values not reproduced)"
                        % (was, now),
                    )
                )

    artifacts = []
    for key in keys_of_artifacts:
        declared = remote.get(key)
        if isinstance(declared, (list, tuple)):
            artifacts.extend(str(item) for item in declared)
        elif isinstance(declared, str):
            artifacts.append(declared)
    for path in artifacts:
        if not artifacts_present(path):
            defects.append(
                Defect(
                    ARTIFACT_ABSENT,
                    path,
                    "referenced by the descriptor and not present on %s; resolving it "
                    "against the local tree or the newest revision would pass"
                    % reference,
                )
            )

    return Report(
        tuple(defects), reference, local_digest, remote_digest, len(artifacts)
    )


def require_identical(
    local: Mapping[str, Any],
    remote: Optional[Mapping[str, Any]],
    *,
    reference: str,
    artifacts_present: Callable[[str], bool],
    artifact_keys: Sequence[str] = ("artifacts",),
    secret_keys: Sequence[str] = (),
) -> Report:
    """Raise Unsatisfied unless the reviewed descriptor is the one the deployer will read.

    The exception carries the Report as `.result` and the report's verdict as `.verdict`.
    """
    report = compare(
        local,
        remote,
        reference=reference,
        artifacts_present=artifacts_present,
        artifact_keys=artifact_keys,
        secret_keys=secret_keys,
    )
    if report.defects:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.subject, d.detail) for d in report.defects)
        raise Unsatisfied(
            "descriptor at %s does not match what was reviewed (local %s, reference %s):\n%s"
            % (reference, report.local_digest, report.remote_digest or "unfetched", lines),
            verdict=report.verdict,
            result=report,
        )
    return report
