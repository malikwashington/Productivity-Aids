# Model Registry and Drift

A file-based model registry with gated, attributed promotion and deployed-hash verification, plus a
pure-Python drift check between a baseline sample and a current sample.

**Technology:** Python 3.9+ (standard library only; no numpy or scipy). Vendor presets print `curl`, `aws`, `gcloud` or `az` argv and never run it.

## Why

Answers *"is the model in prod the one we registered, trained on the data we think, did it clear
the bar to get there, and does today's data still look like the data it learned from?"*

Managed registries exist, but in a locked-down environment you may not get one on day one. Even
when you do, you still need a record you control and can vouch for. This keeps that record in one
diffable `registry.json`:

- the artifact sha256 and a training-data fingerprint (file hashes plus rows, columns and null
  counts, never values);
- promotion that happens only when the metrics clear the configured thresholds, is always
  attributed, and records refusals as well as successes;
- `verify`, which turns "what's deployed?" into a hash comparison you can put in CI.

`drift.py` covers the other half. Feature drift is the usual silent failure of a model that was fine
at release.

## Usage

```bash
# record a version (versions are immutable)
python model_registry.py register --config cfg.json --name churn --version 3 \
    --artifact model.json --data train.csv --metrics metrics.json --params params.json --owner-role model-owner

# gated promotion: staging first, then prod; refused if any threshold fails (exit 1)
python model_registry.py promote --config cfg.json --name churn --version 3 --stage staging --by release-approver
python model_registry.py promote --config cfg.json --name churn --version 3 --stage prod --by release-approver --note "<change-ref>"

# CI / deploy check: is the deployed artifact the registered prod one?
python model_registry.py verify --config cfg.json --name churn --stage prod --deployed-file /srv/model.json
python model_registry.py verify --config cfg.json --name churn --version 3 --deployed-hash <sha256>

python model_registry.py card --config cfg.json --name churn --version 3 --out CARD.md
python model_registry.py list --config cfg.json
python model_registry.py export --config cfg.json --name churn --version 3 --vendor sagemaker   # prints, never runs

# drift: exit 1 on drift, Markdown on stdout, JSON for dashboards
python drift.py compare --baseline baseline.csv --current current.csv --config cfg.json --json drift.json

# DEMO ONLY: /predict over a JSON (pickle-free) linear model on 127.0.0.1
python serve_stub.py --model example/model.json --port 8099
```

`model_registry_drift.py registry ...` and `model_registry_drift.py drift ...` dispatch to the two
tools from one entry point. Try everything against `example/`:
`python drift.py compare --baseline example/baseline.csv --current example/current_drifted.csv --config example/config.json`.

### Inputs

| Input | Meaning |
|---|---|
| `--config` | copy `model-registry-drift.example.json`. `registry` is the registry path, relative to the config. `promotion.<stage>.<metric>` is `{"min": x}` and/or `{"max": x}`. `require_staging_before_prod` defaults to true. The `drift` block is described below. |
| `--metrics` / `--params` | JSON objects. Metrics must be numbers. A metric missing from the record but named in a threshold fails the promotion. |
| `--data` | training files, repeatable. CSVs are profiled. |
| `--by` | a role or id. It is required and is recorded on every promotion and every refusal. |
| `drift.bins` / `drift.binning` | PSI bins, default 10. `quantile` (default) or `equal`, with edges taken from the baseline only. |
| `drift.defaults` | `psi` > 0.2, `ks_pvalue` < 0.01, `chi2_pvalue` < 0.01, `null_rate_delta` > 0.05. Each counts as drift. |
| `drift.features.<col>` | per-feature overrides, plus `type` (`numeric` or `categorical`) to stop type inference. `null` disables a check. |
| `drift.ignore` / `schema_change_fails` | ignore ids and keys. Schema change counts as drift by default. |

## Output

- `registry.json` maps `models.<name>.versions.<v>` to `artifact`, `data_fingerprint`, `metrics`,
  `params`, `owner_role`, `stage` (`none|staging|prod|archived`) and `history[]`. The history holds
  registered, promoted, promotion_refused and archived events, each with by, at and reasons. Only
  one version holds each stage, and the previous holder is archived rather than deleted.
- `card` writes a Markdown model card: metrics against each stage's rule, params, the data
  fingerprint and history. It ends with a hand-written block for intended use and limitations.
- `drift.py` writes a report with one row per feature:

```
| Feature | Kind | PSI | KS D | KS p | chi2 | chi2 p | null b->c | Drift | Breaches |
| tenure_months | numeric | 1.608254 | 0.49 | 0.0 | | | 0.0->0.0 | YES | psi 1.608254 > 0.2; ks_pvalue 0.0 < 0.01 |
```

Exit codes are 0 for ok or no drift, 1 for a refused promotion, a hash mismatch or drift, and 2 for bad input.

## Notes

- **The stats are pure Python** and are tested against hand-computed values:
  - PSI uses an empty-bin floor of 1e-4.
  - The KS p-value uses the asymptotic Kolmogorov distribution with Stephens' correction. It is
    *approximate*: trustworthy for n·m/(n+m) of about 4 or more, not an exact small-sample test.
  - Chi-square is a 2×K homogeneity test, with p from the regularized upper incomplete gamma.
    Its usual caveat applies: expected counts under about 5 make p unreliable.
- With large samples, KS and chi-square flag trivial shifts as significant. Lean on PSI for
  magnitude, and loosen `ks_pvalue` / `chi2_pvalue` per feature if they are noisy.
- Categorical PSI is computed over category shares. New categories show up in `new_categories`.
- Type inference: a column is numeric when every non-null value parses as a float. If baseline and
  current disagree, that is reported as a schema `kind_changed`.
- `serve_stub.py` is **demo only**. It is a single-threaded `http.server` with no auth and no TLS,
  binds to 127.0.0.1 and caps the body at 1 MiB. Its model is JSON (`type: linear`), so loading one
  can never execute code, unlike a pickle. `/health` returns the model sha256 for `verify --deployed-hash`.
- The vendor folders (`mlflow/`, `sagemaker/`, `vertex/`, `azure-ml/`) each hold a `preset.json`
  field mapping and CLI argv. `export` renders it strictly from the registry, and an unknown
  `{{var}}` gives exit 2. **None of it is executed or tested against a live service.**
- The registry file is not locked. Run promotions from one place, such as CI or a single operator.
  Writes are atomic (temp file plus replace).
