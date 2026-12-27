# Handover Pack

Generate the day-one / day-90 documentation set for a project from one `project.json` manifest,
and fail CI when the docs drift from it.

**Technology:** Python 3.9+ (stdlib only), Markdown + Mermaid, one self-contained HTML page

## Why

Answers *"could someone who has never seen this system run it tomorrow, and does the paperwork
still describe the system we actually have?"*. A handover written by hand at the end of a project
is late, inconsistent from one document to the next, and stale by the first change after it. Here
the manifest is the single source of truth: components, environments, data classes, SLOs, RACI,
risks and on-call routing. Every document is rendered from it.

People never appear in the pack, only roles. A handover that names people is wrong the day someone
leaves, and it is a privacy problem besides.

## Usage

```bash
python handover_pack.py check  --manifest project.json                       # validate; lists every error
python handover_pack.py build  --manifest project.json --out docs/handover --html
python handover_pack.py verify --manifest project.json --out docs/handover --html   # CI: exit 1 on drift
python handover_pack.py build  --config handover-pack.example.json --prune    # settings from a file
```

### Inputs

`project.json` (start from `project.example.json`, a fictional five-component service):

| Key | Content |
|---|---|
| `name`, `purpose` | the system, in one line each |
| `components[]` | `name` (kebab, becomes a file name), `type`, `stack`, `owner_role`, `description`, `repo`, `depends_on` (component or external names), `endpoints[]` (`name`, `url`, `purpose`), `runbook[]` |
| `components[].runbook[]` | `symptom`, `why`, `check`, `fix`, `not_applicable`, `escalation`. `check` and `fix` may be lists of steps. All six are required: a runbook entry without *why* and *when this does NOT apply* gets misapplied |
| `externals[]` | systems you depend on but do not own: `name`, `purpose`, `contact_role` |
| `data_classes[]` | `name`, `description`, `handling` |
| `envs[]` | `name`, `purpose`, `promotes_from`, `approver_role`, `data_classes` allowed, `url` |
| `slos[]` | `component`, `sli`, `objective` (`99.5%`), `window` (`30d`), `measurement` |
| `raci[]` | `activity`, `R`, `A` (exactly one), `C`, `I`: all roles |
| `risks[]` | `id`, `title`, `likelihood` and `impact` (`low`, `medium` or `high`), `mitigation`, `owner_role`, `status` |
| `oncall` | `hours`, `rotation_role`, `channel`, `routing[]` (`severity` sev1–sev4, `meaning`, `response`, `route_to_role`, `channel`), `escalation[]` (roles) |
| `onboarding` | optional `day_one[]` and `day_ninety[]` checklists. Sensible defaults otherwise |

`check` rejects a manifest that:

- uses a role that is not lowercase-kebab (`Jane Smith` fails, `platform-lead` passes);
- contains an email address;
- has a dependency, data class or environment that names nothing;
- has a duplicate component;
- has more than one accountable role on a RACI row;
- has an incomplete runbook entry, or an invalid severity or risk level.

Run settings (`handover-pack.example.json`): `manifest`, `out_dir`, `html`, `adr_index` (a
relative link to `adr-log`'s index). CLI flags override them.

## Output

| File | Content |
|---|---|
| `INDEX.md` | purpose, counts, **day one** and **by day 90** checklists, links to everything, and the manifest hash |
| `ARCHITECTURE.md` | Mermaid flowchart (solid arrows for our components, dashed for externals, colour by type), the dependency start-up order, and the external systems |
| `COMPONENTS.md` | a summary table, then each component with owner, depends-on, used-by, source and endpoints |
| `ENVIRONMENTS.md` | environments, the promotion path, data classes, and a class × environment matrix (where each class may live) |
| `RACI.md` | activity × role matrix |
| `RUNBOOK-<component>.md` | health endpoints, then each entry as symptom → why it happens → check → fix → when this does NOT apply → escalation |
| `ONCALL.md` | hours, routing by severity, the escalation path, the first five minutes, and runbook links |
| `SLOS.md` | SLIs and objectives, with the computed error budget (`0.5% (216 min / 30d)`) |
| `RISKS.md` | risks sorted by likelihood × impact |
| `HANDOVER.html` | optional: everything on one printable page, including the current hand-written notes |

Every file starts with a generator marker and `<!-- last_updated: YYYY-MM-DD -->`.

- **Notes survive.** Whatever you write between `<!-- NOTES:START -->` and `<!-- NOTES:END -->`
  is carried into every regeneration.
- **Hand-maintained files are never touched.** A file without the marker is left alone, and
  `<name>.generated.md` is written beside it instead.
- **`last_updated` only moves when content moves.** A rebuild with no change reports `unchanged`
  and keeps the old date.
- **`verify`** exits 1 when any document is missing or differs from what the manifest would
  produce, or when a runbook belongs to a component that no longer exists. Notes do not count as
  drift. `build --prune` deletes stale generated runbooks, but never hand-written files.

Exit codes: 0 clean, 1 drift or manifest errors, 2 bad input (nothing is written).

`verify` finds runbooks whose component has left the manifest through `generated_artifact` in the `artifacts` lib, found by name through `_kitpath.py`; a missing lib exits 2. `_kitpath.py` is a copy of the registry's, because this folder is vendored on its own and has to find the registry from where it sits (drift group `kitpath`).

## Notes

- Mermaid is shown as source in the HTML, because the page carries no JavaScript, so it prints
  and archives anywhere. The markdown renders the diagram in any Mermaid-aware viewer.
- Grow runbooks from incidents. Every incident adds a manifest entry, and the next on-call
  engineer inherits it. That is the day-90 item "every incident since day one has a runbook
  entry".
- Pair with `adr-log` (`--adr-index ../adr/README.md`) for the *why*. The pack covers the *what*
  and the *how*.
- Map roles to people in your access-managed directory or rota tool, never in this repo.
