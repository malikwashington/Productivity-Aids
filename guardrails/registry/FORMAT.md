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
  }
}
```

- Keys are sorted at every level, including `modules`.
- Indent is 2 spaces and the file ends with a newline.
- No timestamp or other run-dependent value, so regenerating an unchanged tree gives identical bytes.
- Every module has all four fields; absent ones are `{}` or `[]`. Both lists are sorted.

## Manifest fields it is built from

Read from each folder's `module.json`:

- `name` (required): unique across the repo.
- `exports` (optional): maps a key to a path relative to the module folder.
- `depends_on` (optional): names of modules this one needs.
- `optional_depends_on` (optional): names of modules it uses when present and works without.
- `forge` (optional): `true` marks a module project-forge composes into generated projects. It is not copied into `registry.json`; forge and the manifest contract test read it from the manifest. A manifest with `contributes` or `stacks` but no `forge: true` is reported as malformed.

Other manifest fields are ignored by the registry. A dependency must name a registered module.

## Folders that are skipped

`.git`, `out`, `node_modules`, `__pycache__`, and any folder holding a `.registry-ignore` file (the folder and everything under it).
