# ground-rules

The rules every kit lib shares, so no lib re-derives them. Package `ground_rules`, no dependencies, standard library only.

| Submodule | What it holds |
|---|---|
| `errors` | `InputError` (a ValueError: bad input, exit 2) and its subclasses `EmptyInput`, `NonFinite`, `DuplicateName` (`.names`), `LoneString`, `NotCanonical`; `Unsatisfied` (not a ValueError: a requirement failed, exit 1), carrying `verdict` and `result` |
| `require` | `require_nonempty`, `require_finite`, `require_finite_or_none`, `require_count`, `require_sequence_not_str`, `require_unique_names`, `require_names`, `time_fault` |
| `verdict` | `PASS`, `INCONCLUSIVE`, `UNREADABLE`, `FAIL` (in `VERDICTS`, ascending severity); `worst`, `from_counts`, `exit_code`, `check_vocabulary`, `check_permissive` |
| `canonical` | `canonical`, `encode`, `digest` (`"sha256:<hex>"`; each takes `unify_numbers=False`), `bytes_digest`, `encode_parts`, `parts_digest`, `escape_join` |
| `contract` | the property harness (`Subject`, `Param`, `ROLES`, `contract_tests`, `seed_digests`) and the cross-interpreter CLI. Test support: `ground_rules/__init__.py` does not import it |

A lib never prints, logs or exits. It raises `InputError` when the caller can fix the problem by changing the input, and `Unsatisfied` when the world is not as required. Nothing defaults to PASS: empty, non-finite, repeated, lone-string or unreadable input never gives PASS or a permissive action.

`canonical` was new-v3's `canonical_json`. The module docstring lists what changed: key collisions raise, defaults compare type, sets sort by encoded bytes, non-scalar keys are refused, `drop`, and algorithm-prefixed digests. Those changes alter its old digests, which had no consumers.

An integral float keeps its type: `1.0` encodes as `1.0` and `1` as `1`, so they digest differently. A contract value's type is part of the value, so a contract that changes `1` to `1.0` has changed (Malik's decision, 2026-12-26). A float's text is `float.__repr__`, the shortest repr that round trips, which every supported Python gives alike. Pass `unify_numbers=True` to `canonical`, `encode` or `digest` to read an integral float as the int instead, in values and mapping keys at every depth; use it where numbers are quantities, not declared values. Without an integral float in the input, the flag changes no byte. `encode_parts` refuses floats altogether, so it has no flag. Bools stay distinct from ints and non-finite values are refused either way. So is `-0.0`: by default it encodes as `-0.0` and digests apart from `0` and `0.0`; with `unify_numbers=True` it is integral and reads as `0`. An int of more than 4300 digits (a value, a mapping key or a part) is refused with `InputError` by the kit's own limit, the same on every interpreter, whatever its int-to-str limit.

## The contract suite

Every lib has `tests/test_contract.py`, holding only registrations:

```python
from ground_rules.contract import Subject, Param, contract_tests
SUBJECTS = [Subject("<submodule>.<function>", call=..., valid=dict(...), params={"arg": Param("names")},
                    judge=lambda result: result.verdict)]
load_tests = contract_tests(SUBJECTS, package=<pkg>, exempt={"<submodule>.<function>": "<reason>"})
```

The harness generates properties P1 to P11 of the consolidation spec (section 3.3), plus `test_exception_bases`. That test needs `VERDICT_EXCEPTIONS` and `INPUT_EXCEPTIONS` declared in the package `__init__`. A submodule's states are the upper-case str constants in its `__all__`. Every submodule that exports any must declare `VERDICT_OF` (state to verdict) or `PERMISSIVE` (the permissive actions), unless the package `__init__` declares one for the whole lib; otherwise P10 fails. `STATES`, when declared, replaces the derived list (and `ACTIONS` the action list for `PERMISSIVE`). A submodule whose upper-case strings are not states (an algorithm name, say) opts out with `STATES = ()`. ground-rules' own `verdict` module declares an identity `VERDICT_OF`, because its constants are the verdicts.

For P4 on a `named` argument, the harness adds an item built by `make_item(<first name>)`. Write `make_item` so that this item's outcome is the opposite of the valid item's, so that a last-wins or first-wins bug changes the result.

P6 starts one subprocess per hash seed. It runs `sys.executable -B -s -c` with `PYTHONHASHSEED` and `PYTHONPATH` set, and with every other `PYTHON*` variable removed. It does not use `-I`, because isolated mode ignores both variables, so the seed would never apply. Under seed `0` the child also checks that hash randomisation is off.

Cross-interpreter run (P6 and P7 only). A named interpreter that is missing fails:

```sh
cd libs/ground-rules && python3 -m ground_rules.contract --interpreters python3.9 python3.14 --lib <name>
python3 -m ground_rules.contract --interpreters python3.9 --all   # ground-rules and every lib depending on it that has tests/test_contract.py
```

## Tests and the copied bootstrap

```sh
python3 -B -m unittest discover -s libs/ground-rules/tests -t libs/ground-rules
```

`tests/` is a package so that `-t libs/<lib>` works. Its `__init__.py` puts the folder on `sys.path`, so test files can `import _libpath` under either top level (check_all imports it from the repo root).

`tests/_libpath.py` is a copied helper, with the reason being the registry bootstrap. Each lib copies it verbatim into its own `tests/` and adds the copy to the drift group `libpath` in `kit/system_tests_runner/golden-drift.json`. golden-run refuses a group with fewer than two files, so the first lib to copy it creates the group:

```json
{"name": "libpath", "canonical": "ground-rules:tests/_libpath.py",
 "files": ["ground-rules:tests/_libpath.py", "<lib>:tests/_libpath.py"]}
```
 On import it puts the lib's folder, and every lib in its `module.json` `depends_on`, on `sys.path`, resolving each by name through `_kitpath.resolve`. It loads `_kitpath.py` from the first copy found walking up from `tests/` (a lib that depends on ground-rules keeps one at its root, in the `kitpath` group). Failing that, at the folder holding `registry.json` it loads the copy in the `registry` module. It re-exports `resolve`.

`tests/test_v3_ledger.py` tests `new-v3/v3_ledger.py`, the check that no new-v3 test is lost during the consolidation. Both are deleted in consolidation Task 26.
