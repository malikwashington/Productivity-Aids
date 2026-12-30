# registry.json format

`registry.json` at the repo root is the single place a module's location lives. It is generated from the `module.json` manifests and is never hand-edited. To change it, change a manifest (or move a folder) and regenerate.

## Shape

```json
{
  "version": 1,
  "modules": {
    "<name>": {
      "path": "<folder, POSIX, relative to the repo root>",
      "exports": {"<key>": "<file, relative to the module folder>"},
      "depends_on": ["<name>"],
      "optional_depends_on": ["<name>"]
    }
  },
  "aliases": {"<old name>": "<current name>"}
}
```

- `aliases` appears only when at least one module declares an alias; otherwise the key is absent. Its keys are sorted.

- Keys are sorted at every level, including `modules`.
- Indent is 2 spaces and the file ends with a newline.
- No timestamp or other run-dependent value, so regenerating an unchanged tree gives identical bytes.
- Every module has all four fields; absent ones are `{}` or `[]`. Both lists are sorted.

## Manifest fields it is built from

Read from each folder's `module.json`:

- `name` (required): unique across the repo.
- `exports` (optional): maps a key to a path relative to the module folder; a path that leaves the folder (`../x.py`, absolute) is rejected.
- `depends_on` (optional): names of modules this one needs.
- `optional_depends_on` (optional): names of modules it uses when present and works without.
- `aliases` (optional): former names of this module, for one release after a rename. `resolve` of an alias returns the module and prints `note: '<old>' is a deprecated name for '<new>'` to stderr once per process. An alias must not equal any module name or another module's alias; the builder exits 2 on a collision. A dependency listed under an alias is accepted: the registry records the edge under the current name and the builder prints `note: module '<m>' depends on deprecated name '<old>'; use '<new>'` to stderr. Change such entries to the current name before removing the alias. `move_module.py --rename` adds the alias; remove it by hand once nothing resolves through it.
- `forge` (optional): `true` marks a module project-forge composes into generated projects. It is not copied into `registry.json`; forge and the manifest contract test read it from the manifest. A manifest with `contributes` or `stacks` but no `forge: true` is reported as malformed.

Other manifest fields are ignored by the registry. A dependency must name a registered module or an alias of one.

## Folders that are skipped

`.git`, `out`, `node_modules`, `__pycache__`, and any folder holding a `.registry-ignore` file (the folder and everything under it).

## Copies of `_kitpath.py`

`_kitpath.py` is the bootstrap that finds the registry and resolves a module by name, so a module cannot resolve anything before it has one. Each module that needs it keeps a byte-identical copy at its root. The copies are the drift group `kitpath` in `kit/system_tests_runner/golden-drift.json`, with this copy as the canonical one.
