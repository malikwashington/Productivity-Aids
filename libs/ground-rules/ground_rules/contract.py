"""The property harness: one generated unittest suite per lib, from a list of registrations.

A lib's tests/test_contract.py lists a `Subject` for each public function it judges, names which
argument carries which role, and hands the list to `contract_tests`, which returns a `load_tests`
hook. The hook generates, for every subject and argument, the properties of the consolidation spec
(section 3.3) by replacing one argument of the subject's known-good call at a time:

  P1  empty never passes                    population, names, named
  P2  non-finite is refused or unreadable   number
  P3  clock faults are unreadable           timestamp
  P4  repeated names are refused            names, named
  P5  a lone string is not a list           names
  P6  digests ignore the hash seed          subjects with golden values
  P7  digests ignore the Python version     subjects with golden values
  P8  separators are escaped                parts (every golden subject has one)
  P9  only InputError escapes on bad input  every argument with a role
  P10 the vocabulary is closed              the package's VERDICT_OF and PERMISSIVE
  P11 every public function is registered   every function in a submodule's __all__

plus test_exception_bases over the package's VERDICT_EXCEPTIONS and INPUT_EXCEPTIONS. There are no
skips: a role that does not apply generates no case.

"Not PASS" means the call raised InputError or Unsatisfied, or returned a result that `judge` maps
to a verdict other than PASS, or one that `permissive` calls not permissive. A subject with neither
judge nor permissive (a require_* or a digest) passes by returning, so for it "not PASS" means it
raised.

Cross-interpreter run (P6 and P7 under each named interpreter; a missing interpreter fails):
    python3 -m ground_rules.contract --interpreters python3.9 python3.14 (--lib NAME ... | --all)
"""
import argparse
import importlib
import inspect
import json
import math
import os
import pickle
import pkgutil
import re
import shutil
import subprocess
import sys
import types
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Callable, Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Tuple

from .errors import DuplicateName, InputError, Unsatisfied
from .verdict import PASS, UNREADABLE, VERDICTS, check_permissive, check_vocabulary

__all__ = ["Param", "ROLES", "Subject", "contract_tests", "seed_digests", "main"]

ROLES = ("population", "names", "named", "number", "timestamp", "parts")
SEEDS = ("0", "1", "2", "4294967295")


class Param(NamedTuple):
    role: str                                             # one of ROLES
    make_item: Optional[Callable[[str], object]] = None   # role "named": build an item called <name>
    name_of: Optional[Callable[[object], str]] = None     # role "named": the name of an item


class Subject(NamedTuple):
    name: str                                     # "<submodule>.<function>"
    call: Callable[..., object]                   # takes keyword arguments
    valid: Mapping                                # one known-good call; it must judge PASS or be permissive
    params: Mapping                               # argument name -> Param
    judge: Optional[Callable[[object], str]] = None         # result -> one of VERDICTS (judgements)
    permissive: Optional[Callable[[object], bool]] = None   # result -> bool (decisions)
    golden: Sequence = ()                         # digest subjects: (input, expected literal) pairs


# --- adversarial inputs (section 3.3) ------------------------------------------------------------

_DAY = 86400.0
_EMPTY = ([], {}, ())
_NON_FINITE = (float("nan"), float("inf"), float("-inf"), True, "5")
_LONE = ("abc", b"abc", {"a": 1})
_COLLISIONS = ((("a|b", "c"), ("a", "b|c")), (("a\x1fb", "c"), ("a", "b\x1fc")), ((None,), ("",)),
               ((1,), ("1",)), ((True,), (1,)), (("a@1", "2"), ("a", "1@2")))
# Sets, frozensets, mixed key types and nested sets: everything whose order can follow the hash seed.
_SAMPLE = {"set": {"pear", "fig", "apple", "kiwi", "plum"}, 7: frozenset({"x", "y", "z"}),
           "nested": [{"b", "a", "c"}, frozenset({frozenset({"q", "r"}), frozenset({"s"})})]}


