# Moving and renaming a module without drift

A module's location and name live in one place, `registry.json`, generated from each module's `module.json`. Other code reaches a module by name through `_kitpath.resolve`. A move or rename is therefore a manifest change plus a cleanup of every reference that bypassed the registry. Do all of it in one commit so the change reviews as one unit.

`guardrails/registry/move_module.py` does steps 1 to 4. Run it without `--apply` first to see the plan.

```
python3 -B guardrails/registry/move_module.py <name> --to <folder>            # preview
python3 -B guardrails/registry/move_module.py <name> --to <folder> --apply    # move
python3 -B guardrails/registry/move_module.py <name> --to <folder> --as <new-folder> --apply   # move and rename the folder
python3 -B guardrails/registry/move_module.py <name> --rename <new> --apply   # rename
```

It exits 0 when clean, 1 when the lint or the text search found something, 2 on bad input.

## Steps

1. **Change the manifest.** A move is a `git mv` of the folder into `--to` (created, with its parents, when missing). The folder keeps its name unless `--as` gives a new one; `--to . --as <new>` renames a top-level folder in place. A rename changes `name` in the module's `module.json` and adds the old name to its `aliases` list (`--rename`).
2. **Regenerate the registry.** `python3 -B guardrails/registry/build_registry.py --write`. The old name stays as an alias for one release: `resolve("<old>")` returns the module and prints `note: '<old>' is a deprecated name for '<new>'`. The builder exits 2 if an alias collides with a module name or another alias. A `depends_on` entry that still uses the old name is accepted: the builder resolves it to the new name and prints `note: module '<x>' depends on deprecated name '<old>'; use '<new>'`. Change those entries before step 7, when the alias goes.
3. **Run the lint and the link check.** `guardrails/registry/path_lint.py` and the docs link check (both run inside `python3 -B check_all.py`) list every reference still using the old name or path.
4. **Search the plain strings the lint cannot see.** READMEs, docstrings, config examples, CI files, and the pattern library's source citations. The tool prints every mention of the old path (move) or old name (rename) in `*.md`, `*.json`, `*.yml`, `*.yaml`, `*.py`, `*.sh` and `*.ps1`. After a move it also prints `../<old folder name>/` relative references in `*.md`, `*.json`, `*.yml` and `*.yaml`, such as a config value `"pre_send": "../redact/redact.py:scrub"`; these are relative to wherever the tool that reads them runs, so check each one. It skips `registry.json`, `.git`, `out/`, `__pycache__` and `.superpowers/`, and the renamed module's own `module.json`. The pattern library lives outside this repo; search it by hand.
5. **Fix them all in one commit,** together with the registry change. Update each moved module's README test command.
6. **Run the whole-repo check.** `python3 -B check_all.py`, which includes the `integration` module's `run_all.py` and every suite. Once the forge pack/export exists (Part D of the module-layout migration; it does not exist yet), run it too.
7. **Remove the alias in a later commit,** once nothing resolves through it: delete the old name from `aliases` in the module's `module.json` and regenerate the registry.

## Notes

- Never edit `registry.json` by hand; regenerate it.
- After a rename, the old name still appears in the module's own `aliases`. That is expected until step 7.
- Reference format: see `guardrails/registry/FORMAT.md`.
