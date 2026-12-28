"""ground_rules.contract: the harness must be able to fail, and ground-rules passes its own contract.

Each test_property_P<n>_catches_broken_fake runs contract_tests over a fake package whose one
function breaks exactly that property, and requires the generated suite to report it. A property
that stays green against broken code proves nothing.
"""
import contextlib
import hashlib
import io
import types
import unittest

import _libpath  # noqa: F401
import ground_rules
from ground_rules import canonical as cn
from ground_rules import require as rq
from ground_rules import verdict as vd
from ground_rules.contract import ROLES, Param, Subject, contract_tests, seed_digests
from ground_rules.contract import main as contract_main
from ground_rules.errors import EmptyInput
from ground_rules.verdict import FAIL, PASS, UNREADABLE


def _package(name, functions, **constants):
    """A fake lib: package `name` with one submodule `m` exporting `functions` and `constants`."""
    sub = types.ModuleType(name + ".m")
    for fn in functions:
        setattr(sub, fn.__name__, fn)
    for key, value in constants.items():
        setattr(sub, key, value)
    sub.__all__ = [fn.__name__ for fn in functions] + [k for k in constants if k != "VERDICT_OF"]
    package = types.ModuleType(name)
    package.m = sub
    package.__all__ = ["m"]
    package.VERDICT_EXCEPTIONS = ()
    package.INPUT_EXCEPTIONS = ()
    return package


def _failures(subjects, package, exempt=None):
    """(id, message) for every failing or erroring case of the generated suite."""
    hook = contract_tests(subjects, package=package, exempt=exempt or {})
    suite = hook(unittest.defaultTestLoader, unittest.TestSuite(), None)
    result = unittest.TestResult()
    suite.run(result)
    return [(test.id(), message) for test, message in result.failures + result.errors]


# --- fakes: each breaks one property ------------------------------------------------------------

def sound_check(names, threshold, at, now):
    """Keeps every rule: refuses bad names and numbers, and reads a clock fault as unreadable."""
    rq.require_names(names, what="names")
    rq.require_finite(threshold, what="threshold")
    return UNREADABLE if rq.time_fault(at, now=now) else PASS


SOUND = Subject("m.sound_check", call=sound_check,
                valid=dict(names=["a", "b"], threshold=1.0, at=900.0, now=1000.0),
                params={"names": Param("names"), "threshold": Param("number"), "at": Param("timestamp")},
                judge=lambda verdict: verdict)


def p1_vacuous(items):
    """Every item ok -- and so is no item at all."""
    items = rq.require_sequence_not_str(items, what="items")
    return PASS if all(item == "ok" for item in items) else FAIL


def p2_within(value, limit=10.0):
    """NaN > limit is False, so NaN reads as within."""
    return FAIL if value > limit else PASS


def p3_fresh(at, now):
    """A timestamp in the future is younger than any age limit."""
    return PASS if now - at < 3600 else FAIL


def p4_last_wins(results):
    """Results keyed by name: a repeated name silently replaces the first."""
    by_name = dict(rq.require_nonempty(results, what="results"))
    return vd.worst(by_name.values())


def p5_iterates(names):
    """list("abc") is three names."""
    if not names:
        raise EmptyInput("no names")
    rq.require_unique_names(list(names), what="names")
    return PASS


def p6_set_order(value):
    """Hashes a set in iteration order, which follows the hash seed."""
    if isinstance(value, (set, frozenset)):
        value = list(value)
    return "sha256:" + hashlib.sha256(repr(value).encode("utf-8")).hexdigest()


def p7_digest(value):
    return cn.digest(value)


def p8_pipe_join(parts):
    """Joins with | and so collides ("a|b", "c") with ("a", "b|c")."""
    parts = rq.require_sequence_not_str(parts, what="parts")
    return "sha256:" + hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).hexdigest()


def p9_len(items):
    """len() of a float raises TypeError, not InputError."""
    if len(items) == 0:
        raise EmptyInput("no items")
    return PASS


def p10_decide(items):
    rq.require_nonempty(items, what="items")
    return "allowed"


