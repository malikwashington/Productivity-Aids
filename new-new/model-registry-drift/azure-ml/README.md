# Azure ML model registry preset

Maps this registry's record onto Azure ML model registry and prints the CLI argv to mirror it there.

**Technology:** az CLI with the ml extension. **Not executed** by anything in this module.

## Why

The file registry is the record you control and can vouch for. When a project also has a managed
registry, the version, hashes and owner role should land there unchanged, so either side can be
checked against the other.

## Usage

```bash
python ../model_registry.py export --config ../example/config.json --name churn --version 3 --vendor azure-ml
```

### Inputs

`preset.json`: `mapping` (registry field -> vendor field, documentation) and `commands`
(argv lists with `{{var}}` slots filled strictly from the registry; `<placeholders>` are yours).
Variables: name, version, stage, owner_role, artifact_file, artifact_sha256, data_sha256,
metrics_json, params_json.

## Output

JSON on stdout with `"executed": false` and the rendered argv. Review it, fill the placeholders, run it.

## Notes

- Promote in this registry first. The vendor-side stage, alias or approval only mirrors a promotion that passed here.
- Credentials come from the CLI's own login or an env var name. They never go in the preset.