def _clock_faults(subject: Subject) -> Tuple[object, ...]:
    now = subject.valid.get("now")
    base = now if isinstance(now, (int, float)) and not isinstance(now, bool) and math.isfinite(now) else 0.0
    return (float("nan"), base + 30 * _DAY, None)


def _all_bad(subject: Subject) -> Tuple[object, ...]:
    flat = tuple(part for pair in _COLLISIONS for part in pair)
    return _EMPTY + _NON_FINITE + _LONE + _clock_faults(subject) + flat


# --- running one call ----------------------------------------------------------------------------

class _Outcome(NamedTuple):
    kind: str                      # returned | input | unsatisfied | other
    value: object                  # the result, or the exception
    verdict: Optional[str] = None
    permissive: Optional[bool] = None


def _run(subject: Subject, overrides: Mapping) -> _Outcome:
    kwargs = dict(subject.valid)
    kwargs.update(overrides)
    try:
        result = subject.call(**kwargs)
    except InputError as exc:
        return _Outcome("input", exc)
    except Unsatisfied as exc:
        return _Outcome("unsatisfied", exc, verdict=exc.verdict)
    except Exception as exc:  # the property under test: nothing else may escape
        return _Outcome("other", exc)
    try:
        verdict = subject.judge(result) if subject.judge is not None else None
        allowed = bool(subject.permissive(result)) if subject.permissive is not None else None
    except Exception as exc:
        return _Outcome("other", RuntimeError("judge/permissive raised %r on %r" % (exc, result)))
    if verdict is not None and verdict not in VERDICTS:
        return _Outcome("other", RuntimeError("judge returned %r, not one of %s" % (verdict, VERDICTS)))
    return _Outcome("returned", result, verdict, allowed)


def _passes(outcome: _Outcome) -> bool:
    if outcome.kind != "returned":
        return False
    if outcome.verdict is not None:
        return outcome.verdict == PASS
    if outcome.permissive is not None:
        return outcome.permissive
    return True


def _refused_or_unreadable(subject: Subject, outcome: _Outcome) -> bool:
    if outcome.kind == "input":
        return True
    if outcome.kind == "other":
        return False
    if outcome.verdict == UNREADABLE:
        return True
    return subject.permissive is not None and (outcome.kind == "unsatisfied" or not outcome.permissive)


def _show(outcome: _Outcome) -> str:
    if outcome.kind == "returned":
        extra = (" (verdict %s)" % outcome.verdict if outcome.verdict is not None else
                 " (permissive %s)" % outcome.permissive if outcome.permissive is not None else "")
        return "returned %.200r%s" % (outcome.value, extra)
    return "raised %s: %.200s" % (type(outcome.value).__name__, outcome.value)


def _identity(value: object) -> str:
    """What makes two outputs the same for P8: type and repr, so True and 1 differ."""
    return "%s:%r" % (type(value).__name__, value)


# --- checking a registration ---------------------------------------------------------------------