def unregistered_helper(value):
    return value


SET_OF_NAMES = frozenset({"alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta"})
P6_SUBJECT = Subject("m.p6_set_order", call=p6_set_order, valid=dict(value=["x"]),
                     params={"value": Param("parts")}, golden=[(SET_OF_NAMES, "sha256:recorded-elsewhere")])
DIGEST_SUBJECT = Subject("canonical.digest", call=cn.digest, valid=dict(value={"a": 1}),
                         params={"value": Param("parts")},
                         golden=[({"a": 1}, "sha256:015abd7f5cc57a2dd94b7590f04ad8084273905ee33ec5cebeae62276a97f862")])


class TestHarnessCanFail(unittest.TestCase):
    def assertCaught(self, number, subjects, package, exempt=None):
        failures = _failures(subjects, package, exempt)
        marker = "test_P%d_" % number
        self.assertTrue(any(marker in test_id for test_id, _ in failures),
                        "P%d did not fail; failures were: %s" % (number, [i for i, _ in failures]))
        return failures

    def test_a_sound_fake_passes_every_property(self):
        """Without this, a harness that fails everything would pass every test below."""
        self.assertEqual(_failures([SOUND], _package("fake", [sound_check])), [])

    def test_property_P1_catches_broken_fake(self):
        self.assertCaught(1, [Subject("m.p1_vacuous", call=p1_vacuous, valid=dict(items=["ok"]),
                                      params={"items": Param("population")}, judge=lambda v: v)],
                          _package("fake", [p1_vacuous]))

    def test_property_P2_catches_broken_fake(self):
        self.assertCaught(2, [Subject("m.p2_within", call=p2_within, valid=dict(value=1.0),
                                      params={"value": Param("number")}, judge=lambda v: v)],
                          _package("fake", [p2_within]))

    def test_property_P3_catches_broken_fake(self):
        self.assertCaught(3, [Subject("m.p3_fresh", call=p3_fresh, valid=dict(at=900.0, now=1000.0),
                                      params={"at": Param("timestamp")}, judge=lambda v: v)],
                          _package("fake", [p3_fresh]))

    def test_property_P4_catches_broken_fake(self):
        self.assertCaught(4, [Subject("m.p4_last_wins", call=p4_last_wins, valid=dict(results=[("r", PASS)]),
                                      params={"results": Param("named", make_item=lambda n: (n, FAIL),
                                                               name_of=lambda r: r[0])},
                                      judge=lambda v: v)],
                          _package("fake", [p4_last_wins]))

    def test_property_P5_catches_broken_fake(self):
        self.assertCaught(5, [Subject("m.p5_iterates", call=p5_iterates, valid=dict(names=["a", "b"]),
                                      params={"names": Param("names")}, judge=lambda v: v)],
                          _package("fake", [p5_iterates]))

    def test_property_P6_catches_broken_fake(self):
        self.assertCaught(6, [P6_SUBJECT], _package("fake", [p6_set_order]))

    def test_property_P7_catches_broken_fake(self):
        self.assertCaught(7, [Subject("m.p7_digest", call=p7_digest, valid=dict(value={"a": 1}),
                                      params={"value": Param("parts")},
                                      golden=[({"a": 1}, "sha256:not-what-it-returns")])],
                          _package("fake", [p7_digest]))

    def test_property_P8_catches_broken_fake(self):
        self.assertCaught(8, [Subject("m.p8_pipe_join", call=p8_pipe_join, valid=dict(parts=["a", "b"]),
                                      params={"parts": Param("parts")})],
                          _package("fake", [p8_pipe_join]))

    def test_property_P9_catches_broken_fake(self):
        self.assertCaught(9, [Subject("m.p9_len", call=p9_len, valid=dict(items=["x"]),
                                      params={"items": Param("population")}, judge=lambda v: v)],
                          _package("fake", [p9_len]))

    def test_property_P10_catches_broken_fake(self):
        package = _package("fake", [p10_decide], ALLOWED="allowed", DENIED="denied",
                           VERDICT_OF={"allowed": PASS})
        self.assertCaught(10, [Subject("m.p10_decide", call=p10_decide, valid=dict(items=["x"]),
                                       params={"items": Param("population")},
                                       permissive=lambda action: action == "allowed")], package)

    def test_property_P10_catches_states_with_no_vocabulary(self):
        """A lib that exports states but never declares VERDICT_OF or PERMISSIVE escapes the mapping."""
        package = _package("fake", [sound_check], FRESH="fresh", STALE="stale")
        failures = self.assertCaught(10, [SOUND], package)
        self.assertTrue(any("VERDICT_OF" in message and "STATES = ()" in message for _, message in failures), failures)

    def test_p10_opt_out_with_empty_states(self):
        """A submodule whose upper-case strings are not states says so with STATES = ()."""
        package = _package("fake", [sound_check], ALGORITHM="sha256")
        package.m.STATES = ()
        self.assertEqual(_failures([SOUND], package), [])

    def test_property_P11_catches_broken_fake(self):
        self.assertCaught(11, [SOUND], _package("fake", [sound_check, unregistered_helper]))

    def test_unregistered_public_function_fails(self):
        failures = self.assertCaught(11, [SOUND], _package("fake", [sound_check, unregistered_helper]))
        self.assertTrue(any("m.unregistered_helper" in message for _, message in failures))
        self.assertEqual(_failures([SOUND], _package("fake", [sound_check, unregistered_helper]),
                                   exempt={"m.unregistered_helper": "returns its argument; nothing to judge"}), [])

    def test_exempt_needs_a_reason(self):
        for reason in ("", "   ", None):
            with self.subTest(reason=reason):
                failures = _failures([SOUND], _package("fake", [sound_check, unregistered_helper]),
                                     exempt={"m.unregistered_helper": reason})
                self.assertTrue(any("m.unregistered_helper" in message for _, message in failures), failures)

    def test_seed_digests_differ_is_caught(self):
        self.assertGreater(len(seed_digests(P6_SUBJECT, SET_OF_NAMES)), 1)
        self.assertEqual(len(seed_digests(DIGEST_SUBJECT, {"s": SET_OF_NAMES, 1: frozenset({"x", "y"})})), 1)

    def test_seed_run_imports_the_module_the_parent_imported_not_a_namesake(self):
        """Two folders on the path can each hold a package of one name; the child must use the parent's."""
        import os
        import sys
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            other, mine = Path(tmp, "other"), Path(tmp, "mine")
            for folder, marker in ((other, "namesake"), (mine, "mine")):
                (folder / "clashpkg").mkdir(parents=True)
                (folder / "clashpkg" / "__init__.py").write_text("")
                (folder / "clashpkg" / "subjects.py").write_text(
                    "from ground_rules.contract import Param, Subject\n"
                    "SUBJECT = Subject('m.f', call=lambda parts: %r + repr(list(parts)), valid=dict(parts=(1,)),\n"
                    "                  params={'parts': Param('parts')})\n" % marker)
            saved_path, saved_modules = list(sys.path), set(sys.modules)
            try:
                sys.path.insert(0, str(mine))
                import clashpkg.subjects as subjects
                self.assertEqual(Path(subjects.__file__).resolve().parent.parent, mine.resolve())
                sys.path[:] = [str(other)] + [p for p in saved_path if p != str(mine)] + [str(mine)]
                self.assertEqual(seed_digests(subjects.SUBJECT, (1, 2), seeds=("0", "1")),
                                 frozenset({"mine[1, 2]"}))
            finally:
                sys.path[:] = saved_path
                for name in set(sys.modules) - saved_modules:
                    del sys.modules[name]

    def test_missing_interpreter_fails(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = contract_main(["--interpreters", "python-that-is-not-installed-9.9", "--lib", "ground-rules"])
        self.assertEqual(code, 1)
        self.assertIn("python-that-is-not-installed-9.9", out.getvalue() + err.getvalue())

    def test_all_selects_only_libs_with_a_contract_suite(self):
        """I6: --all once picked every module depending on ground-rules, tools included, so it could never
        pass; it now picks those that carry tests/test_contract.py."""
        from pathlib import Path
        from ground_rules import contract
        root, modules = contract._registry(Path(contract.__file__).resolve().parent)
        names = contract.all_contract_libs(root, modules)
        self.assertIn("ground-rules", names)
        self.assertNotIn("llm-eval", names)
        for name in names:
            self.assertTrue((root / modules[name]["path"] / "tests" / "test_contract.py").is_file(), name)
        self.assertEqual(names, sorted(names))

    def test_valid_call_must_pass(self):
        """A Subject whose known-good call does not judge PASS would make every property vacuous."""
        failures = _failures([Subject("m.sound_check", call=sound_check,
                                      valid=dict(names=["a"], threshold=1.0, at=5000.0, now=1000.0),
                                      params={"names": Param("names")}, judge=lambda v: v)],
                             _package("fake", [sound_check]))
        self.assertTrue(any("test_valid_call_passes" in test_id for test_id, _ in failures), failures)

    def test_a_malformed_subject_is_a_harness_error(self):
        for bad in (Subject("m.sound_check", call=sound_check, valid=dict(names=["a"]),
                            params={"missing": Param("names")}, judge=lambda v: v),
                    Subject("m.sound_check", call=sound_check, valid=dict(names=["a"]),
                            params={"names": Param("not-a-role")}, judge=lambda v: v),
                    Subject("m.sound_check", call=sound_check, valid=dict(names=["a"]),
                            params={"names": Param("named")}, judge=lambda v: v)):
            with self.subTest(bad=bad.params):
                failures = _failures([bad], _package("fake", [sound_check]))
                self.assertTrue(any("well_formed" in test_id for test_id, _ in failures), failures)

    def test_a_make_item_that_raises_is_a_failure_not_a_crash(self):
        subject = Subject("m.p4_last_wins", call=p4_last_wins, valid=dict(results=[("r", PASS)]),
                          params={"results": Param("named", make_item=lambda n: 1 / 0, name_of=lambda r: r[0])},
                          judge=lambda v: v)
        failures = _failures([subject], _package("fake", [p4_last_wins]))
        self.assertTrue(any("test_P4_" in test_id and "make_item" in message for test_id, message in failures), failures)

    def test_roles_are_the_specified_six(self):
        self.assertEqual(ROLES, ("population", "names", "named", "number", "timestamp", "parts"))



# --- ground-rules' own contract ------------------------------------------------------------------

def _nonempty(result):
    """A require_* that legitimately returns an empty tuple has judged nothing, which is not a pass."""
    return PASS if result else vd.INCONCLUSIVE


def _usable(fault):
    return PASS if fault is None else UNREADABLE


# Made by hand from the encoding rules, not by ground_rules.canonical (test_canonical has the same).
GOLDEN_DIGEST = [
    ({"name": "José", "a": [1, {"b": 2.0}]}, "sha256:2c5ca0300ab743069b7c5bcbea3e91892753a699abad149a4e56b86fa207a8ef"),
    ({1: "x", "tags": {"b", "a"}}, "sha256:8df293449807527c1c29efaaafa21fe1328fefbdb1999d181772c5404dfd6be7"),
    ([], "sha256:4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"),
]
# unify_numbers=True: the integral float reads as the int, the literal recorded before X1.
GOLDEN_DIGEST_UNIFIED = [
    ({"name": "José", "a": [1, {"b": 2.0}]}, "sha256:c55178f2fc1f35377a361213b429a635c9298bf25376bc80459e2b6bed4d0054"),
]
GOLDEN_PARTS = [
    (["a|b", None, 7, True, "é"], "sha256:c80a6dfca930bae2492f4733fbcac5d5e2b5a0e843ec071c699b1d921c71b741"),
    ([], "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
]
GOLDEN_BYTES = [(b"abc", "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")]
GOLDEN_ESCAPE = [(["a|b", "c\\d"], "a\\|b|c\\\\d"), (["", "|"], "|\\|")]

SUBJECTS = [
    Subject("canonical.canonical", call=cn.canonical, valid=dict(value={"a": 1}), params={"value": Param("parts")}),
    Subject("canonical.encode", call=cn.encode, valid=dict(value={"a": 1}), params={"value": Param("parts")}),
    Subject("canonical.digest", call=cn.digest, valid=dict(value={"a": 1}), params={"value": Param("parts")},
            golden=GOLDEN_DIGEST),
    Subject("canonical.digest", call=lambda value: cn.digest(value, unify_numbers=True), valid=dict(value={"a": 1}),
            params={"value": Param("parts")}, golden=GOLDEN_DIGEST_UNIFIED),
    Subject("canonical.bytes_digest", call=cn.bytes_digest, valid=dict(data=b"abc"), params={"data": Param("parts")},
            golden=GOLDEN_BYTES),
    Subject("canonical.encode_parts", call=cn.encode_parts, valid=dict(parts=["a", 1]),
            params={"parts": Param("parts")}),
    Subject("canonical.parts_digest", call=cn.parts_digest, valid=dict(parts=["a", 1]),
            params={"parts": Param("parts")}, golden=GOLDEN_PARTS),
    Subject("canonical.escape_join", call=cn.escape_join, valid=dict(parts=["a", "b"], sep="|"),
            params={"parts": Param("parts")}, golden=GOLDEN_ESCAPE),
    Subject("require.require_nonempty", call=rq.require_nonempty, valid=dict(items=[1], what="items"),
            params={"items": Param("population")}),
    Subject("require.require_finite", call=rq.require_finite, valid=dict(value=1.5, what="value"),
            params={"value": Param("number")}),
    Subject("require.require_finite_or_none", call=rq.require_finite_or_none, valid=dict(value=1.5, what="value"),
            params={"value": Param("number")}),
    Subject("require.require_count", call=rq.require_count, valid=dict(value=3, what="value", minimum=1),
            params={"value": Param("number")}),
    Subject("require.require_sequence_not_str", call=rq.require_sequence_not_str, valid=dict(value=["a"], what="v"),
            params={"value": Param("population")}, judge=_nonempty),
    Subject("require.require_unique_names", call=rq.require_unique_names, valid=dict(items=["a", "b"], what="names"),
            params={"items": Param("named", make_item=str, name_of=str)}, judge=_nonempty),
    Subject("require.require_names", call=rq.require_names, valid=dict(value=["a", "b"], what="names"),
            params={"value": Param("names")}),
    Subject("require.time_fault", call=rq.time_fault, valid=dict(at=900.0, now=1000.0),
            params={"at": Param("timestamp")}, judge=_usable),
    Subject("verdict.worst", call=vd.worst, valid=dict(verdicts=[PASS, PASS]),
            params={"verdicts": Param("population")}, judge=lambda verdict: verdict),
    Subject("verdict.from_counts", call=vd.from_counts, valid=dict(checked=2, failed=0, unreadable=0),
            params={"checked": Param("number"), "failed": Param("number"), "unreadable": Param("number")},
            judge=lambda verdict: verdict),
]
EXEMPT = {
    "verdict.exit_code": "one verdict in, one exit code out; pinned by test_exit_code_only_pass_is_zero",
    "verdict.check_vocabulary": "it is property P10; test_property_P10_catches_broken_fake proves it fails",
    "verdict.check_permissive": "it is property P10's decision half; pinned in test_verdict",
    "canonical.file_digest": "reads a path; test_file_digest_matches_bytes_digest pins it against bytes_digest",
    "contract.contract_tests": "the harness itself; the broken fakes above prove each property can fail",
    "contract.seed_digests": "P6's engine; pinned by test_seed_digests_differ_is_caught",
    "contract.main": "the cross-interpreter CLI; pinned by test_missing_interpreter_fails",
}
load_tests = contract_tests(SUBJECTS, package=ground_rules, exempt=EXEMPT)


if __name__ == "__main__":
    unittest.main()
