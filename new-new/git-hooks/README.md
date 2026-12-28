# Git Hooks

Native git hooks that check the staged content of every commit and push, using `core.hooksPath`.
There is no pre-commit framework, nothing to download, and the same checks run in CI.

**Technology:** POSIX sh hooks + Python 3.9+ (standard library only); git 2.9+

## Why

Answers *"is what I am about to commit safe and well-formed?"* before it is in history. Once it is in
history, a leaked key has to be rotated, and conflict markers or a broken JSON file cost a CI round
trip. Hook frameworks usually download hook code from the internet when they first run, which a
locked-down environment won't allow, and which nobody can vouch for line by line. This module is
three ten-line shell hooks and one Python file.

- **Staged content, not the working tree.** The paths come from `git diff --cached --name-only -z`
  and the bytes from the index, through one `git cat-file --batch` call. What gets checked is exactly
  what git will record, so an unstaged edit can neither hide a problem nor cause a false alarm.
- **Whitespace is checked on added lines only.** A legacy file with old trailing spaces does not
  block an unrelated one-line fix.
- **The same checks run in CI.** `hook_runner.py --all-files` runs every check over every tracked
  file. A commit made with `--no-verify` is therefore still caught at the pull request.

| Check id | What | Config key |
|---|---|---|
| `secret` | keys, tokens, credentialed URLs, literal password assignments. The patterns belong to the secrets-scan module (`depends_on`): its `secrets_scan.py` is loaded by name, or from `secrets_scan_path` when that is set. A scanner that cannot be loaded is exit 2, never a pass. A finding is dropped when its `(path, kind)` is listed in `.githooks/secrets-baseline.json`. **The value is never printed** | `checks.secrets`, `secrets_scan_path` |
| `conflict-marker` | unresolved `<<<<<<<` / `=======` / `>>>>>>>` lines | `checks.conflict_markers` |
| `large-file` / `binary-file` | over `max_kb`; binaries not on the allowlist | `checks.large_files`, `checks.binary` |
| `crlf` / `bom` | CRLF line endings, UTF-8 BOM (Windows scripts exempt) | `checks.line_endings` |
| `trailing-whitespace` | on added lines (Markdown exempt) | `checks.trailing_whitespace` |
| `invalid-json` | `*.json` that does not parse (`*.jsonc`, tsconfig exempt) | `checks.json` |
| `forbidden-path` | `.env`, `*.pem`, `*.key`, `id_rsa`, `*.tfstate`... (`.env.example` allowed) | `checks.forbidden_paths`, `checks.forbidden_allow` |
| `commit-msg` | conventional commits `type(scope)!: summary`, subject length, blank second line | `commit_msg` |
| `branch-name` | branch name against a regex (checked at pre-push) | `branch.pattern` |

## Usage

```bash
# copy this folder into the repo as .githooks/, then (preview, then apply)
sh .githooks/install.sh
sh .githooks/install.sh --apply              # sets core.hooksPath=.githooks/hooks
powershell -File .githooks\install.ps1 -Apply  # Windows; Git for Windows runs the same sh hooks

# CI (or any time): every tracked file, plus branch and commit messages in a range
python .githooks/hook_runner.py --all-files --branch "$BRANCH" --range "origin/main..HEAD"

# uninstall
git config --unset core.hooksPath
```

### Inputs

- Config is looked up in this order: `--config`, then `$GIT_HOOKS_CONFIG`, then `<repo>/.githooks.json`,
  then `git-hooks.json` beside `hook_runner.py`, then the built-in defaults. Copy
  `git-hooks.example.json`. Your file is deep-merged over the defaults, so it only needs the keys you
  change.
- `$GIT_HOOKS_PYTHON` names the interpreter. Without it, the hooks try `python3`, then `python`, then
  `py -3`, and use the first one that runs Python 3.9+. That avoids the Windows Store `python3` stub.
- `pre-push` reads git's standard `<local-ref> <local-sha> <remote-ref> <remote-sha>` lines on stdin.
  It checks the branch name and every commit message being pushed. For a new branch, "being pushed"
  means the commits not already on a remote.

## Output

```
.env  forbidden-path  this path must never be committed (secrets / state / keys)
src/settings.py:12  secret  possible secret [aws-access-key] (value not shown)
notes.txt:40  conflict-marker  unresolved merge conflict marker
git-hooks: commit blocked, 3 finding(s). Fix them; do not --no-verify.
```

Exit codes: 0 clean, 1 findings (the commit or push is blocked), 2 bad config or not a git repo.

## Notes

- **Fail closed.** If no Python 3.9+ can be found, the hook blocks with a message rather than
  silently passing.
- The installers preview by default because changing a repository's git config is a state change.
  When the hooks folder is inside the repo, `core.hooksPath` is set to a *relative* path, so every
  clone works once it runs install.
- `--all-files` reads blobs from the index, not the working tree. A Windows checkout with
  `core.autocrlf=true` therefore produces no false CRLF findings.
- There is no built-in pattern set. Leave `secrets_scan_path` null (the registered secrets-scan module is
  used) or point it at a copy of that scanner. If the scanner is missing or will not load, the hook exits 2.
- `.githooks/secrets-baseline.json` lists reviewed false positives:
  `{"allow": [{"path": "docs/x.md", "kind": "url-credentials", "reason": "..."}]}`. An entry silences that
  kind for that whole file. A baseline in any other shape is exit 2.
- Commit subjects are parsed with `HEADER` from the release-version module (`depends_on`). This file keeps the
  policy: `types`, `max_subject`, `require_scope`, `scope_pattern` (a regex the scope must fully match,
  default `[a-z0-9._/-]+`, so `feat(Foo Bar): x` fails) and `allow_prefixes`. HEADER's type group is letters
  only, so a configured type such as `feat-x` can never match.
- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`). It is the registry bootstrap that finds
  secrets-scan and release-version, so it cannot be loaded by name itself.
- Hooks are a convenience for the developer, not the control. The control is the CI job that runs
  `--all-files`, together with a branch rule that requires that job (see `repo-bootstrap`).