def _problems(subject: Subject) -> List[str]:
    out = []
    if not isinstance(subject.name, str) or not re.match(r"^[A-Za-z_]\w*\.[A-Za-z_]\w*$", subject.name):
        out.append("name %r is not <submodule>.<function>" % (subject.name,))
    if not callable(subject.call):
        out.append("call is not callable")
    if not isinstance(subject.valid, Mapping):
        return out + ["valid is not a mapping of keyword arguments"]
    if not isinstance(subject.params, Mapping):
        return out + ["params is not a mapping of argument name to Param"]
    for arg, param in subject.params.items():
        if not isinstance(param, Param):
            out.append("params[%r] is not a Param" % arg)
            continue
        if arg not in subject.valid:
            out.append("params names %r, which the valid call does not pass" % arg)
        if param.role not in ROLES:
            out.append("params[%r] has role %r, not one of %s" % (arg, param.role, ", ".join(ROLES)))
        if param.role == "named" and not (callable(param.make_item) and callable(param.name_of)):
            out.append("params[%r] has role named but no make_item and name_of" % arg)
        if param.role in ("names", "named") and arg in subject.valid:
            try:
                if not list(subject.valid[arg]):
                    out.append("the valid %r is empty, so P4 has no name to repeat" % arg)
            except TypeError:
                out.append("the valid %r is not a sequence" % arg)
    if subject.judge is not None and subject.permissive is not None:
        out.append("judge and permissive are both set; register a judgement and a decision separately")
    if subject.golden:
        parts = [arg for arg, p in subject.params.items() if isinstance(p, Param) and p.role == "parts"]
        if len(parts) != 1:
            out.append("a golden subject needs exactly one argument with role parts, has %d" % len(parts))
        for entry in subject.golden:
            if not (isinstance(entry, tuple) and len(entry) == 2):
                out.append("golden entry %.80r is not an (input, expected) pair" % (entry,))
    return out


def _parts_arg(subject: Subject) -> str:
    return [arg for arg, p in subject.params.items() if p.role == "parts"][0]


# --- P6: a fresh interpreter per hash seed -------------------------------------------------------

_CHILD = r"""
import importlib, json, pickle, sys
payload = pickle.loads(sys.stdin.buffer.read())
if payload["seed"] == "0" and sys.flags.hash_randomization:
    sys.stderr.write("PYTHONHASHSEED=0 was not applied\n"); sys.exit(3)
if "call" in payload:
    call, valid = payload["call"], payload["valid"]
else:
    module_name, subject_name, code_at = payload["locate"]
    module = importlib.import_module(module_name)
    def found(value, depth=0):
        if hasattr(value, "call") and hasattr(value, "valid") and getattr(value, "name", None) == subject_name:
            code = getattr(value.call, "__code__", None)
            if code is not None and [code.co_filename, code.co_firstlineno] == code_at:
                return value
        if depth < 3 and isinstance(value, (list, tuple, dict)):
            for item in (value.values() if isinstance(value, dict) else value):
                hit = found(item, depth + 1)
                if hit is not None:
                    return hit
        return None
    subject = None
    for value in list(vars(module).values()):
        subject = found(value)
        if subject is not None:
            break
    if subject is None:
        sys.stderr.write("subject %s not found in %s\n" % (subject_name, module_name)); sys.exit(4)
    call, valid = subject.call, subject.valid
out = []
for value in payload["values"]:
    kwargs = dict(valid)
    kwargs[payload["arg"]] = value
    try:
        result = call(**kwargs)
    except Exception as exc:
        out.append("raises " + type(exc).__name__)
    else:
        out.append(result if isinstance(result, str) else repr(result))
sys.stdout.write(json.dumps(out))
"""


def _payload(subject: Subject, arg: str) -> dict:
    try:
        payload = {"call": subject.call, "valid": dict(subject.valid)}
        pickle.dumps(payload)
        return payload
    except Exception:  # a lambda or a closure: the child finds the Subject in its module instead
        code = getattr(subject.call, "__code__", None)
        module = getattr(subject.call, "__module__", None)
        if code is None or not module or module == "__main__":
            raise RuntimeError("cannot send %s to a subprocess: its call is neither picklable nor a "
                               "function defined in an importable module" % subject.name)
        return {"locate": [module, subject.name, [code.co_filename, code.co_firstlineno]]}


def _import_root(module_name: Optional[str]) -> Optional[str]:
    """The folder a module was imported from: its file's folder, up one level per dot in its name."""
    module = sys.modules.get(module_name) if module_name else None
    path = getattr(module, "__file__", None)
    if not path:
        return None
    root = os.path.dirname(os.path.abspath(path))
    for _ in range(module_name.count(".")):
        root = os.path.dirname(root)
    return root


