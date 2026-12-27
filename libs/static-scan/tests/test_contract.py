"""The shared contract suite (P1 to P11 and the exception bases) over every public function of static-scan.

Digests carry P6 and P7 goldens: `monolith_pin.pin` is registered through its whole-pin digest, with
literals made on Python 3.14 and checked here on whichever interpreter runs the suite (and on 3.9 by hand
when they were committed).
"""
import atexit
import json
import shutil
import tempfile
from pathlib import Path

import _libpath  # noqa: F401
import static_scan
from ground_rules.contract import Param, Subject, contract_tests
from ground_rules.verdict import FAIL, PASS, from_counts
from static_scan import effect_adjudication as ea
from static_scan import experiment_quarantine as eq
from static_scan import gate_command as gc
from static_scan import merge_lint as ml
from static_scan import monolith_pin as mp
from static_scan import oracle_independence as oi
from static_scan import unfalsifiable_test as ut

# One registration under one root, made once: the tree walk reads it and nothing writes to it.
ROOT = Path(tempfile.mkdtemp(prefix="static-scan-contract-"))
atexit.register(shutil.rmtree, str(ROOT), ignore_errors=True)
(ROOT / "reg.json").write_text(json.dumps({"hooks": [{"command": '/usr/bin/python3 "/opt/gate.py"'}]}),
                               encoding="utf-8")

PRODUCT = {"src/app.py": "import json\nfrom pathlib import Path\n"}
TESTS = {"tests/test_a.py": "import unittest\nclass T(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(1, 1)\n"}
EFFECTS = {"load.py": "write", "drop.py": "irreversible"}
GATES = {"pre-commit": '/usr/bin/python3 "/opt/check.py"'}
CLEAN_MERGE = "MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN UPDATE SET v = s.v WHEN NOT MATCHED BY SOURCE THEN DELETE"
SOURCE = '"""Doc."""\nTHRESHOLD = 30\n\ndef compute(value):\n    return value * 2\n'

GOLDEN_SOURCES = [
    (SOURCE, "sha256:daa506b67a49e19c6793cacfc26d9b82d8a7afcc383f8763cb23992a7f044fb9"),
    ('A, B = 1, 2\nC += 1.0\nasync def g(x, *, y=None):\n    """Doc."""\n    return [i for i in x if i] or y\n',
     "sha256:a5381e66d79e3d90c8486b3b8a8b96c2cf7a830485798992d8596ffde0d08d7f"),
]


def _digest(source):
    return mp.pin(source).digest


def _clean(found):
    return from_counts(checked=1, failed=len(found))


SUBJECTS = [
    # experiment_quarantine
    Subject("experiment_quarantine.imports_of", call=lambda files: eq.imports_of(files),
            valid=dict(files=PRODUCT), params={"files": Param("population")}),
    Subject("experiment_quarantine.check", call=lambda files, quarantined: eq.check(files, quarantined=quarantined),
            valid=dict(files=PRODUCT, quarantined=["experiment"]),
            params={"files": Param("population"), "quarantined": Param("names")},
            judge=lambda report: report.verdict),
    Subject("experiment_quarantine.assert_isolated",
            call=lambda files, quarantined: eq.assert_isolated(files, quarantined=quarantined),
            valid=dict(files=PRODUCT, quarantined=["experiment"]),
            params={"files": Param("population"), "quarantined": Param("names")}),
    # oracle_independence
    Subject("oracle_independence.faults",
            call=lambda source, allowed: oi.faults(source, allowed_top_level=allowed),
            valid=dict(source="import json\n", allowed=["json"]),
            params={"source": Param("population"), "allowed": Param("population")}, judge=_clean),
    Subject("oracle_independence.stdlib_names", call=lambda: oi.stdlib_names(), valid={}, params={}),
    # monolith_pin
    Subject("monolith_pin.pin", call=lambda source: _digest(source), valid=dict(source=SOURCE),
            params={"source": Param("parts")}, golden=GOLDEN_SOURCES),
    Subject("monolith_pin.diff", call=lambda before, after: mp.diff(mp.pin(before), mp.pin(after)),
            valid=dict(before=SOURCE, after=SOURCE),
            params={"before": Param("population"), "after": Param("population")},
            judge=lambda changes: PASS if not changes else FAIL),
    Subject("monolith_pin.assert_unchanged",
            call=lambda before, after: mp.assert_unchanged(mp.pin(before), mp.pin(after)),
            valid=dict(before=SOURCE, after=SOURCE),
            params={"before": Param("population"), "after": Param("population")}),
    # unfalsifiable_test
    Subject("unfalsifiable_test.audit", call=lambda files, names: ut.audit(files, assertion_names=names),
            valid=dict(files=TESTS, names=["assertEqual"]),
            params={"files": Param("population"), "names": Param("names")}, judge=lambda report: report.verdict),
    Subject("unfalsifiable_test.assert_falsifiable",
            call=lambda files, names: ut.assert_falsifiable(files, assertion_names=names),
            valid=dict(files=TESTS, names=["assertEqual"]),
            params={"files": Param("population"), "names": Param("names")}),
    # effect_adjudication
    Subject("effect_adjudication.adjudicate", call=lambda command, effects: ea.adjudicate(command, effects),
            valid=dict(command="report.py --day 2026-01-01", effects=EFFECTS),
            params={"command": Param("population"), "effects": Param("population")},
            permissive=lambda decision: decision[0] in ea.PERMISSIVE),
    # gate_command
    Subject("gate_command.check_commands", call=lambda entries: gc.check_commands(entries),
            valid=dict(entries=GATES), params={"entries": Param("population")}, judge=_clean),
    Subject("gate_command.harvest_commands", call=lambda text: gc.harvest_commands(text, source="reg.json"),
            valid=dict(text=json.dumps({"command": "/bin/a"})), params={"text": Param("population")}),
    Subject("gate_command.check_registration_tree", call=lambda root: gc.check_registration_tree(root),
            valid=dict(root=ROOT), params={"root": Param("population")}, judge=lambda report: report.verdict),
    Subject("gate_command.assert_live", call=lambda entries: gc.assert_live(entries),
            valid=dict(entries=GATES), params={"entries": Param("population")}),
    # merge_lint
    Subject("merge_lint.strip_noise", call=lambda sql: ml.strip_noise(sql), valid=dict(sql="select 1 -- one"),
            params={"sql": Param("population")}),
    Subject("merge_lint.lint", call=lambda statements: ml.lint(statements),
            valid=dict(statements={"load": CLEAN_MERGE}), params={"statements": Param("population")}, judge=_clean),
    Subject("merge_lint.assert_clean", call=lambda statements: ml.assert_clean(statements),
            valid=dict(statements={"load": CLEAN_MERGE}), params={"statements": Param("population")}),
]

load_tests = contract_tests(SUBJECTS, package=static_scan)
