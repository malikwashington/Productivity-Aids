"""artifacts: the bytes that shipped, built reproducibly, never republished, sealed and verified as a set.

Depends on ground-rules, found by name through `_kitpath`. Submodules: artifact_evidence,
deterministic_archive, immutable_archive, set_manifest, generated_artifact, step_binding.

Judgements declare `VERDICT_OF`: set_manifest and step_binding map each defect kind. generated_artifact
and artifact_evidence read a result instead (`Comparison.verdict`, and a problem list whose one
`UNSEALED` entry is INCONCLUSIVE); artifact_evidence's strings are not states, so it declares
`STATES = ()`. immutable_archive is a decision and declares `PERMISSIVE`. deterministic_archive builds
bytes and has no verdict.
"""
import sys
from pathlib import Path

try:
    from _kitpath import resolve as _resolve
except ImportError:  # imported as a package from outside the lib folder
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("_kitpath", str(Path(__file__).resolve().parent.parent / "_kitpath.py"))
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    _resolve = _mod.resolve

_dep = str(_resolve("ground-rules", start=Path(__file__)))
if _dep not in sys.path:
    # Appended, not first: ground-rules has a `tests` package, and a consumer with its own must keep it.
    sys.path.append(_dep)

from ground_rules.errors import InputError, Unsatisfied  # noqa: E402

from . import (artifact_evidence, deterministic_archive, generated_artifact,  # noqa: E402
               immutable_archive, set_manifest, step_binding)

__all__ = ["artifact_evidence", "deterministic_archive", "immutable_archive", "set_manifest",
           "generated_artifact", "step_binding"]

# Read by the contract suite's test_exception_bases.
VERDICT_EXCEPTIONS = (Unsatisfied, artifact_evidence.EvidenceMismatch, immutable_archive.AlreadyPublished)
INPUT_EXCEPTIONS = (InputError,)
