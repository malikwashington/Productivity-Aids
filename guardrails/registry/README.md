# registry

Builds `registry.json` from the `module.json` manifests (`build_registry.py`, format in `FORMAT.md`), lints paths (`path_lint.py`) and moves modules (`move_module.py`).

## CI files

Three files here describe CI: `ci-profiles.json` names the jobs (OS, Python versions, pip packages, steps, suites) and the extra `commands` jobs; `allowed-skips.txt` lists the skips a job may report; `known-resource-leaks.txt` lists modules with a known resource leak. `.github/workflows/ci.yml` is generated from the first and is never edited by hand.

- `python3 -B guardrails/registry/ci_matrix.py --write` regenerates the workflow after `ci-profiles.json` changes.
- `python3 -B guardrails/registry/ci_matrix.py --check` exits 1 when the workflow is stale, when a registered module with a `tests/` folder runs in no profile, or when a skip is allowed in every job that runs its suite (it executes nowhere: make it a `*` line); it exits 2 for a malformed file or a profile naming an unregistered suite. The `core` job runs it before `check_all.py --profile core`.
