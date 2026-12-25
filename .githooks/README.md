# Git hooks

Install once per clone, from the repo root:

    git config core.hooksPath .githooks

`pre-commit` regenerates `registry.json` from the module manifests
(`build_registry.py --write`), stages it with `git add registry.json`, then runs
`path_lint.py`. The commit is refused while the path lint reports a finding.

To check the whole repo by hand, run `python3 check_all.py`.