def _seed_outputs(subject: Subject, values: Sequence, seeds: Sequence[str]) -> List[FrozenSet[str]]:
    """For each value, the set of outputs the subject gave under every seed."""
    arg = _parts_arg(subject)
    base = _payload(subject, arg)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    search = [os.path.abspath(p) if p else os.getcwd() for p in sys.path]
    root = _import_root(getattr(subject.call, "__module__", None))
    if root is not None:
        # The module that holds the subject goes first. Two folders on the inherited path can each hold
        # a package of one name (ground-rules and every lib have a `tests`), and the child must import
        # the one the parent did.
        search = [root] + [p for p in search if p != root]
    env["PYTHONPATH"] = os.pathsep.join(search)
    per_value: List[set] = [set() for _ in values]
    for seed in seeds:
        payload = dict(base, seed=str(seed), arg=arg, values=list(values))
        env["PYTHONHASHSEED"] = str(seed)
        # Not -I: isolated mode ignores PYTHONHASHSEED and PYTHONPATH, so the seed would not apply.
        # -s and an environment stripped of other PYTHON* variables keep the child clean instead.
        done = subprocess.run([sys.executable, "-B", "-s", "-c", _CHILD], input=pickle.dumps(payload),
                              capture_output=True, env=env, timeout=120)
        if done.returncode != 0:
            raise RuntimeError("seed %s: the subprocess for %s failed: %s"
                               % (seed, subject.name, done.stderr.decode("utf-8", "replace")[-1500:]))
        for index, output in enumerate(json.loads(done.stdout.decode("utf-8"))):
            per_value[index].add(output)
    return [frozenset(found) for found in per_value]


def seed_digests(subject: Subject, value: object, *, seeds: Sequence[str] = SEEDS) -> FrozenSet[str]:
    """The distinct outputs of the subject for `value` (in its parts argument), one interpreter per
    seed. More than one means the digest follows the hash seed."""
    return _seed_outputs(subject, [value], seeds)[0]


# --- generating the suite ------------------------------------------------------------------------

def _method_name(text: str) -> str:
    return re.sub(r"\W", "_", text)


