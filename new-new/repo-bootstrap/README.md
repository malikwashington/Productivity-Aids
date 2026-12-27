# Repo Bootstrap

Renders a repository's governance files in one command and applies branch protection on GitHub,
GitLab or Azure DevOps. Each file lands at the path its platform expects.

**Technology:** Python 3.9+ (standard library only); vendor scripts call `gh`, `az`, or `glab`

## Why

Answers *"does this repo have the governance a reviewer expects on day one?"*. A new repository
needs owners, a PR template that asks for risk and a rollback plan, a security policy, consistent
line endings, and a protected default branch. These are usually added one at a time, after someone
asks for them. Here they come from reviewed templates, before the first feature commit.

- **Strict rendering.** If a template uses a `{{var}}` that was not supplied, the run fails with exit
  2 and writes nothing. It never renders an empty string.
- **No overwrites.** An existing file is skipped unless you pass `--force`. Without `--apply`, render
  only previews.
- **`check` proves it.** It exits 1 for any missing file, or for any `<placeholder>` or unrendered
  `{{var}}` left in the files that must be filled in. PR and issue templates keep their prompts on
  purpose, so `check` only verifies that they exist.

| File | GitHub | GitLab | Azure DevOps |
|---|---|---|---|
| CODEOWNERS (roles/teams) | `.github/CODEOWNERS` | `.gitlab/CODEOWNERS` | not rendered; use `required-reviewer` policies instead |
| PR template (change type, risk, test evidence, rollback, verification, review record) | `.github/pull_request_template.md` | `.gitlab/merge_request_templates/Default.md` | `.azuredevops/pull_request_template.md` |
| Issue templates (bug, feature) | `.github/ISSUE_TEMPLATE/*.md` + `config.yml` | `.gitlab/issue_templates/*.md` (front matter stripped) | not rendered; uses work items |
| `.editorconfig`, `.gitattributes` (`* text=auto eol=lf`, binaries) | root | root | root |
| `SECURITY.md`, `CONTRIBUTING.md`, `README.md` (house sections), `CHANGELOG.md` | root | root | root |
| `.gitignore` (base, plus python / node / dotnet / java / terraform presets) | root | root | root |

## Usage

```bash
cp repo-bootstrap.example.json bootstrap.json            # fill in vars
python repo_bootstrap.py list   --config bootstrap.json
python repo_bootstrap.py render --config bootstrap.json --target ../new-repo            # preview
python repo_bootstrap.py render --config bootstrap.json --target ../new-repo --apply    # write
python repo_bootstrap.py check  --config bootstrap.json --target ../new-repo            # CI gate

# branch protection (preview the exact calls; --apply runs them)
python github/apply_ruleset.py --repo <owner>/<repo> --check ci
python azure-devops/apply_policies.py --org https://dev.azure.com/<org> --project <project> \
    --repo-id <repo-guid> --build-definition-id <id> --required-reviewer "/infra/*=<group-id>"
python gitlab/protect_branch.py --project <group>%2F<repo> --approvals 1
```

### Inputs

| Flag / key | Meaning |
|---|---|
| `platform` / `--platform` | `github`, `gitlab`, or `azure-devops` |
| `stacks` / `--stack` | `.gitignore` presets to append to the base set (repeatable) |
| `vars` | `project_name`, `project_summary`, `default_branch`, `setup_command`, `owners_default`, `owners_platform`, `owners_docs`, `owners_security`, `security_contact`, `security_url`, `security_ack_days`, `tests_dir`, `max_files_per_commit`, `one_file_branches`. Every one is required, the last three included (CONTRIBUTING uses them); a missing var fails the run with exit 2. `year`, `platform`, and `stacks` are built in |
| `--force` / `--apply` | overwrite existing files / actually write |

Owner values are **team handles for roles**, for example `@<org>/<platform-team>`, and never
individual people.

## Output

```
create     .github/CODEOWNERS
skip       README.md  (exists; --force to overwrite)
repo-bootstrap: would write 10 file(s), skipped 1  (preview; re-run with --apply)

.github/CODEOWNERS:4  placeholder <org>
README.md:5  placeholder <languages, frameworks, runtime>
```

Exit codes: 0 ok, 1 check found missing files or leftovers, 2 bad config or unknown variable.
The vendor scripts exit 0 (previewed / applied), 1 (a CLI call failed), or 2 (bad input).

| Vendor | Enforces |
|---|---|
| `github/ruleset.json` + `apply_ruleset.py` | Ruleset on `~DEFAULT_BRANCH`: PR required, N approvals, code-owner review, stale reviews dismissed, last-push approval, thread resolution, required status checks (strict), no force push (`non_fast_forward`), no deletion, linear history. Also turns off merge commits. Re-running updates the ruleset with the same name (PUT) rather than adding a duplicate |
| `azure-devops/apply_policies.py` | `az repos policy`: minimum approvers (reset on push, no self-vote), comment resolution, squash or rebase merges only, build validation, path-based required reviewers |
| `gitlab/protect_branch.py` | `glab api`: no direct push, maintainers merge, no force push, code-owner approval, fast-forward merge method, pipeline must pass, discussions must be resolved, approval rule |

## Notes

- **The vendor scripts have never been run against a live platform, and no vendor CLI was run while
  building them.** The tests check the exact commands and bodies the scripts build, using an injected
  fake runner. Before you `--apply`, compare the flags with your installed `gh`, `az`
  (azure-devops extension), and `glab` versions.
- GitHub rulesets need a plan or visibility that supports them. GitLab code-owner approval and
  approval rules need a tier that supports them. On lower tiers those calls fail and the script stops.
- Azure DevOps: once a branch has any blocking PR policy, direct pushes to it (force pushes included)
  are rejected. Revoking the "Force push" permission across the repo is a separate security change.
- `.gitattributes` uses `eol=lf`. On an existing repo, run `git add --renormalize .` once after
  rendering it.
