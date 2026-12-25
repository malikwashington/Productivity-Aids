# Claude Project Bootstrap

One command for a governed Claude Code project: CLAUDE.md, deny-by-default settings wired to the
guard-hook kit, four agents, three skills. Later, the same command tells you when the folder has
drifted from that setup.

**Technology:** Python 3.9+ (standard library only); the copied hook kit needs PowerShell 5+, bash and node, as the claude-hooks module documents

## Why

Answers *"can this folder be a Claude Code project I would put my name to, in one command?"*

Every new engagement starts the same way: write a CLAUDE.md, decide what the agent may and may not
do, wire the guard hooks, add a reviewer and a verifier. Doing that by hand takes an afternoon, and
each project ends up slightly different. In a locked-down environment, "slightly different" is the
thing an auditor asks about.

This writes the whole governed baseline from one profile, previews it as a diff before anything is
written, and never overwrites something that is already there. `check` in CI then catches a loosened
permission, a deleted agent or a tampered hook script.

## Usage

```bash
# preview (default): unified diff of everything it would write; nothing is written
python claude_project_bootstrap.py init --target ../my-project --config vars.json

# write it
python claude_project_bootstrap.py init --target ../my-project --config vars.json --apply

# CI / before a session: exit 1 if the project drifted from the profile
python claude_project_bootstrap.py check --target ../my-project --config vars.json

# other shapes
python claude_project_bootstrap.py init --target . --profile analysis --apply
python claude_project_bootstrap.py init --target . --kit print            # print the install-kit.ps1 command instead of copying
python claude_project_bootstrap.py init --target . --mcp --provider gateway --apply
python claude_project_bootstrap.py profiles
```

### Inputs

| Flag | Meaning |
|---|---|
| `--target` | the project folder; it must exist |
| `--profile` | `locked` (default), `standard` or `analysis`; defined in `profiles.json` |
| `--config` | the CLAUDE.md slots; copy `claude-project-bootstrap.example.json`. Slots: `project_name` (defaults to the folder name), `purpose`, `data_rules`, `definition_of_done`, `test_commands`. A list becomes bullets. A missing slot renders as `<TODO: slot>` and prints a note. |
| `--kit` | `copy` (default) copies the claude-hooks module's `kit/` folder into `.claude/hooks/kit/`. `print` prints the `install-kit.ps1` command. `none` copies nothing and leaves hooks out of settings. |
| `--kit-source` | the kit folder (default: `kit/` of the claude-hooks module, found by registry name) |
| `--mcp` | merge `templates/mcp.fragment.json` into `.mcp.json`. It points at an `mcp-stdio` server, and its placeholders need filling in. |
| `--provider` | merge `bedrock/`, `vertex/` or `gateway/` `settings.fragment.json` (provider env; placeholders only) |
| `--apply` | `init` only: write the changes |

### Profiles

Every profile starts from `_base`, which:

- sets `defaultMode: default` and `disableBypassPermissionsMode: disable`;
- allows Read, Glob, Grep, `git status/diff/log` and `python -m unittest`;
- denies WebFetch, WebSearch, curl, wget, `git push`, `git reset --hard`, `git clean`, `rm -rf`, package installs and `npx`;
- denies reading `.env`, `*.pem`, `*.key` and `secrets/`, and editing `.claude/settings.json` or the hook kit;
- sets the env vars that turn off nonessential traffic, telemetry and error reporting.

| Profile | Adds |
|---|---|
| `locked` | Edit, Write and NotebookEdit **ask**. Everything else not listed also asks. |
| `standard` | allows Edit, Write, python, pytest, `npm test`/`npm run` and `git add`; `git commit` asks |
| `analysis` | allows python and Write/Edit under the project's `analysis/` and `out/` folders; denies Edit/Write under its `src/` folder; `git commit` asks |

Hook wiring is read from the claude-hooks kit's `settings.example.json`. Entries whose matcher still holds a
`<placeholder>` are left out and listed in a note. The `mcp__<server>` SQL matchers and the
`SubagentStop` author/reviewer entries are among them: add those by hand once you know the names.

## Output

| Path in the target | Rule |
|---|---|
| `CLAUDE.md` | seeded once from `templates/CLAUDE.md.tmpl`; an existing file is kept |
| `.claude/settings.json` | **deep-merged**. Lists are unioned. Where an existing key has a different value, the existing value is kept and reported as `CONFLICT`. |
| `.claude/agents/{reviewer,verifier,researcher,test-writer}.md` | seeded once; frontmatter `name`/`description`/`tools`. `verifier` is adversarial and defaults to `REFUTED`. |
| `.claude/skills/{run-tests,release-notes,incident-triage}/SKILL.md` | seeded once |
| `.claude/hooks/kit/...` | copied from the kit source. Each `<name>.json` is seeded from `<name>.example.json` only when it is missing, as `install-kit.ps1` does. A filled-in local `.json` in the source is never copied. |
| `.mcp.json` | with `--mcp`, deep-merged |

The preview prints a unified diff for each text file and one `+ kit` / `~ kit` line for each kit
file, then a summary (`create N, update N, unchanged N, kept N, conflict N`) and any notes.

`check` prints one line per item: `MISSING`, `DRIFTED` or `CONFLICT`. It exits 1 if there are any.
Drift means any of these:

- a managed file is missing;
- `settings.json` lacks a profile entry, such as a removed deny rule;
- a kept value clashes with the profile;
- a kit file differs from the source;
- an agent or skill is missing or has lost its frontmatter;
- hooks are wired but the kit is not installed.

A CLAUDE.md, agent or skill that you edited is **not** drift.

Exit codes: 0 preview done / applied / clean, 1 drift (`check`), 2 bad input. Invalid JSON in an
existing `settings.json` is bad input and fails closed: nothing is written.

## Notes

- Idempotent: a second `init` shows `unchanged` for everything and writes nothing.
- The source kit is only read. Tests check it byte-for-byte before and after.
- Changing profiles only adds. Merging `standard` over `locked` unions the lists, so `Edit` ends up
  in both `allow` and `ask`. To tighten a project, edit `settings.json` by hand (or start from a
  fresh one). Deep merge never removes anything.
- The vendor fragments (`bedrock/`, `vertex/`, `gateway/`) hold placeholders and env-var names
  only. Each folder's README says how credentials are obtained; none of them was run against a
  live provider.
- Permission rule strings follow Claude Code's `Tool(specifier)` syntax. Review the deny list
  against your Claude Code version before relying on it as the only control. The hook kit is the
  second layer.