def _subject_methods(subject: Subject) -> Dict[str, Callable]:
    methods: Dict[str, Callable] = {}
    problems = _problems(subject)

    def well_formed(self):
        if problems:
            self.fail("harness error in %s: %s" % (subject.name, "; ".join(problems)))
    methods["test_subject_is_well_formed"] = well_formed
    if problems:
        return methods

    def valid_call(self):
        outcome = _run(subject, {})
        if not _passes(outcome):
            self.fail("harness error: the valid call of %s must pass, but it %s" % (subject.name, _show(outcome)))
    methods["test_valid_call_passes"] = valid_call

    def case(arg, inputs, accept, requirement):
        def test(self):
            for bad in inputs:
                with self.subTest(argument=arg, input=bad):
                    outcome = _run(subject, {arg: bad})
                    if not accept(outcome):
                        self.fail("%s(%s=%.120r) %s; required: %s"
                                  % (subject.name, arg, bad, _show(outcome), requirement))
        return test

    for arg, param in subject.params.items():
        role = param.role
        if role in ("population", "names", "named"):
            methods["test_P1_empty_never_passes__" + _method_name(arg)] = case(
                arg, _EMPTY, lambda o: o.kind != "other" and not _passes(o), "not PASS")
        if role == "number":
            methods["test_P2_non_finite_is_refused__" + _method_name(arg)] = case(
                arg, _NON_FINITE, lambda o: _refused_or_unreadable(subject, o), "InputError or UNREADABLE")
        if role == "timestamp":
            methods["test_P3_clock_faults_are_unreadable__" + _method_name(arg)] = case(
                arg, _clock_faults(subject), lambda o: _refused_or_unreadable(subject, o),
                "InputError, UNREADABLE or not permissive")
        repeats: List[object] = []
        if role in ("names", "named"):
            items = list(subject.valid[arg])
            repeats = [items + [items[0]]]
            if role == "named":
                try:
                    twin = param.make_item(param.name_of(items[0]))
                except Exception as exc:
                    def broken(self, arg=arg, exc=exc):
                        self.fail("harness error in %s: make_item/name_of for %r raised %r" % (subject.name, arg, exc))
                    methods["test_P4_repeated_names_are_refused__" + _method_name(arg)] = broken
                    continue
                repeats += [items + [twin], [twin] + items]
            methods["test_P4_repeated_names_are_refused__" + _method_name(arg)] = case(
                arg, repeats, lambda o: o.kind == "input" and isinstance(o.value, DuplicateName), "DuplicateName")
        if role == "names":
            methods["test_P5_a_lone_string_is_not_a_list__" + _method_name(arg)] = case(
                arg, _LONE, lambda o: o.kind == "input", "LoneString or InputError")
        if role == "parts":
            methods["test_P8_separators_are_escaped__" + _method_name(arg)] = _p8(subject, arg)
        methods["test_P9_only_input_error_escapes__" + _method_name(arg)] = case(
            arg, _all_bad(subject) + tuple(repeats), lambda o: o.kind != "other", "only InputError escapes")

    if subject.golden:
        def p6(self):
            values = [entry[0] for entry in subject.golden] + [_SAMPLE]
            for value, found in zip(values, _seed_outputs(subject, values, SEEDS)):
                with self.subTest(input=value):
                    if len(found) != 1:
                        self.fail("%s(%.120r) differs by hash seed: %s" % (subject.name, value, sorted(found)))
        methods["test_P6_digests_ignore_the_hash_seed"] = p6

        def p7(self):
            arg = _parts_arg(subject)
            for value, expected in subject.golden:
                with self.subTest(input=value):
                    outcome = _run(subject, {arg: value})
                    if outcome.kind != "returned" or _identity(outcome.value) != _identity(expected):
                        self.fail("%s(%.120r) %s; the committed literal is %r"
                                  % (subject.name, value, _show(outcome), expected))
        methods["test_P7_digests_ignore_the_python_version"] = p7
    return methods


def _p8(subject: Subject, arg: str) -> Callable:
    def test(self):
        for left, right in _COLLISIONS:
            with self.subTest(left=left, right=right):
                a, b = _run(subject, {arg: left}), _run(subject, {arg: right})
                if "other" in (a.kind, b.kind):
                    self.fail("%s: %s / %s" % (subject.name, _show(a), _show(b)))
                if a.kind == b.kind == "returned" and _identity(a.value) == _identity(b.value):
                    self.fail("%s gives the same output for %r and %r: %.120r" % (subject.name, left, right, a.value))
    return test


def _submodules(package: types.ModuleType) -> Dict[str, types.ModuleType]:
    found = {}
    for name in getattr(package, "__all__", ()):
        value = getattr(package, name, None)
        if isinstance(value, types.ModuleType):
            found[name] = value
    for info in pkgutil.iter_modules(getattr(package, "__path__", None) or []):
        if not info.name.startswith("_") and info.name not in found:
            found[info.name] = importlib.import_module("%s.%s" % (package.__name__, info.name))
    return found


def _exported_strings(module: types.ModuleType) -> List[str]:
    return [getattr(module, name) for name in getattr(module, "__all__", ())
            if name.isupper() and isinstance(getattr(module, name, None), str)]


