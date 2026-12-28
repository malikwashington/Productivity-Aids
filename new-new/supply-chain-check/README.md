# Supply Chain Check

Prove every third-party dependency is pinned, inventoried, licensed and mirrorable - from the lockfiles alone.

**Technology:** Python 3.9+ standard library only (plus `pip` for the wheelhouse scripts)

## Why

Answers *"if we rebuild this tomorrow, do we get exactly the same third-party code, may we ship it, and
can we build it with no internet?"*. In a locked-down environment those are the first three questions a
reviewer asks, and the usual answer is a week of archaeology. These scripts answer them from the repo in
seconds, on a build agent that has no package manager, no network and no SBOM tool installed.

| Script | Answers |
|---|---|
| `pin_check.py` | is every reference immutable (SHA, digest, `==`, lockfile, integrity)? |
| `sbom.py` | what exactly ships (CycloneDX 1.5), and what changed since last release? |
| `license_check.py` | is every license allowed, or covered by a waiver that has not expired? |
| `mirror_manifest.py` | what exact artifacts do we ask the platform team to mirror? |
| `wheelhouse.sh` / `.ps1` | how do we carry Python wheels across an air gap, hash-verified? |

All four Python scripts share `lockfiles.py` (stdlib parsers for requirements*.txt, poetry.lock,
package-lock.json v1/v2/v3, *.csproj, pom.xml, .terraform.lock.hcl).

## Usage

```bash
# 1. what is not pinned? (CI gate; --strict also demands --hash=sha256 on every requirement)
python pin_check.py --root . --config supply-chain-check.json --strict

# 2. SBOM for the release, and what changed since the last one
python sbom.py generate --root . --name my-service --version 1.4.0 --out sbom.cdx.json
python sbom.py diff previous/sbom.cdx.json sbom.cdx.json --fail-on-change

# 3. license policy (allow/deny + expiring waivers)
python license_check.py --config supply-chain-check.json --root . --licenses-csv extra-licenses.csv

# 4. the exact list to hand to whoever runs the internal mirror
python mirror_manifest.py --root . --format csv --out mirror-request.csv

# 5. offline wheelhouse (on a connected host, against the internal index)
sh wheelhouse.sh requirements.txt wheelhouse
```

### Inputs

| Input | Meaning |
|---|---|
| `--root` | repo folder; `.git`, `node_modules`, `.terraform`, venvs, `bin/obj/target/dist` are skipped |
| `--config` | copy `supply-chain-check.example.json`. `pin_check`: `allowed_registries`, `strict`, `ignore_paths` (regex on relative path), `ignore_rules`. `license`: `allow`, `deny`, `unknown` (`fail`/`warn`), `waivers` |
| waiver | `{"package": "name" or "name@version", "license", "ticket", "expires": "YYYY-MM-DD", "approved_by": "<role>"}` - all of package/ticket/expires required |
| `--licenses-csv` | `name,version,license[,ecosystem]` - licenses for ecosystems whose lockfile does not record them (pypi, nuget, maven); overrides lockfile data for the same name+version |
| `--today` | evaluation date for waivers (set it in CI for reproducible results) |
| `SOURCE_DATE_EPOCH` | if set, `sbom.py` writes it as `metadata.timestamp`; otherwise no timestamp (byte-identical output) |
| `sbom.build(..., only=, epoch=)` | for callers: `only` limits the document to those lockfile paths, `epoch` stamps the timestamp. artifact-attest uses both, through the `sbom` export |

### pin_check rules

GitHub Actions `uses:` pins are not checked here; pipeline-lint (`GHA001`) owns them. The Dockerfile and
Terraform rows below are judged by container-kit (`container_lint`) and tf-bootstrap, so this module
depends on both; the rule ids stay.

| Rule | Fires on |
|---|---|
| `docker-from-unpinned` | `FROM` without `@sha256:<64 hex>` (stage names and `scratch` are fine) |
| `req-unpinned` / `req-no-hash` | requirement without `==` / (strict) without `--hash=sha256:` |
| `npm-no-lockfile` | `package.json` with dependencies but no lockfile beside it |
| `npm-no-integrity` / `npm-registry` | lock entry without `integrity` / `resolved` outside `allowed_registries`, over http, or from git |
| `tf-provider-version` / `tf-no-lockfile` | provider with no version or a range (`>=`); exact and `~>` pass / no `.terraform.lock.hcl` |
| `helm-dep-version` | `Chart.yaml` dependency without a version, or a range (`^`, `~`, `x`, `>`) |
| `dotnet-no-lockfile` | `.csproj` without `packages.lock.json` |

## Output

- `pin_check.py`: `path:line rule message`, one per finding (`--json` for a list). Exit 1 on findings.
- `sbom.py generate`: CycloneDX 1.5 JSON with purls, hashes (requirements/poetry sha256, npm integrity
  decoded to hex, Terraform `zh:` hashes), licenses when the lockfile has them, and a
  `stay-ready:source` property naming the file each component came from. `serialNumber` is a uuid5 of
  the content, so identical input gives identical bytes.
- `sbom.py diff`: `ADDED` / `REMOVED` / `CHANGED name from -> to` lines (`--json` available).
- `license_check.py`: `DENY`, `NOT-ALLOWED`, `UNKNOWN`, `WAIVER-EXPIRED` (fail) and `WAIVED` (info).
- `mirror_manifest.py`: per-ecosystem coordinates with every allowed hash / URL / integrity, and an
  `UNPINNED` section (exit 1) for what cannot be mirrored exactly yet.

Exit codes everywhere: 0 clean, 1 finding, 2 bad input or config.

## Notes

- **Not executed here:** `wheelhouse.sh` and `wheelhouse.ps1` need `pip` and an index; they were written
  but not run in the authoring environment (no network). Everything else is covered by
  `python -m unittest discover -s tests` (16 tests, fixture trees in `tests/fixtures/`).
- The wheelhouse uses `--no-deps --require-hashes --only-binary :all:`: the requirements file must be the
  complete, hashed closure (for example `pip-compile --generate-hashes`), and no `setup.py` ever runs.
- Parsers are deliberately small and line-based where the format allows (poetry.lock, HCL, Chart.yaml).
  They read what the tools write; hand-crafted exotic formatting may be missed. pom.xml parent POMs and
  BOM imports are not resolved - a `${property}` from a parent stays literal and shows up as unpinned in the
  mirror manifest.
- yarn.lock and pnpm-lock.yaml satisfy `npm-no-lockfile` but are not parsed for SBOM/integrity.
- Licenses for pypi/nuget/maven are not in their lockfiles: supply them with `--licenses-csv` (export from
  your artifact repository or a one-off review); without that they report `UNKNOWN`.
- Pair with `../artifact-attest/` (attaches `sbom.cdx.json` to a reproducible build) and
  `../container-kit/` (digest-pinned base images).
