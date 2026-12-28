"""The shared contract suite (P1 to P11 and the exception bases) over every public function of artifacts."""
import atexit
import shutil
import tempfile
from pathlib import Path

import _libpath  # noqa: F401
import artifacts
from artifacts import artifact_evidence as ae
from artifacts import deterministic_archive as da
from artifacts import generated_artifact as ga
from artifacts import immutable_archive as ia
from artifacts import set_manifest as sm
from artifacts import step_binding as sb
from ground_rules.contract import Param, Subject, contract_tests
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

# One real file under one root, made once: seal and verify read it, and nothing writes to it.
ROOT = Path(tempfile.mkdtemp(prefix="artifacts-contract-"))
atexit.register(shutil.rmtree, str(ROOT), ignore_errors=True)
FILE = ROOT / "out" / "result.csv"
FILE.parent.mkdir()
FILE.write_text("a,b\n1,2\n", encoding="utf-8")
SEALED = ae.seal({"verdict": "pass"}, [FILE], root=ROOT)

MEMBERS = [sm.Member("alpha.zip", "sha256:aaa", 12, "src/alpha"), sm.Member("beta.zip", "sha256:bbb", 7, "src/beta")]
RECORD = sm.build(MEMBERS, set_id="release-9", built_from="tree:abcdef")

SPECS = [sb.StepSpec("extract", 1, {"raw.json": "sha256:aaa"}), sb.StepSpec("transform", 2, {"clean.json": "sha256:bbb"})]
PRODUCED = [sb.Produced("extract", "raw.json", "sha256:aaa", 1), sb.Produced("transform", "clean.json", "sha256:bbb", 2)]


def _evidence(problems):
    # An unsealed record is INCONCLUSIVE (it certifies nothing); any other problem is a failure.
    if not problems:
        return PASS
    return INCONCLUSIVE if problems == [ae.UNSEALED] else FAIL


def _member(name):
    return sm.Member(name, "sha256:x", 1, "src/%s-twin" % name)


def _step(name):
    return sb.StepSpec(name, 99, {})


SUBJECTS = [
    Subject("artifact_evidence.digest", call=lambda: ae.digest(FILE), valid={}, params={}),
    Subject("artifact_evidence.seal",
            call=lambda paths: ae.seal({"verdict": "pass"}, paths, root=ROOT),
            valid=dict(paths=[FILE]), params={"paths": Param("population")}),
    Subject("artifact_evidence.verify",
            call=lambda record: ae.verify(record, root=ROOT),
            valid=dict(record=SEALED), params={"record": Param("population")},
            judge=_evidence),
    Subject("artifact_evidence.require",
            call=lambda record: ae.require(record, root=ROOT),
            valid=dict(record=SEALED), params={"record": Param("population")}),
    Subject("deterministic_archive.build",
            call=lambda executable, text: da.build({"run.sh": b"#!/bin/sh\n", "a.py": b"x\n"},
                                                    executable=executable, text=text),
            valid=dict(executable=["run.sh"], text=["a.py"]), params={}),
    Subject("immutable_archive.check",
            call=lambda data: ia.check("thing-1.tar.gz", data, existing_digest=lambda name: None),
            valid=dict(data=b"bytes"), params={},
            permissive=lambda decision: decision.action in ia.PERMISSIVE),
    Subject("set_manifest.build",
            call=lambda members: sm.build(members, set_id="release-9", built_from="tree:abcdef"),
            valid=dict(members=MEMBERS),
            params={"members": Param("named", make_item=_member, name_of=lambda member: member.name)}),
    Subject("set_manifest.verify",
            call=lambda record, observed: sm.verify(record, observed),
            valid=dict(record=RECORD, observed=MEMBERS),
            params={"record": Param("population"),
                    "observed": Param("named", make_item=_member, name_of=lambda member: member.name)},
            judge=lambda report: report.verdict),
    Subject("set_manifest.require_set",
            call=lambda record, observed: sm.require_set(record, observed),
            valid=dict(record=RECORD, observed=MEMBERS),
            params={"record": Param("population"),
                    "observed": Param("named", make_item=_member, name_of=lambda member: member.name)},
            judge=lambda report: report.verdict),
    Subject("generated_artifact.compare",
            call=lambda rendered, present: ga.compare(rendered, present),
            valid=dict(rendered={"a.yaml": b"x"}, present={"a.yaml": b"x"}),
            params={"rendered": Param("population"), "present": Param("population")},
            judge=lambda comparison: comparison.verdict),
    Subject("step_binding.verify",
            call=lambda specs, observed: sb.verify(specs, observed),
            valid=dict(specs=SPECS, observed=PRODUCED),
            params={"specs": Param("named", make_item=_step, name_of=lambda spec: spec.name),
                    "observed": Param("population")},
            judge=lambda report: report.verdict),
    Subject("step_binding.require_bound",
            call=lambda specs, observed: sb.require_bound(specs, observed),
            valid=dict(specs=SPECS, observed=PRODUCED),
            params={"specs": Param("named", make_item=_step, name_of=lambda spec: spec.name),
                    "observed": Param("population")},
            judge=lambda report: report.verdict),
]

load_tests = contract_tests(SUBJECTS, package=artifacts)