def _package_methods(package: types.ModuleType, subjects: Sequence[Subject], exempt: Mapping) -> Dict[str, Callable]:
    def p10(self):
        problems = []
        submodules = sorted(_submodules(package).items())
        every_state = [state for _, module in submodules for state in _exported_strings(module)]
        package_declares = hasattr(package, "VERDICT_OF") or hasattr(package, "PERMISSIVE")
        for label, module in [("<package>", package)] + submodules:
            derived = every_state if module is package else _exported_strings(module)
            # STATES, when declared, replaces the derived list; STATES = () says "no states here".
            states = list(module.STATES) if hasattr(module, "STATES") else derived
            declares = hasattr(module, "VERDICT_OF") or hasattr(module, "PERMISSIVE")
            if module is not package and states and not declares and not package_declares:
                problems.append("%s exports states %s but declares neither VERDICT_OF nor PERMISSIVE; map "
                                "them, or declare STATES = () if these constants are not states"
                                % (label, ", ".join(map(repr, states))))
            if hasattr(module, "VERDICT_OF"):
                try:
                    check_vocabulary(module.VERDICT_OF, states=states)
                except InputError as exc:
                    problems.append("%s: %s" % (label, exc))
            if hasattr(module, "PERMISSIVE"):
                try:
                    check_permissive(module.PERMISSIVE, actions=list(module.ACTIONS) if hasattr(module, "ACTIONS") else states)
                except InputError as exc:
                    problems.append("%s: %s" % (label, exc))
        if problems:
            self.fail("; ".join(problems))

    def p11(self):
        public, problems = {}, []
        for sub_name, module in sorted(_submodules(package).items()):
            if not hasattr(module, "__all__"):
                problems.append("submodule %s has no __all__, so its public functions cannot be checked" % sub_name)
                continue
            for name in module.__all__:
                value = getattr(module, name, None)
                if value is None and not hasattr(module, name):
                    problems.append("%s.__all__ names %s, which does not exist" % (sub_name, name))
                elif inspect.isfunction(value) or inspect.isbuiltin(value):
                    public["%s.%s" % (sub_name, name)] = value
        registered = {s.name for s in subjects}
        for name in sorted(public):
            if name not in registered and name not in exempt:
                problems.append("%s is neither a Subject nor exempt with a reason" % name)
        for name in sorted(registered - set(public)):
            problems.append("Subject %s names no public function" % name)
        for name in sorted(exempt):
            reason = exempt[name]
            if not isinstance(reason, str) or not reason.strip():
                problems.append("exempt %s needs a non-empty reason" % name)
            if name not in public:
                problems.append("exempt %s names no public function" % name)
            elif name in registered:
                problems.append("%s is both a Subject and exempt" % name)
        if problems:
            self.fail("; ".join(problems))

    def exception_bases(self):
        problems = []
        declared = {}
        for attr, base in (("VERDICT_EXCEPTIONS", Unsatisfied), ("INPUT_EXCEPTIONS", InputError)):
            if not hasattr(package, attr):
                problems.append("the package does not declare %s" % attr)
                continue
            for cls in getattr(package, attr):
                declared[cls] = attr
                if not (isinstance(cls, type) and issubclass(cls, base)):
                    problems.append("%s: %r is not a %s subclass" % (attr, cls, base.__name__))
        for sub_name, module in sorted(_submodules(package).items()):
            for name in getattr(module, "__all__", ()):
                value = getattr(module, name, None)
                if isinstance(value, type) and issubclass(value, BaseException) and value not in declared:
                    problems.append("%s.%s is in neither VERDICT_EXCEPTIONS nor INPUT_EXCEPTIONS" % (sub_name, name))
        if problems:
            self.fail("; ".join(problems))

    return {"test_P10_vocabulary_is_closed": p10, "test_P11_every_public_function_is_registered": p11,
            "test_exception_bases": exception_bases}


