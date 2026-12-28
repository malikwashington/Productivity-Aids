# Release Version

Work out the next semantic version, the changelog and the tag from conventional commits, with no plugins and no Node toolchain.

**Technology:** Python 3.9+ standard library + `git`

## Why

Answers *"what is the next version, what goes in the release notes, and is every commit in this range
releasable?"*. The usual tools (semantic-release, release-please, commitizen) each pull in a package
ecosystem that a locked-down environment has to review first. This is one reviewable file that does the
core of all of them, deterministically, from git alone. It also ends the release-day debate about
whether a change is a minor.

## Usage

```bash
python release.py check                              # exit 1 on any non-conventional commit since the last tag
V=$(python release.py next)                          # e.g. 1.5.0   (--pre rc -> 1.5.0-rc.3)
python release.py changelog --version "$V"           # prepend a grouped section to CHANGELOG.md
python release.py bump --version "$V" --version-file pyproject.toml --version-file package.json
git commit -am "chore(release): v$V"
python release.py tag --version "$V"                 # preview
python release.py tag --version "$V" --apply         # annotated tag; push it in the pipeline
```

Order matters. Run `changelog` before `tag`, because once the new tag exists the range "since the last
tag" is empty. To regenerate notes for an existing tag, pass `--from-tag <previous tag>`.

### Inputs

| Flag | Meaning |
|---|---|
| `--repo` | git working tree (default `.`) |
| `--from-tag` | base tag. Default: the highest stable `vX.Y.Z` tag merged into HEAD. Pre-release tags are never a base |
| `--commits-file` | JSON instead of git, for tests and offline use: a list of `{sha, subject, body}`, or `{last_tag, tags, commits}`. See `tests/fixtures/commits.json` |
| `--config` | copy `release-version.example.json`: `tag_prefix`, `types`, `zero_major_minor`, `allow_merge_commits` |
| `--pre` | pre-release channel: `rc`, `beta`, `alpha`... The counter is one past the highest existing `vX.Y.Z-<pre>.N` tag |
| `--require-release` | `next` exits 1 when no commit bumps anything |
| `--version-file` | `pyproject.toml` (`[project]` or `[tool.poetry]` version), `package.json` (top-level `"version"`), `VERSION` / `*.txt`, `*.py` (`__version__`). Repeatable. Formatting is preserved |
| `--dry-run` | `changelog` / `bump`: print the result without writing |

### Bump rules

| Commit | Bump |
|---|---|
| `type!: ...` or a `BREAKING CHANGE:` footer | major (minor on 0.x if `zero_major_minor: true`) |
| `feat: ...` | minor |
| `fix: ...`, `perf: ...` | patch |
| `docs`, `chore`, `refactor`, `test`, `ci`, `build`, `style`, `revert` | none (valid, but no release) |
| anything else | invalid: `check` fails. `Merge ...` and git's `Revert "..."` are allowed by default |

## Output

- `next` prints the version on stdout and `base v1.4.2, 6 commit(s), bump: minor` on stderr.
- `changelog` writes a `## [X.Y.Z] - YYYY-MM-DD` section with Breaking Changes, Features, Bug Fixes,
  Performance and Reverts. Each entry has a bold scope and a short SHA. If the file is missing, it is
  created with a `# Changelog` header.
- `tag` prints `PREVIEW (add --apply): git -C . tag -a vX.Y.Z -m "Release vX.Y.Z"`. It refuses to create a
  tag that already exists (exit 2).
- `check` prints `NOT CONVENTIONAL <sha> <subject>` per offending commit.

Exit codes: 0 ok, 1 check failed / nothing to release with `--require-release`, 2 bad input.

## Notes

- **Vendor pipelines, not executed here:**
  - `github-actions/release.yml` runs on manual dispatch: check, next, notes, attested build
    (`../artifact-attest`), annotated tag, then `gh release create` with `dist/*` attached. It uses
    `contents: write` on the job only, with SHA-pinned first-party actions.
  - `azure-devops/azure-pipelines.yml` does the same and publishes a pipeline artifact.
  - `gitlab/.gitlab-ci.yml` uses a manual cut-release job, then a tag pipeline that uploads to the Generic
    Package Registry and creates a Release with asset links.
  - `jenkins/Jenkinsfile` takes parameters and binds the credential only around `git push`.

  None of these was run in the authoring environment.
- The GitHub and Azure files contain `${{ ... }}` pipeline expressions, so they are not listed in
  `module.json` `contributes`: a strict `{{var}}` renderer would reject them. Copy them by hand.
- `release.py` is exported as `release`. git-hooks parses commit subjects with its `HEADER`, so the
  conventional-commit grammar has one owner; the hook keeps its own policy (allowed types, length, scope).
- Squash-merge workflows: only the squashed subject counts, so enforce conventional PR titles.
- Tests: `python -m unittest discover -s tests` runs 13 tests, covering commits-file mode plus a real
  temporary git repo with annotated tags.
