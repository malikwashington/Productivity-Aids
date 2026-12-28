# Deploy Evidence

A hash-chained, append-only ledger of deployments. It also checks separation of duties and produces change tickets and sealed change packets from that ledger.

**Technology:** Python 3.9+ (stdlib only); optional `ssh-keygen -Y sign`; Terraform for the WORM stores (not executed)

## Why

Answers *"can you prove who deployed this, what exactly went out, and who approved it first?"*.
In an audit, "the pipeline logs it somewhere" is not evidence. Logs rotate. Tickets are typed by
hand and drift from what actually shipped. Approvals sometimes get clicked after the deploy.

Each deployment appends one JSON line to `ledger.jsonl`. Every line contains the sha256 of the line
before it, so an edited, deleted or reordered line breaks the chain, and `verify` reports exactly
where:

```
sha256      = sha256(canonical_json(entry without "sha256"))
prev_sha256 = sha256 of the previous entry   (64 zeros for the first)
```

The change ticket (`render-change`) and the evidence pack (`export`) are rendered **from** the
ledger, so the ticket cannot disagree with the evidence. The `packet` command seals the change
itself (plan, rollback, tests, commits, CI results, attestations) into a folder whose manifest
hashes every file.

## Usage

```bash
# in CI, after the deploy: map the platform's env vars to record fields, then append
python deploy_evidence.py collect --platform github-actions --out deploy.json
python deploy_evidence.py record  --from-json deploy.json --ledger evidence/ledger.jsonl

# or with flags (hashes files for you)
python deploy_evidence.py record --who ci-bot --trigger <user> --committer <user> \
  --approver "<approver>@2026-01-15T09:30:00Z" --commit <sha> \
  --artifact-file dist/app.tar.gz --plan-file tfplan.bin --tests-file junit.xml \
  --env prod --tenant t1 --change-ref CHG-1001

python deploy_evidence.py verify                     # exit 1 on break / gap / reorder
python deploy_evidence.py sod --min-approvers 2      # exit 1 on self-approval or late approval
python deploy_evidence.py export --from 2026-01-01 --to 2026-03-31 --out evidence/q1
python deploy_evidence.py render-change --change-ref CHG-1001 --change change.json

# the change packet
python deploy_evidence.py check  --change change.json            # exit 1 if rollback etc. missing
python deploy_evidence.py packet --change change.json --base v1.4.0 --head HEAD \
  --ci reports/junit.xml --attest-dir attest/ --sign-key ~/.ssh/deploy_signing
python deploy_evidence.py packet --verify evidence/chg-1001 \
  --allowed-signers allowed_signers --signer-identity <signer@example.com>
```

### Inputs

| Input | Meaning |
|---|---|
| `deploy.json` | record fields; copy `deploy-evidence.example.json`. Required: `who`, `env`, `deployed_at`, and a `commit` or at least one artifact. Optional `result` (e.g. `healthy`, `smoke_failed`). Unknown fields are refused. |
| `approvers` | `[{name, approved_at?, checked_at?}]`, UTC ISO-8601 with `Z`. `approved_at` is when the approval was given and is present only when someone supplied it; `checked_at` is when a gate counted it (deploy-promote writes this one). A timestamp without a timezone is refused, and `sod` flags either one that falls after the deploy. |
| `artifacts` | `[{name, sha256}]`, or `--artifact name=sha256` / `--artifact-file path` |
| `plan_sha256` / `policy_sha256` / `tests_sha256` | the hash of the plan, the policy-check result and the test result, so the record pins *which* plan and results were approved. Use `--plan-file` etc. to hash them. |
| `change.json` | `id`, `title`, `ticket_id`, `risk` (low/medium/high), `implementation`, `rollback`, `test_plan`. All are required; copy `change.example.json`. |
| `--ci` | CI result files. JUnit XML is summarised as "N tests, M failed"; JSON with `result`/`status`/`conclusion` is summarised; anything else is just hashed. |
| `--attest-dir` | if present, `*.intoto.jsonl`, `*.sigstore.json`, `*.att.json`, `*.bundle`, `*.sig` are copied in |
| `ci/<platform>/fields.json` | env-var → field maps for `github-actions`, `azure-devops`, `gitlab`; `record-step.yml` beside each is a pipeline snippet |

## Output

- `ledger.jsonl`: one canonical-JSON line per deployment, with `seq`, `prev_sha256`, `recorded_at`
  and `sha256` added.
- `export`: `evidence.md` (summary, chain status, head hash, SoD findings, table) and
  `evidence.csv`. It exits 1 if the chain is broken or the range has SoD findings.
- `render-change`: plain text for the CAB / change-board ticket. It ends with the ledger seq and
  entry sha256, so a reviewer can check the ticket against the ledger.
- `packet`: writes `evidence/<id>/` containing `CHANGE.md`, a self-contained `CHANGE.html`, `git-log.txt`,
  `inputs/` (change.json, ci/, attest/) and `manifest.json`. The manifest holds each file's sha256 and
  `seal_sha256 = sha256(canonical({id, created_at, files}))`. A sealed folder is never rewritten.
  `manifest.json.sig` is written if signed.
- `packet --verify` reports seal mismatches, changed, missing and *added* files, and checks the
  signature when you pass `--allowed-signers` and `--signer-identity`.

Exit codes: 0 clean, 1 finding, 2 bad input or the ledger lock (`<ledger>.lock`) is held by another recorder past the timeout (nothing is written).

## Notes

- **Secrets tripwire.** Before anything is written, the record (and change.json) is scanned for
  cloud keys, private keys, platform tokens, JWTs, connection-string keys and `password=`-style
  assignments. If one trips, nothing is written and only the pattern *name* is printed, never the value.
  It is a narrow tripwire, not a replacement for a secret scanner.
- `record` refuses to append to a ledger that does not verify. Fix or quarantine the ledger first.
- **SoD rules:** the committer, trigger or deployer (`who`) may not also be an approver
  (case-insensitive). Every approval must be at or before `deployed_at`. There must be at least
  `--min-approvers` distinct approvers (default 1).
- **What the chain does not prove:** a hash chain detects edits *after the fact*. It cannot stop
  someone rewriting the whole file. To prevent that, copy each ledger snapshot and packet to a
  WORM store (`aws/`, `azure/`, `gcp/`: S3 Object Lock in COMPLIANCE mode, Azure immutable blob
  with protected appends, a GCS locked retention policy), or publish the head hash somewhere you
  do not control. **The Terraform was not executed here; terraform is not installed.**
- CI platforms do not put approvers in env vars. Each `fields.json` says where to read them.
  Add them to `deploy.json` before `record`.
- The CI snippets in `ci/*/record-step.yml` were **not executed here**.
- The ledger lock (`<ledger>.lock`) is the `holder-lock` lib, found through the registry by `_kitpath.py` (drift group `kitpath`).
- The check that an entry was edited, or does not link to the one before, is the `content-pins` lib's `chain_verify` (`depends_on`): line position is its index and the recomputed entry hash its payload digest. The seq (gap, reorder) and genesis checks stay here, so the messages and the hashes on disk are unchanged. An empty ledger still verifies clean.
- Signing uses `ssh-keygen -Y sign -n deploy-evidence`. If `ssh-keygen` or the key is missing, the
  packet is still sealed and a note says it is unsigned.
- Used by `../deploy-promote` (an optional hook after apply) and `../segregation-check` (optional
  SoD input).

JUnit summaries in a change packet come from the `testgate` lib (`depends_on`): cases are counted once, a report whose declared totals contradict its cases is flagged as contradictory (never "0 failed"), and a report with a DOCTYPE or ENTITY is refused.
