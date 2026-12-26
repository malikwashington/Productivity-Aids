# Artifact Attest

Build a byte-for-byte reproducible release archive, with checksums, an SBOM and provenance beside it.

**Technology:** Python 3.9+ standard library only (optional `ssh-keygen` for signing)

## Why

Answers *"is this artifact exactly what that commit produces, and can anyone prove it later?"*. An
auditor, a change board or an incident review will eventually ask which code is running. "The pipeline
built it" is not an answer. "Rebuild that commit and compare the sha256" is.

Most archive tools leak the build host into the bytes, through file order, mtimes, uid/gid, umask and
the gzip header timestamp. Two builds of the same commit then differ, and nobody can tell a harmless
rebuild from a tampered one. This tool removes every one of those sources:

| Source of drift | Fixed to |
|---|---|
| entry order | sorted by path, with parent directories included explicitly |
| mtime | `SOURCE_DATE_EPOCH`, else the git commit time of HEAD, else 1980-01-01 |
| owner | uid/gid 0, with empty uname/gname |
| mode | `0755` for directories and scripts (shebang or exec bit), `0644` for everything else |
| gzip header | mtime 0 and no file name |
| zip | fixed date_time, unix `create_system`, explicit modes |

## Usage

```bash
# build: archive + SHA256SUMS + sbom.cdx.json + provenance.json in dist/
python attest.py build --src src --out dist/my-service-1.4.0.tar.gz
python attest.py build --src src --out dist/my-service-1.4.0.zip --exclude "tests/*"

# prove it is reproducible: builds twice in a temp folder and compares the bytes
python attest.py rebuild-check --src src

# later, anywhere: re-hash everything (and, with --src, check the source still matches provenance)
python attest.py verify --dir dist --src src

# optional signing with an OpenSSH key (no GPG, no extra tooling)
python attest.py build --src src --out dist/app.tar.gz --sign-key ~/.ssh/release_ed25519
python attest.py verify --dir dist --allowed-signers allowed_signers --identity release-signer@example.com
```

### Inputs

| Flag / env | Meaning |
|---|---|
| `--src` | folder to package. `.git`, `__pycache__` and `*.pyc` are always excluded, and so is the output folder when it sits inside `--src` |
| `--out` | archive path. The suffix picks the format: `.tar.gz`, `.tgz` or `.zip` |
| `--exclude` | extra fnmatch patterns on the relative path or the base name (repeatable). They are recorded in provenance, so `verify --src` applies them too |
| `SOURCE_DATE_EPOCH` | fixed timestamp ([reproducible-builds.org](https://reproducible-builds.org/specs/source-date-epoch/)). CI sets it from `git log -1 --format=%ct` |
| `--sign-key` | OpenSSH private key. Signs `SHA256SUMS` with `ssh-keygen -Y sign -n file` |
| `--allowed-signers`, `--identity` | an `allowed_signers` file (`<identity> <public key>` per line) and the identity to verify |

`artifact-attest.example.json` lists the values a project usually fixes. The CLI takes flags, and the
JSON is a place to record them for the pipeline.

## Output

```
dist/
  my-service-1.4.0.tar.gz
  SHA256SUMS           sha256 of the archive, sbom.cdx.json and provenance.json (sha256sum -c compatible)
  sbom.cdx.json        CycloneDX 1.5 from requirements*.txt (== pins) and package-lock.json (non-dev) in --src
  provenance.json      commit, tree, dirty, source_date_epoch (+ where it came from), builder (tool,
                       python, os, CI system), sha256 of every input file, excludes, argv
  SHA256SUMS.sig       only when signing
```

`verify` prints `OK` / `MISMATCH` / `MISSING` per file. With `--src` it adds `SOURCE CHANGED`,
`SOURCE MISSING` and `SOURCE NEW`. It exits 1 on any problem. `rebuild-check` prints `REPRODUCIBLE` or
`NOT REPRODUCIBLE` with both hashes.

Exit codes: 0 ok, 1 mismatch / not reproducible / bad signature, 2 bad input.

## Notes

- **Vendor snippets, not executed here:** `github-actions/build-attest.yml` uses first-party actions pinned
  by SHA (`checkout` v7.0.1, `setup-python` v5.6.0, `upload-artifact` v4.6.2). Re-check those SHAs against
  the release tags before first use. `azure-devops/azure-pipelines.yml` and `gitlab/.gitlab-ci.yml` are
  also included. None of the three was run in the authoring environment. The GitLab image digest is a
  `__PIN_DIGEST__` placeholder.
- **Line endings break reproducibility across OSes.** A Windows checkout with `core.autocrlf=true` holds
  different bytes from a Linux checkout. Commit a `.gitattributes` with `* text=auto eol=lf` if builds must
  match across platforms.
- Symlinks are refused (exit 2), because they make archives host-dependent.
- The SBOM is built by `supply-chain-check/sbom.py` (`depends_on`, found by name), so it covers every
  lockfile that module reads, limited to the files that are packaged (`--exclude` applies). An unpinned
  requirement appears as a component without a version. A missing supply-chain-check, or a lockfile it
  cannot parse, is exit 2. There is no fallback copy.
- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`). It is the registry bootstrap that finds
  supply-chain-check, so it cannot be loaded by name itself.
- `provenance.json` holds `argv` and builder details, so it differs between runs. Only the archive bytes are
  covered by the reproducibility claim.
- Signing is skipped with a `SKIP` message when `ssh-keygen` is not on PATH. It never fails the build silently,
  and an explicit `verify --allowed-signers` with a bad signature exits 1.
- Tests: `python -m unittest discover -s tests` runs 13 tests. They include a real temp git repo
  (commit time, dirty flag) and a real ed25519 sign/verify, each skipped if the tool is missing.
