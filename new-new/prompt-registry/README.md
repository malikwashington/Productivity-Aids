# Prompt Registry

Versioned prompt files, strict `{{var}}` rendering, and a lock file that pins each prompt to the exact sha256 that passed evaluation.

**Technology:** Python 3.9+ standard library only

## Why

Answers *"is the prompt running in production the exact prompt that passed evaluation?"*.

A prompt is code that nobody reviews like code. A one-word tweak in a hotfix changes behaviour as
much as a code change, and usually leaves no trace. This applies the `report-pin`
certify/decertify model to prompts. The lock records each prompt's sha256 and the sha256 that last
passed evaluation. Editing a prompt **automatically** decertifies it, `verify` fails CI, and
nothing re-certifies itself. `mark-evaluated` is an explicit, dated, attributed act, normally done
by `../llm-eval` after its gate passes, and it needs that run's output folder (`--eval-run`) as proof.

## Usage

```bash
python prompt_registry.py --lock prompts.lock.json list
python prompt_registry.py --lock prompts.lock.json render --id triage-summary \
       --var ticket_text="disk full" --var audience=on-call
python prompt_registry.py --lock prompts.lock.json lock                 # record current shas
python prompt_registry.py --lock prompts.lock.json mark-evaluated --id triage-summary --by eval-bot --eval-run evals/out
python prompt_registry.py --lock prompts.lock.json verify               # CI: exit 1 on drift
python prompt_registry.py --lock prompts.lock.json diff --id triage-summary
```

```python
from prompt_registry import Registry
reg = Registry("prompts", "prompts.lock.json")
text = reg.render("triage-summary", {"ticket_text": "...", "audience": "on-call"})
reg.status("triage-summary")   # evaluated | changed-since-evaluation | never-evaluated | lock-stale | unlocked
```

### Inputs

`prompts/<name>.md` files that start with `key: value` front matter:

| Key | Meaning |
|---|---|
| `id` | required. Lower-case kebab or dot form, unique across the folder. |
| `version` | required. Your semantic version; it is part of the hashed file. |
| `vars` | comma list of the `{{placeholders}}` the body uses |
| `model_hint` | the model the prompt was written and evaluated for, e.g. `claude-sonnet-5-5` |
| `output_schema` | path to the JSON Schema the output must match (see `../structured-output`) |
| `owner_role` | a role, never a person |

Any other key is an error, so a typo cannot silently drop a field.

| Flag | Meaning |
|---|---|
| `--dir` | prompts folder (default `prompts/` beside the lock) |
| `--lock` | lock file (default `prompts.lock.json` beside the prompts folder) |
| `--var k=v` / `--vars-json` | render values |
| `--eval-run` | with `mark-evaluated` (required), the llm-eval output folder with `run.json` and `results.jsonl`. Refused (exit 1) unless the sha256 of `results.jsonl` matches `results_sha256` in `run.json`, at least one case for the prompt id passed and none failed, and every case for the prompt id carries `prompt_sha256` equal to the current prompt's sha256 (a run of an older text cannot certify an edited prompt). Stores `evaluation_ref = llm-eval:<64 hex>`; `verify` checks that shape but does not re-read the folder |
| `--sha` | with `mark-evaluated`, refuse unless the current sha starts with this one, so you mark exactly what was evaluated |

## Output

`prompts.lock.json` holds, for each prompt: `file, version, sha256, locked_at, evaluated_sha256, evaluated_at, evaluated_by, evaluation_ref`. `mark-evaluated` also saves `.prompt-snapshots/<sha256>.md`, which `diff` compares against the current file.

Exit codes: 0 ok, 1 a verify finding or a refused mark, 2 bad input (a lint error, an unknown id, or bad vars).

## Notes

- **Strict rendering.** Each of these is an error: a declared var that was not supplied, a supplied var that is not declared, a placeholder that is not declared, a declared var that is never used. Values are substituted in one pass, so a value containing `{{x}}` stays literal. This matters when the values are user text.
- Only `{{identifier}}` is a placeholder. Other braces, such as JSON examples in the prompt, are left alone.
- The sha256 covers the whole file, front matter included, after line endings are normalised. A git `autocrlf` checkout on Windows does not cause false drift.
- `lock` never certifies anything. It records the new sha and leaves `evaluated_sha256` alone, so an edited prompt shows `changed-since-evaluation` until it is evaluated again.
- Commit `prompts.lock.json` and `.prompt-snapshots/`. Like a report pin, the lock is only useful if it is older than the change it checks.
- **Lock check.** `lock` and `verify` go through `version_lock` in `content-pins` (found by name through `_kitpath`, loaded on first use). The lib builds the digests (one identity cannot carry two contents) and finds a prompt whose content changed under its version. The lockfile stays this module's own: keyed by prompt id, bare sha256 hex, the five statuses. A prompt whose version changed with its content reads as `lock-stale`, as before. A registry with no prompts does not consult the lib: it reads empty as `ok` with an empty lock and as "prompt file is gone" per entry otherwise, where the lib alone would say inconclusive.
- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `content-pins`.