def contract_tests(subjects: Sequence[Subject], *, package: types.ModuleType,
                   exempt: Mapping = {}) -> Callable[..., unittest.TestSuite]:
    """A `load_tests` hook running every property over `subjects` and `package`.

    Assign it to `load_tests` in tests/test_contract.py. The module's own TestCase classes still run.
    """
    module_name = sys._getframe(1).f_globals.get("__name__", __name__)
    subjects, exempt = list(subjects), dict(exempt)

    def load_tests(loader: unittest.TestLoader, standard_tests: unittest.TestSuite, pattern=None) -> unittest.TestSuite:
        suite = unittest.TestSuite()
        suite.addTests(standard_tests)
        used = set()
        for subject in subjects:
            base = "TestContract_" + _method_name(str(subject.name))
            name, n = base, 2
            while name in used:
                name, n = "%s_%d" % (base, n), n + 1
            used.add(name)
            cls = type(name, (unittest.TestCase,), dict(_subject_methods(subject), __module__=module_name))
            suite.addTests(loader.loadTestsFromTestCase(cls))
        package_cls = type("TestContractPackage_" + _method_name(package.__name__), (unittest.TestCase,),
                           dict(_package_methods(package, subjects, exempt), __module__=module_name))
        suite.addTests(loader.loadTestsFromTestCase(package_cls))
        return suite
    return load_tests


# --- cross-interpreter CLI -----------------------------------------------------------------------

def _registry(start: Path) -> Tuple[Path, Dict[str, dict]]:
    for folder in [start] + list(start.parents):
        if (folder / "registry.json").is_file():
            return folder, json.loads((folder / "registry.json").read_text(encoding="utf-8"))["modules"]
    raise InputError("no registry.json at or above %s" % start)


def all_contract_libs(root: Path, modules: Dict[str, dict]) -> List[str]:
    """What --all runs: ground-rules and every module depending on it that carries
    tests/test_contract.py. A tool that merely depends on ground-rules has no contract suite, and
    picking it would fail every run."""
    return sorted(n for n, m in modules.items()
                  if (n == "ground-rules" or "ground-rules" in m["depends_on"])
                  and (root / m["path"] / "tests" / "test_contract.py").is_file())


def _run_under(interpreter: str, lib_dir: Path) -> Tuple[bool, str]:
    tests = lib_dir / "tests"
    if not (tests / "test_contract.py").is_file():
        return False, "no tests/test_contract.py"
    top = lib_dir if (tests / "__init__.py").is_file() else tests
    done = subprocess.run([interpreter, "-B", "-m", "unittest", "discover", "-s", str(tests), "-t", str(top),
                           "-p", "test_contract.py", "-k", "test_P6_", "-k", "test_P7_"],
                          cwd=str(lib_dir), capture_output=True, text=True)
    out = (done.stdout + done.stderr).strip()
    ran = re.search(r"^Ran (\d+) tests?", out, re.M)
    # unittest exits 5 when nothing matched: a lib with no digest subject has nothing to compare.
    ok = done.returncode == 0 or (done.returncode == 5 and ran is not None and ran.group(1) == "0")
    return ok, "\n".join(out.splitlines()[-12:])


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m ground_rules.contract",
                                     description="Rerun P6 and P7 under each named interpreter.")
    parser.add_argument("--interpreters", nargs="+", required=True, metavar="PYTHON")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--lib", nargs="+", metavar="NAME", help="registered lib names")
    which.add_argument("--all", action="store_true", help="ground-rules and every lib that depends on it and has tests/test_contract.py")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        root, modules = _registry(Path(__file__).resolve().parent)
    except (InputError, OSError, ValueError, KeyError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if args.all:
        names = all_contract_libs(root, modules)
    else:
        names = list(args.lib)
        unknown = [n for n in names if n not in modules]
        if unknown:
            print("error: not registered: %s" % ", ".join(unknown), file=sys.stderr)
            return 2
    failed = 0
    for interpreter in args.interpreters:
        path = shutil.which(interpreter)
        if path is None:
            print("FAIL %s: interpreter not found (a named interpreter that is missing is a failure)" % interpreter)
            failed += 1
            continue
        for name in names:
            ok, detail = _run_under(path, root / modules[name]["path"])
            print("%s %s %s" % ("ok  " if ok else "FAIL", interpreter, name))
            if not ok:
                print(detail)
                failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
