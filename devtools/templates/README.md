# Templates

Starting points to copy into a client repository and fill in. Placeholders are in `<angle brackets>`.

**`ci/github/*.yml`** go in `.github/workflows/`. `tests.yml` asserts the exact interpreter, runs the suite through `run_tests.py --fail-on-resource-warning` (plain unittest if the runner is not copied), never pipes a test command into another ([A pipe in a CI step hides the test command's failure](<../../../Projects/pattern library/anti-patterns/pipe-hides-test-exit-status.md>); `test_templates.py` checks for this), and fails if the run wrote any file into the checkout. `lint.yml` runs a pinned ruff with `--isolated --no-cache` and an explicit rule list, so a ruff release or a stray config cannot change what is checked. `pins.yml` runs `python3 -m llmkit.pins verify` and so needs `llmkit/` in the repository. `one-file-per-commit.yml` runs the script below on `build/*` pull requests. Each has read-only permissions, cancels superseded runs, does not leave the token in the checkout, and has a timeout. Every action is pinned by its full commit SHA, with the release in a comment (`actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1`). A tag can be moved to point at other code, as in the 2025 tj-actions/changed-files compromise, but a SHA cannot. `test_templates.py` rejects any `uses:` line that is not in that form. The actions (checkout v7.0.1, setup-uv v10.4.0), Python 3.14.8 and ruff 0.17.6 are the versions these were last used with. When adopting, re-check each against its current release. To move an action, resolve the new tag with `gh api repos/<owner>/<action>/git/ref/tags/<tag>`. If that returns `"type": "tag"`, dereference it once more. Then replace the SHA and the comment together.

**`ci/one_file_per_commit.sh`** fails when a commit in a range changes more than N files outside an excluded folder: `sh one_file_per_commit.sh origin/main..HEAD [N=1] [DIR=tests/]`. Use it where work is built in small reviewed steps and each commit should be revertable on its own.

**`pull_request_template.md`** goes in `.github/`. Use it when reviewers need to see how a change was checked, not just what it is: the Verification section asks for tests passed out of the total and for what was not verified.

**`CONTRIBUTING.md`** states the test rules (tests before code, accepted tests frozen, no network, data or secret in a test, a run leaves the repository unchanged) and what each CI check guards. Use it once a second person, or a second agent, writes code or tests in the repository.

**`test-map.md`** maps each requirement to the tests that pin it, as `file::Class::method`. Use it when tests are written from a spec before the code; `python3 devtools/check_map.py tests/maps/*.md` keeps it from citing tests that do not exist.

**`seam-tests.md`** describes the front/back/seam triple for the place where one component's output is another's input, with a skeleton of the three files. Use it for every such boundary that unit tests on each side would otherwise cover with hand-built data.

**`missing-tests.md`** is the register of behaviour built without its test: what the test must pin, and why. Use it whenever something ships untested, so the debt is written down in the same pull request.
