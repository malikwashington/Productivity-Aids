# Pattern library seed

Lessons mined from the repository survey, written as ready-to-split pattern-library entries.

`devtools/library_checklist.py` reads a library of one Markdown file per entry, under
`<library>/patterns/` and `<library>/anti-patterns/`. That library does not exist yet and
`$PATTERN_LIBRARY` is unset, so this file is its seed.

## How to seed from this file

```sh
# preview what would be written
python3 new-v3/seed_pattern_library.py --library "<library-dir>"

# write the entries
python3 new-v3/seed_pattern_library.py --library "<library-dir>" --apply

# then point the checklist at it
export PATTERN_LIBRARY="<library-dir>"
python3 devtools/library_checklist.py new-new/policy-check/policy_check.py
```

Each entry below sits between `<!-- ENTRY path=... -->` and `<!-- END ENTRY -->`. The splitter
writes the bytes between those markers to `<library>/<path>`, verbatim. Nothing else in this file
is written, so prose outside the markers is free-form.

## The entry contract this seed follows

Fields the checklist's parser actually reads:

| Field | Where | Why it matters |
|---|---|---|
| `id`, `title` | front matter | `title` words are weighted 3x in term matching |
| `languages: [...]` | front matter | an entry is only offered when a target file is in one of these; omit to offer it for every language |
| `tags: [...]` | front matter | weighted 3x, like the title |
| `sources: - desc\|path, path` | front matter | the text **after** the `\|` is split on commas; anything path-shaped becomes a **cited** hit, which outranks every term match |
| `> one line` | first blockquote in body | the summary, weighted 3x |
| `## Counter` | body section | its first non-empty line is what the checklist prints as the fix |

Two consequences worth knowing before editing:

- **`sources:` paths are the targeting mechanism.** They are matched against the files a test writer
  passes in, relative to the git work tree. So they cite paths in **this kit** — the module the lesson
  governs — not the repository the lesson was observed in. An entry citing `new-new/policy-check/policy_check.py`
  fires as a regression test to pin the moment anyone writes tests for that module. An entry citing a
  path that exists nowhere in the consuming project is dead weight.
- **Backticked paths in the body also count as citations.** Any path-shaped backticked span is added to
  `cited_paths`, so do not casually backtick a path you do not want to target.

Body shape is `## Symptom` / `## Cause` / `## Counter` / `## Evidence`, with `Cause` non-optional —
which is itself one of the entries below (`symptom-cause-fix`). `verified:` is a per-entry date so a
stale entry can be recognised rather than merely doubted.

## Governance

Every entry is abstracted. No company, client, product, person, host, account, workspace, database or
table identifier appears, and no proprietary code, config or SQL is reproduced. Where a lesson came
from a specific estate, the evidence is stated as a shape ("an estate with ~130 functions on one role")
rather than a citation. Observed constants are kept, because a constant is the reusable part.

Rendering note: entry blocks contain raw `---` front matter, which a Markdown preview will draw as
horizontal rules. That is expected; the file is built to be split, not read in a renderer.

---

# The eight failure classes

Almost none of what is worth learning here is repo-specific. The repositories are evidence; the classes
below are the subject. Each class is one mistake wearing different costumes, and the same costume keeps
turning up in unrelated systems — a CI pipeline, a data job, an API client and an agent loop can all
make the identical error.

Read this section first. The entries underneath are the individual sightings.

### 1. Something that did not run reported success

The dominant class in this estate by a wide margin. A gate whose runtime was absent, a rule with no
declared tolerance, a manifest that resolved to zero governed items, a stage that processed an empty
input set, a verdict initialised to pass, a field nothing reads — all green, all doing nothing. The
common cause is that "nothing to do" and "did nothing" share a representation, and exit 0 is the
default for every path that is not the check's own logic.

**The general counter: assert positive evidence of work, never the absence of error.** Report the count
of things actually examined, and fail when it is zero unless emptiness was explicitly declared.

`cannot-run-reads-as-passed` · `silent-gate-decay` · `advisory-by-default` · `verdict-defaults-to-pass`
· `early-return-skips-applicable-rule` · `empty-authority-set-noops-silently` ·
`green-stage-beside-zero-output` · `valid-but-empty-output` · `absent-file-means-nobody-looked` ·
`inert-config-field`

### 2. Two owners of one fact

Two systems write one field, two expression forms describe one step, many components share one role, a
vendored copy diverges from its canonical, an exemption's own source is unguarded. Nothing errors,
because each writer is individually correct. The damage appears only when they disagree, and by then
neither side's history explains it.

**The general counter: name the single owner of every fact, in writing.** Where two writers already
exist, recording which one owns it is the fix — the second writer is the bug.

`two-writers-one-field` · `silent-precedence` · `shared-role-only-grows` · `self-grantable-carve-out`
· (backlog) `vendored-copy-drift`

### 3. Evidence that does not describe what shipped

A report computed before the pass that mutated the artifact. A baseline whose as-of time was guessed
from a file name. A result that cannot be traced to the normalisation rules that produced it. A fan-out
summary that reads as complete because the workers who failed contributed nothing. The evidence is
real; it just describes a different state of the world than the one being decided about.

**The general counter: bind evidence to the thing it describes with a hash, and produce it after the
last mutation.** Declare partial coverage explicitly — implied-complete coverage is false assurance.

`report-predates-the-artifact` · `inferred-baseline-as-of` · `rules-written-into-the-evidence` ·
`declared-partial-coverage` · `evidence-by-reference`

### 4. Identity and credentials leaking into artifacts

A token passed as an input, embedded in a URL, written to a credential file and exported to the
environment — four reasonable hops that compose into a disclosure. Connection parameters in the file
that instructs an agent. An operator's home path, and therefore account name, baked into generated
metadata and tracebacks. A person's name recorded where a role belonged.

**The general counter: treat every generated artifact as published content**, subject to the same rules
as prose. Normalise paths against a declared root, reference secrets rather than carrying them, and
record roles rather than people.

`token-written-to-a-credential-file` · `credentials-in-the-instruction-file` ·
`operator-identity-in-generated-output` · `role-not-person`

### 5. A check asserting more than it can actually know

A write-time hook hard-failing on missing artifacts it cannot distinguish from inherited debt. A cheap
pre-filter tuned for precision when only recall is safe. A binary verdict where the estate lives in the
middle band. A policy with three outcomes forced onto two. A hook placed where the code lives rather
than where the enforcement belongs.

**The general counter: match the severity to what the check can establish at that point.** Teeth on an
active lie, a warning on absence, advisory where context is thinnest — and a third outcome whenever the
honest answer is "ask".

`severity-by-what-the-check-knows` · `prefilter-is-strict-superset` · `deny-allow-ask` ·
`binary-pass-fail-band` · `hook-in-shared-package`

### 6. Distributed identity resolved by name

Updates converge by name, so a rename strands every installed consumer silently. A version computed on
a branch collides with every other branch computing the same next number. A pinned wrapper whose inner
references still float. A model id pinned where it will survive a migration unnoticed.

**The general counter: decide what the identity actually is, and compute it from content or at the
moment of merge — never from a mutable label on a branch.**

`rename-distributed-package` · `bump-on-contributor-branch` · `pinned-wrapper-unpinned-inner` ·
`model-id-pinned-in-delegate` · `tag-an-image-by-its-inputs`

### 7. Knowledge that decays with no signal

A pin without the incident that caused it gets simplified away by a reasonable cleanup. An entry with a
fix but no cause becomes a lookup table, so the same defect is re-hit in a new disguise. A decision
record without its rejected options gets re-litigated annually. A name written where a role belonged
never looks stale.

**The general counter: every durable record carries its cause, its date, and what was rejected** — the
three things that let a future reader tell live knowledge from residue.

`symptom-cause-fix` · `append-only-pins-with-their-incident` · `capture-then-promote` ·
`record-the-rejected-option`

### 8. Cost or liveness measured by the wrong proxy

Budget read off the result, after the call that could not be afforded has been paid for. Liveness
inferred from elapsed time, which measures patience rather than progress. A resource treated as free
because nothing is listening on it yet. A credential refreshed on expiry rather than before it.

**The general counter: measure the thing itself, not a correlate** — spend before the call, movement
rather than duration, an explicit claim rather than an observed absence.

`budget-checked-after-the-call` · `liveness-by-movement` · `claim-a-scarce-resource-at-selection` ·
`refresh-margin-before-expiry`

### Corroboration status

Classes 1, 3 and 5 are corroborated across multiple unrelated repositories and are the most load-bearing
so far. Classes 2, 4 and 6 are each seen in more than one. Classes 7 and 8 currently rest largely on one
estate each and should be treated as provisional until a later repo either confirms or weakens them.
Update this paragraph as repos land — a class confirmed independently is worth more than a class with
more entries.

---

# Anti-patterns

Each of these is a test that must fail on the bad version.

<!-- ENTRY path=anti-patterns/cannot-run-reads-as-passed.md -->
---
id: cannot-run-reads-as-passed
title: A check that cannot run reads as a check that passed
tags: [gates, fail-closed, ci]
verified: 2026-12-21
sources:
  - gate runtime absent, scan reported clean|new-new/policy-check/policy_check.py, new-new/ci-entrypoint/ci_entrypoint.py
---

> A gate whose runtime, config or input is missing exits 0 and is indistinguishable from a gate that ran and found nothing.

## Symptom
The pipeline is green. The gate never executed — its interpreter was absent, its config failed to
parse, or its input was empty — and the absence was reported as success.

## Cause
Exit 0 is the default for most failure paths that are not the check's own logic: a missing
dependency, an unreadable config, a caught exception around the whole body. "No findings" and
"no run" collapse onto the same code.

## Counter
Fail closed and distinguish the three states: clean (0), finding (1), could-not-run (2). In scan mode
a missing runtime is exit 2, never 0. In hook mode it blocks only writes within its own scope, so an
absent runtime never bricks unrelated work. A skipped check is reported as
not-applicable-with-a-reason, never as silent absence.

## Evidence
Observed as a live control weakness: two write gates allowed on unparseable stdin, so malformed input
was an open door rather than a closed one.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/silent-gate-decay.md -->
---
id: silent-gate-decay
title: A gate that silently stopped firing
tags: [gates, tests, pins]
countered_by: [append-only-pins-with-their-incident]
verified: 2026-12-21
sources:
  - rule present, matcher unreachable, suite still green|new-new/golden-run/golden_run.py, new-new/policy-check/policy_check.py
---

> A gate that no longer fires is worse than no gate, because everyone still believes it is there.

## Symptom
A rule exists, its tests pass, and it has not reported a finding in months. The matcher's scope was
narrowed, the file it reads moved, or a refactor made the branch unreachable — and nothing failed.

## Cause
The suite only ever asserts the good case. A test that passes against a *broken* gate is decoration:
it proves the gate does not produce false positives, which an unconditional `return 0` also achieves.

## Counter
Every rule ships with a fixture that MUST fail it, and the pin is proved by breaking the gate once and
watching the suite go red. Assert both the exit code and the message, because the right code with the
wrong message means it fired for the wrong reason. Close the suite with an estate pin: run the gate
against the real repository and require clean, so the invariant holds estate-wide and not only for
fixtures.

## Evidence
In one estate a gate's matcher made two of its four advertised scopes unreachable; the suite was green
throughout. A separate gate had an early return that skipped a second applicable check.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/advisory-by-default.md -->
---
id: advisory-by-default
title: A quality rule with no declared tolerance never fails the run
tags: [data-quality, gates, config]
countered_by: [severity-by-what-the-check-knows]
verified: 2026-12-21
sources:
  - framework upgrade converted enforcing rules to advisory|new-new/dq-assert/dq_assert.py, new-new/policy-check/policy_check.py
---

> When "no tolerance declared" means "never fails", severity becomes decoration and an upgrade can disarm every rule at once.

## Symptom
Rules are configured with a criticality, the run is green, and nothing has ever blocked. A framework
upgrade silently reclassified every previously-enforcing rule as advisory and no diff showed it.

## Cause
The default for an unspecified tolerance is permissive. Criticality is recorded but never consulted,
so a rule's declared severity and its actual enforcement are two unrelated facts.

## Counter
Enforcement is explicit in the config, and the tool refuses a rule declaring a severity it cannot act
on (exit 2). Ship a new rule at zero tolerance to learn the steady state, watch it for a week, then set
the tolerance slightly above steady state and record a revisit date. Never set a loose tolerance up
front "just in case", and never use a tolerance to quieten a rule that should have been a warning.

## Evidence
Observed in a quality framework where a rule with no tolerance could not fail whatever its stated
criticality.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/verdict-defaults-to-pass.md -->
---
id: verdict-defaults-to-pass
title: A verdict that defaults to pass
tags: [gates, evaluation, fail-closed]
verified: 2026-12-21
sources:
  - no evidence path returned pass|new-new/llm-eval/llm_eval.py, new-new/dq-assert/dq_assert.py
---

> Initialising a verdict to pass means every path that forgets to set it reports success.

## Symptom
A scorer, evaluator or check returns pass for an input it never actually examined — an empty response,
a parse failure, a branch that fell through.

## Cause
`status = "pass"` at the top of the function. Every early return, exception handler and unhandled shape
inherits it, and there is no state meaning "did not establish".

## Counter
Three states, defaulting to inconclusive. Move to pass only on positive evidence, to fail only on
failure evidence. Inconclusive is reported, counted and never folded into either neighbour.

## Evidence
Pairs with the structured-output failure mode where schema-valid-but-empty output passes every check
and means nothing.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/early-return-skips-applicable-rule.md -->
---
id: early-return-skips-applicable-rule
title: Returning on the first passing rule instead of the first failing one
tags: [gates, control-flow]
verified: 2026-12-21
sources:
  - early return skipped a second applicable check|new-new/policy-check/policy_check.py
---

> Evaluating rules until one passes means the rules after it never run.

## Symptom
Two rule classes apply to an input. The first finds nothing, the function returns, and the second —
which would have denied — is never reached.

## Cause
A loop written to find a reason to allow rather than a reason to deny, usually because the pass case
was the one under test.

## Counter
Evaluate every applicable rule class, then deny on the first hit. Returning early is correct only for
a deny, never for a pass. A test asserts that an input tripping only the *last* rule is still denied.

## Evidence
Found as a live control weakness in a gate battery whose suite was otherwise green.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/non-unique-key-comparison.md -->
---
id: non-unique-key-comparison
title: Comparing two datasets on a key that is not unique
tags: [reconciliation, data-quality, keys]
verified: 2026-12-21
sources:
  - comparison keyed on a non-unique column|new-new/recon/recon.py
---

> A key that is not unique on both sides is not a key, and every difference it reports is arithmetic rather than fact.

## Symptom
A parity comparison reports thousands of differences. The key column repeats on one side, so rows
fan out against each other and the counts are meaningless.

## Cause
The key is assumed from its name. Uniqueness and completeness are never tested before the join.

## Counter
Test the key before comparing: unique on each side, and complete. Record blank counts per key column
and a uniqueness verdict per side in the result artefact. A blank key is handled by substituting a
typed placeholder on both sides, not by dropping rows — dropping silently shrinks the comparison.
Non-uniqueness still disqualifies the key outright. Better candidate keys may be suggested within a
stated bound, never applied without a recorded human decision.

## Evidence
A harness that had previously dropped blank-key rows replaced that rule with two-sided placeholder
substitution for exactly this reason.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/silent-precedence.md -->
---
id: silent-precedence
title: Two ways to express one step, and one silently wins
tags: [config, contracts, usability]
verified: 2026-12-21
sources:
  - script ran and declarative rules were ignored without notice|new-new/config-contract/config_contract.py
---

> When a step can be written two ways and both are supplied, choosing one without saying so generates bugs indefinitely.

## Symptom
A transformation is configured declaratively and also as a script. The script runs. The declarative
rules are ignored, nothing reports it, and the rules are maintained for months in the belief that they
are live.

## Cause
Precedence is implemented but undocumented and unannounced — a natural consequence of adding the second
expression form later.

## Counter
A module offering two ways to express the same step either refuses both-at-once as bad input (exit 2)
or prints which one it chose and why. Silent precedence is never acceptable. Prefer refusal: it
surfaces the ambiguity at the only moment someone can cheaply resolve it.

## Evidence
Observed in a standardisation framework where script and rules could both be present.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/inferred-baseline-as-of.md -->
---
id: inferred-baseline-as-of
title: Treating an inferred export date as the baseline's as-of time
tags: [reconciliation, baselines, time]
countered_by: [rules-written-into-the-evidence]
verified: 2026-12-21
sources:
  - as-of inferred from file name for 31 of 33 baselines|new-new/recon/recon.py
---

> A baseline is only as good as its as-of time, and that time is usually guessed from a file name.

## Symptom
A comparison reports hundreds of row differences across unrelated reports. The baseline was exported
some unknown time before the query ran, and a slowly-changing hierarchy moved in between. One baseline
in a batch turns out to be months old and reads as a filter difference.

## Cause
The as-of date is taken from a folder or file name. A scheduled export is named after its run time, an
ad-hoc one carries only an opaque id, and neither is the time the data was actually as-of.

## Counter
Record four facts per baseline, not one: the as-of date; **whether it came from the file's own content
or was inferred**; the gap in days; and a staleness verdict. State plainly that the gap is a date
subtraction and not elapsed time — a comparison date in one calendar minus an export date of unstated
timezone — so no calendar may be asserted. Make the judgement calendar-robust instead: a threshold of
two days or more flags the same records under every reading.

## Evidence
In the surveyed estate the as-of was inferred for 31 of 33 baseline records. A report whose predicate
was "today" differed across a midnight rollover between export and query; re-running 42 minutes earlier
matched every key.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/binary-pass-fail-band.md -->
---
id: binary-pass-fail-band
title: A binary pass/fail where the estate lives in the middle
tags: [gates, thresholds, reporting]
countered_by: [severity-by-what-the-check-knows]
verified: 2026-12-21
sources:
  - two-band verdict forced ignore-or-block on small mismatches|new-new/dq-assert/dq_assert.py
---

> With only pass and fail, a 0.3% mismatch must either be ignored or must block, and both are wrong.

## Symptom
A check is permanently disabled, or permanently waived, because its only failure mode is total. Small
persistent differences have nowhere to be recorded.

## Cause
Two bands. The middle — real, bounded, worth watching, not worth blocking — has no representation, so
it gets forced into whichever neighbour is less disruptive.

## Counter
Three bands, ordered, worst wins. Declare the edges per test (row count: 0% pass, at or under 5%
observation, above that fail; per-column value match: 99.9% or better pass, above 90% observation, 90%
or under fail). Roll a report up by taking the **worst** status over an explicitly ordered vocabulary
so one fail is never diluted. Keep "approved exclusion" and "retest required" as distinct statuses
rather than folding them into pass or fail — they carry different actions.

## Evidence
Band edges above are the ones a working parity harness settled on.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/bump-on-contributor-branch.md -->
---
id: bump-on-contributor-branch
title: Bumping the version on a contributor branch
tags: [release, versioning, merge]
verified: 2026-12-21
sources:
  - several in-flight branches each claimed the same next version|new-new/release-version/release_version.py
---

> With several changes in flight, every branch computes the same next version and they collide at merge.

## Symptom
Two merged changes carry the same version number, or a version moves backward. Each branch bumped from
the base it forked at, and the later merge overwrote the earlier one's claim.

## Cause
The bump is computed on the branch, against the branch's own notion of current. Correctness depends on
merge order, which the author cannot see.

## Counter
Apply the bump at merge time, read from the live default branch — current plus one. A missing bump is a
merge-time checklist line, not a review finding. A version moving **backward** is the real defect and is
worth its own assertion. Remember the bump is the delivery mechanism: a fix that shipped without one
never reached anyone, so "it didn't arrive" and "it wasn't released" are the same symptom.

## Evidence
Observed in an estate with a queue of concurrent plugin changes.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/rename-distributed-package.md -->
---
id: rename-distributed-package
title: Renaming a package that is already distributed
tags: [release, packaging, distribution]
verified: 2026-12-21
sources:
  - rename stranded installed consumers with no update path|new-new/release-version/release_version.py
---

> Updates converge by name, so a rename strands every installed consumer with no update path.

## Symptom
A package is renamed for clarity. Existing installs never update again. They do not error — they simply
stop receiving changes, and nobody notices until a fix fails to arrive.

## Cause
The identity a consumer resolves updates against is the name. Renaming creates a new identity and
abandons the old one, silently.

## Counter
Never rename a distributed package. Solve "where did it go?" with metadata — a description, a pointer,
a deprecation note — while the name stays fixed forever. If a rename is genuinely unavoidable, it is a
migration with a shim, not a rename.

## Evidence
Reasoned from a distribution model where installed consumers poll by name.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/pinned-wrapper-unpinned-inner.md -->
---
id: pinned-wrapper-unpinned-inner
title: Pinning a composite action without pinning the actions inside it
tags: [ci, supply-chain, pinning]
verified: 2026-12-21
sources:
  - three rounds of re-pinning a composite action|new-new/pipeline-lint/pipeline_lint.py, new-new/supply-chain-check/supply_chain_check.py
---

> A pinned wrapper whose inner steps float is not pinned; the SHA proves only the outer layer.

## Symptom
Every action reference carries a full commit SHA and the lint passes, yet a build changes behaviour
without any change in the repository.

## Cause
A composite action is a program. Pinning its entry point says nothing about the versions it resolves
internally at run time.

## Counter
Prefer first-party actions, or inline the steps so every resolved reference is visible and pinnable.
Where a composite is unavoidable, pin it *and* assert its inner references, and record the reason next
to the pin so the next reader does not simplify it away.

## Evidence
One repository's history shows three rounds: remove a third-party action entirely, then re-add a
version whose inner action is itself pinned.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/hook-in-shared-package.md -->
---
id: hook-in-shared-package
title: Shipping an enforcement hook in the package everyone installs
tags: [hooks, packaging, agents]
verified: 2026-12-21
sources:
  - hook fired on every write in every unrelated session|new-new/agent-loop/agent_loop.py, new-new/git-hooks/git_hooks.py
---

> A hook inside a widely-installed package fires on every write in every unrelated project, and duplicated copies register twice.

## Symptom
Unrelated work slows down or is blocked by a rule that has nothing to do with it. Costs appear on every
matched call. A vendored second copy of the hook means it runs twice.

## Cause
The hook was placed where the code lives rather than where the enforcement belongs, so its blast radius
is the install base rather than the work it governs.

## Counter
Route enforcement through the consumer's single write choke point, and wire a gate into the few
chokepoints rather than into N callers. Keep observer and hook scripts sole-owned — never vendored —
since a duplicated copy means duplicate registration. Apply the hook-placement litmus: deny-hooks are
safety-only (universal, deterministic, irreversible, judgeable from the write alone, near-zero false
positives). Everything else decomposes into docs, then an advisory post-write warning, then the gate
battery where the whole diff is visible, then review for the residue. Every proposed hook must answer
"why can't this be a gate?" — safety hooks guard the session, gates guard the work.

## Evidence
Observed in a plugin estate where a hook in the common package affected every consumer.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/model-id-pinned-in-delegate.md -->
---
id: model-id-pinned-in-delegate
title: A model id pinned inside a delegate definition
tags: [agents, models, drift]
verified: 2026-12-21
sources:
  - pinned delegate id survived a model migration unnoticed|new-new/model-registry-drift/model_registry_drift.py
---

> A model id written into a delegate definition survives a migration silently, so part of the system keeps calling the old model.

## Symptom
The platform migrates to a new model. The top-level calls move; delegates keep running the retired one.
Nothing errors, and the behavioural difference is attributed to anything else.

## Cause
The delegate definition is configuration that looks like code and is reviewed once. Nothing re-checks
whether its pinned id is still the intended one.

## Counter
Delegates inherit the parent's model; never pin an id inside a delegate definition. Separately, assert
that the model which **served** a run is the model requested, and pin the full id rather than an alias —
aliases resolve differently across client versions, and CI installs fresh every run.

## Evidence
Reasoned from a multi-agent estate with per-delegate definitions.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/budget-checked-after-the-call.md -->
---
id: budget-checked-after-the-call
title: Checking the budget after the call instead of before it
tags: [cost, agents, llm]
verified: 2026-12-21
sources:
  - final result inspection overshot by a whole session|new-new/llm-client/llm_client.py, new-new/agent-loop/agent_loop.py
---

> Reading spend off the result means the call you could not afford has already been paid for.

## Symptom
A budget cap is configured and is exceeded anyway, sometimes by a large multiple. The overage equals
roughly one unit of work.

## Cause
Spend is inspected on the result message. By then the request is complete. With fan-out the error
multiplies: each delegate checks its own result, and nobody checks the total before dispatch.

## Counter
Check before the call, not after the result. Hold one budget for the whole fan-out: declare maximum
concurrency and depth, and attribute every delegate's spend to the parent, or N delegates each get the
full cap. Budget the briefing too — each delegate pays its own context cost before any useful work, so
fan-out must be budgeted rather than merely capped.

## Evidence
Observed directly: a fan-out whose per-child caps summed to many times the intended total.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/inert-config-field.md -->
---
id: inert-config-field
title: A configuration field that nothing reads
tags: [config, contracts, usability]
verified: 2026-12-21
sources:
  - inert list removed after verifying no consumer read it|new-new/config-contract/config_contract.py
---

> A field that looks like configuration and does nothing is worse than no field: it is filled in, has no effect, and produces no error to chase.

## Symptom
Someone populates a documented key and the behaviour does not change. There is nothing to debug,
because nothing is wrong — the key has no consumer.

## Cause
A field outlives the feature it configured, or ships ahead of one that is never built. Nothing ties a
declared key to a reader.

## Counter
Check for declared keys that no consumer reads, and fail or warn on them. Removing an inert field is a
fix, not a regression. Where a key is deliberately reserved for later, say so in the contract so the
absence of effect is documented rather than discovered.

## Evidence
One project template removed an inert list after verifying nothing read it.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/one-shot-statement-in-redeployed-file.md -->
---
id: one-shot-statement-in-redeployed-file
title: A one-time statement living in a file that is redeployed
tags: [sql, migrations, deploy]
countered_by: [generate-hash-order-attribute]
verified: 2026-12-21
sources:
  - recurring add-run-comment-out cycle across six datasets|new-new/sql-migrate/sql_migrate.py
---

> A one-time cleanup placed in a redeployed file has to be commented out again after every run, forever.

## Symptom
The repository history shows a recurring three-commit cycle: add a one-time block, run it, comment it
out again. Repeated per dataset, with an explicit "comment out the block after its run" commit each
time.

## Cause
There is no place for a statement that must run exactly once, so it goes in the file that gets
redeployed, and the discipline of disabling it afterwards becomes a manual step that must never be
forgotten.

## Counter
One-shot statements belong in a migration with an execution ledger that records whether each step has
run. The redeployed file holds only statements that are safe to re-apply. If you recognise the
add-run-comment-out cycle in your own history, that is the diagnosis.

## Evidence
Observed for at least six datasets in one repository's commit history.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/two-writers-one-field.md -->
---
id: two-writers-one-field
title: Two writers of one infrastructure field
tags: [iac, drift, deploy]
verified: 2026-12-21
sources:
  - redeploy with an unchanged image parameter rolled a function back|new-new/drift-watch/drift_watch.py, new-new/deploy-promote/deploy_promote.py
---

> Infrastructure-as-code compares the value it last deployed, not what is live, so a second writer's change is invisible until a redeploy reverts it.

## Symptom
A pipeline updates a running component out of band. Redeploying the stack with an **unchanged**
parameter leaves it alone — but any later change to that parameter rolls the component back to whatever
the template names.

## Cause
Two systems own one field. The template's diff is against its own last-applied value, so it cannot see
the other writer at all.

## Counter
One owner per field, recorded. Where a pipeline owns a value at run time, the template must not declare
it; where the template owns it, the pipeline must not write it. Recording which one owns it is the fix —
two writers is the bug.

## Evidence
Observed where a deployment pipeline and a stack template both set a function's image.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/shared-role-only-grows.md -->
---
id: shared-role-only-grows
title: A role shared by many components can only grow
tags: [access, least-privilege, iac]
verified: 2026-12-21
sources:
  - an estate with ~130 components on one role|new-new/access-review/access_review.py, new-new/policy-check/policy_check.py
---

> Once many components share one role, every component's needs are unioned onto it and nothing can ever be removed.

## Symptom
A single role accumulates permissions over years. Its history shows capabilities bolted on, then a
permissions boundary added to cap what the union can do.

## Cause
Removing a permission requires proving no sharer needs it. With enough sharers that proof is never
cheap, so the only safe edit is addition.

## Counter
Do not share a role across components. Once sharing has happened a boundary is the only real cap, so
add one — but treat it as containment, not a fix. Note the related trap: a permissions boundary
silently defeats a newly granted action, so the component deploys fine and every call fails at run time
with an access denial. Check the boundary, not just the policy.

## Evidence
One estate carried roughly 130 components on a single role, with mail permissions and then a boundary
added over time.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/valid-but-empty-output.md -->
---
id: valid-but-empty-output
title: Structured output that is schema-valid and empty
tags: [llm, structured-output, validation]
verified: 2026-12-21
sources:
  - valid-but-empty passed every check and meant nothing|new-new/structured-output/structured_output.py
---

> Schema-valid-but-empty is the dangerous case: it satisfies every check and carries no information.

## Symptom
A pipeline reports a clean run with zero findings. The model returned a well-formed envelope with an
empty payload, and validation — which only asks whether the shape is right — approved it.

## Cause
Validation answers "did it parse" and not "did it say anything". An empty list is a legal list.

## Counter
Record **how** structured output was obtained, not just whether it validated: vendor-schema-enforced,
text-extracted fallback, schema-valid-but-empty, or unparseable. Treat valid-but-empty as its own
state, distinct from both success and failure. Pair with partial acceptance: return accepted plus
rejected-with-reason rather than all-or-nothing, and clamp an out-of-range enum to a documented default
instead of discarding the batch — but log every clamp, because one bad row should not throw away the
other forty-nine.

## Evidence
Reasoned from a structured-output path with a text-extraction fallback.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/absent-file-means-nobody-looked.md -->
---
id: absent-file-means-nobody-looked
title: Deleting a finding file because it is empty
tags: [evidence, reporting, provenance]
verified: 2026-12-21
sources:
  - refusal list kept when empty, with the date checked|new-new/report-contract/report_contract.py
---

> An absent file means nobody looked; an empty one means checked and clean. Deleting the empty file destroys that distinction.

## Symptom
A report has no findings section. It is impossible to tell whether the check ran and found nothing or
was never run, and the question is re-litigated every review.

## Cause
Empty output looks like noise, so it is tidied away. The information was never in the contents — it was
in the file's existence plus its date.

## Counter
Keep the empty file, carrying the date checked and the evidence that it was checked. Write an unused
reporting lane as an explicit "none". A skipped check is not-applicable-with-a-reason, never silently
absent.

## Evidence
One estate keeps its refusal list even when empty, with the date checked recorded on it.
<!-- END ENTRY -->

---

# Patterns

<!-- ENTRY path=patterns/severity-by-what-the-check-knows.md -->
---
id: severity-by-what-the-check-knows
title: Tier severity by what the check can actually know
tags: [gates, severity, hooks]
counters: [advisory-by-default, binary-pass-fail-band]
verified: 2026-12-21
sources:
  - write-time hook cannot distinguish new debt from pre-existing debt|new-new/policy-check/policy_check.py, new-new/agent-loop/agent_loop.py
---

> Hard-fail only on an active lie; warn on missing-artifact debt; stay advisory where the check cannot see the diff.

## Symptom
Either the gate is ignorable, or it red-screens an entire estate for a convention that predates it —
and in both cases people route around it.

## Cause
One severity is applied regardless of what the check can establish at that point. A write-time hook has
no diff context, so it cannot distinguish debt the current change introduced from debt it inherited;
hard-failing on *missing* therefore punishes everyone for history.

## Counter
Tier by mode and ramp trust. HARD only on an active lie — content that asserts something false. WARN on
missing-artifact debt, surfaced as a coverage metric rather than a block. ADVISORY at write time, where
context is thinnest. Teeth on lies, backlog on absence. Block only what is self-contained and fixable
inside the file being written; raise an advisory for anything needing judgement, because mixing the two
is what makes a gate ignorable.

## Evidence
Adopted after a hard gate on missing artifacts proved unshippable across an existing estate.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/prefilter-is-strict-superset.md -->
---
id: prefilter-is-strict-superset
title: A cheap pre-filter must be a provable strict superset of the authority it fronts
tags: [gates, performance, correctness]
verified: 2026-12-21
sources:
  - pre-filter error must route more work to the real checker, never less|new-new/ci-entrypoint/ci_entrypoint.py
---

> If the fast check can say "no" where the real check would say "yes", the optimisation is a hole.

## Symptom
A fast pre-filter is added to avoid running an expensive authority on every input. Findings quietly
stop appearing for a class of input the pre-filter rejects.

## Cause
The pre-filter is tuned for precision — to avoid wasting the authority's time — when the only safe
direction is recall. Any input it wrongly excludes is never examined by anything.

## Counter
Make the pre-filter a provable strict superset of the authority: its error can only route MORE work to
the real checker, never less. Measure the residual gap, bound it in the direction that cannot lose a
deny, and pin it with tests that feed inputs near the boundary.

## Evidence
Derived from a two-stage gate where a cheap matcher fronted an expensive parser.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/deny-allow-ask.md -->
---
id: deny-allow-ask
title: Map a three-way policy onto deny, allow and ask
tags: [gates, policy, agents]
verified: 2026-12-21
sources:
  - never silently redact, never silently include|new-new/policy-check/policy_check.py, new-new/agent-loop/agent_loop.py
---

> A policy with an genuinely undecidable middle needs a third outcome, or the tool will coin-flip it.

## Symptom
A rule of the form "never silently do X, never silently do the opposite of X" is implemented as a
binary, so the ambiguous case is resolved arbitrarily and invisibly.

## Cause
The decision surface has two values and the policy has three. The third collapses into whichever
neighbour the implementer picked.

## Counter
Deny, allow, or ask. "Never silently redact, never silently include" becomes a prompt rather than a
coin-flip, and headless `ask` fails closed. An ask that cannot be resolved goes to a drafts register
with a **named** resolver, so an unanswered question has an owner rather than a default. A genuine
contradiction the change does not itself settle is never decided: mark both sites contested and name a
resolver — ambiguity is flagged, not coin-flipped.

## Counter notes
Keep the two interception points separate: deterministic policy checks and human approval are distinct
gates, and the policy gate must still run when the human says allow. Collapsing them lets an "allow"
bypass the hard rules. Approval should be able to AMEND, not only allow or deny, since the real answer
is often "yes, but narrower" — and if amendment exists, the audit must hash the EXECUTED arguments
rather than the requested ones.

## Evidence
Adopted where a redaction policy had an irreducibly ambiguous class.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/rules-written-into-the-evidence.md -->
---
id: rules-written-into-the-evidence
title: Write the comparison rules into the result artefact
tags: [evidence, reproducibility, reporting]
counters: [inferred-baseline-as-of]
verified: 2026-12-21
sources:
  - a result that cannot be traced to its rules gets re-argued|new-new/golden-run/golden_run.py
---

> A result that cannot be traced to the rules that produced it will be re-argued from scratch every time it is questioned.

## Symptom
Two runs disagree, or a stakeholder disputes a figure, and nobody can reconstruct what normalisation
was in force when the artefact was written.

## Cause
Rules live in config or in code; results live in the artefact. The join between them is the run, which
is gone.

## Counter
Every normalisation and threshold that produced a result goes **into** the result: trim, case
sensitivity, the null-token list, null-equals-null, absolute and relative numeric tolerances, rounding
for distinct-value sets, midnight-timestamp-equals-date, timezone-suffix handling, and every pass/fail
band. A report never invents a number — every figure carries its source, and a missing one prints an
explicit unavailable-and-why.

## Evidence
General principle extracted from a parity harness; applies to any module that emits a judgement.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/append-only-pins-with-their-incident.md -->
---
id: append-only-pins-with-their-incident
title: Pins are append-only and carry the incident that caused them
tags: [tests, pins, regression]
counters: [silent-gate-decay]
verified: 2026-12-21
sources:
  - six months on, the comment is all that stands between a pin and a simplification|new-new/golden-run/golden_run.py
---

> A pin without its reason gets simplified away by someone who cannot see what it was protecting.

## Symptom
A regression test is deleted or loosened during a cleanup. The original defect returns, and the commit
that removed the guard looks entirely reasonable in review.

## Cause
The pin encodes a conclusion but not its evidence. Read cold, an oddly specific assertion looks like
clutter.

## Counter
Pins are append-only: weakening one to pass is prohibited, and a genuine pin change is an explicit
human decision recorded with its reason in the same change. Comment the incident above every pin with
its id or date. Six months on, that comment is the only thing standing between the pin and a cleanup.

## Evidence
Adopted in a suite where a prior cleanup had removed guards whose purpose was no longer legible.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/refresh-margin-before-expiry.md -->
---
id: refresh-margin-before-expiry
title: Refresh a credential a margin before it expires, behind an injectable clock
tags: [auth, clients, time]
verified: 2026-12-21
sources:
  - 60-second refresh margin against a one-hour token|new-new/llm-client/llm_client.py, new-new/secret-adapter/secret_adapter.py
---

> Refreshing on expiry guarantees a race; refreshing a minute early removes it, and an injectable clock makes it testable.

## Symptom
Intermittent authentication failures under load, concentrated near token boundaries, that never
reproduce locally.

## Cause
The client refreshes when the token is already invalid, so every in-flight request during the
round-trip fails. Real time makes the behaviour untestable, so it is never covered.

## Counter
Refresh a stated margin before expiry — 60 seconds against a one-hour lifetime is the observed figure —
and read the clock through an injectable dependency so a test can sit exactly on the boundary. The
margin is the whole trick.

## Evidence
Observed constants from a working client: token lifetime one hour, refresh margin 60 seconds.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/claim-a-scarce-resource-at-selection.md -->
---
id: claim-a-scarce-resource-at-selection
title: Claim a scarce resource when you pick it, not when you use it
tags: [concurrency, scheduling, locks]
verified: 2026-12-21
sources:
  - a job held a port for minutes before anything listened on it|new-new/workflow-runner/workflow_runner.py
---

> "Is anyone listening?" is not a free-resource test, because a starting job holds its resource long before it uses it.

## Symptom
Two jobs select the same port, path or slot. The first is still pulling an image or warming up, so a
liveness probe reports the resource free, and the second takes it.

## Cause
The claim is implicit in use rather than explicit at selection, leaving a window — often minutes long —
in which the resource is spoken for but not yet observable.

## Counter
Write the claim into shared metadata the instant you select the resource, and require the next selector
to read the claims rather than probe for liveness. The claim carries an owner and a timestamp so a
crashed holder's claim can expire.

## Evidence
Observed where job startup took minutes before a port was bound.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/branch-sets-the-ceiling.md -->
---
id: branch-sets-the-ceiling
title: The branch sets the environment ceiling; the input may only lower it
tags: [ci, deploy, oidc, least-privilege]
verified: 2026-12-21
sources:
  - identity claim carries the environment so an unprivileged branch cannot present a production subject|new-new/ci-oidc-federation/ci_oidc_federation.py, new-new/deploy-promote/deploy_promote.py
---

> Let the branch decide the maximum environment and the form only lower it, and put the environment in the identity claim rather than the input.

## Symptom
A deploy form accepts an environment, and the only thing preventing a production deploy from an
arbitrary branch is a pre-flight check somewhere inside the job.

## Cause
The environment is an input, so authorisation depends on validating an input correctly every time, on
every path, forever.

## Counter
The default branch may deploy up to production and may be lowered; anything else is development,
always. Carry the environment in the **identity claim**, so an unprivileged branch cannot present a
production subject whatever the form says. A pre-flight check is the second line, not the first. Scope
the claim to the environment rather than the branch, so one trust policy per environment covers every
branch including feature branches. And a merge never deploys: promotion moves code between branches,
deploying is always a separate attributed dispatch with inputs chosen at run time.

## Evidence
Observed in a dispatch-only deployment workflow.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/tag-an-image-by-its-inputs.md -->
---
id: tag-an-image-by-its-inputs
title: Tag an image with a hash of its build inputs, not the commit
tags: [ci, containers, caching]
verified: 2026-12-21
sources:
  - skip the build when the registry already has that tag|new-new/container-kit/container_kit.py, new-new/deploy-promote/deploy_promote.py
---

> Tagging by commit rebuilds an identical image for every commit; tagging by input hash makes the rebuild decision a registry lookup.

## Symptom
Every commit triggers a full image build, including commits that touch only documentation or tests.

## Cause
The tag is derived from the commit, so each commit is a new identity even when the build inputs are
byte-identical.

## Counter
Hash the files the image is actually built from and use that as the tag. Before building, ask the
registry whether that tag exists; if it does, skip the build and reuse the image. A commit that does
not touch the build inputs costs nothing.

## Evidence
Observed in a workflow that resolved the tag from input content before deciding to build.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/role-not-person.md -->
---
id: role-not-person
title: Record the accountable role, never the current holder
tags: [ownership, provenance, governance]
verified: 2026-12-21
sources:
  - ownership facts must outlive the person|new-new/access-review/access_review.py, new-new/redact/redact.py
---

> Ownership facts outlive people, so record the role or functional mailbox; a named person as a cause is itself a finding.

## Symptom
Documentation, runbooks and escalation paths point at people who have changed team or left. The
information decays invisibly, because a name never looks stale.

## Cause
Whoever held the rota when the document was written got written down, and there is no signal that the
fact has an expiry.

## Counter
Record the accountable role or functional-group mailbox, never the individual. Treat a named person
given as a *cause* as a finding in its own right. Where an upstream record must be referenced, keep the
record identifier and drop the person: the id is safe because the detail stays behind the source
system's own access control.

## Evidence
Applied as a content rule across a knowledge estate.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/capture-then-promote.md -->
---
id: capture-then-promote
title: Split cheap capture from rigorous promotion
tags: [knowledge, governance, workflow]
verified: 2026-12-21
sources:
  - capture is schema-exempt, promotion is where the rigor lives|new-new/adr-log/adr_log.py, new-new/handover-pack/handover_pack.py
---

> Make capture cheap, safe and schema-exempt, and put all the rigor — and all the ripple risk — in a central, human-gated promotion step.

## Symptom
Either knowledge is never written down because the format is too demanding, or it is written freely and
the corpus becomes contradictory.

## Cause
One bar is set for both acts. A bar high enough to keep the corpus coherent is too high for someone
capturing a finding mid-incident.

## Counter
Two steps with two standards. Capture: cheap, safe, schema-exempt, recording who captured it so
provenance survives the export-then-someone-else-submits path and distinct-person counting is possible.
Promotion: central, human-gated, where schema, dedup and blast-radius checks live. Impact and blast
radius are promotion-time, never capture-time — resolve links both directions, reconcile or supersede
contradictions rather than silently double-stating, re-validate every file in the blast radius rather
than only the edited one, and put a ripple summary on the change so reviewers review consequences
rather than the diff. Dedup on two axes in order: against the existing corpus is the GATE, across
distinct authors is the RANK.

## Counter notes
The known cost is that a capture sits unpromoted while the gap it answers still reads as open, which is
why promotion must be a scheduled sweep rather than something someone notices.

## Evidence
Adopted in a knowledge estate after a single-bar model produced both under-capture and contradiction.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/record-the-rejected-option.md -->
---
id: record-the-rejected-option
title: Record the rejected option and the coupling it would have created
tags: [decisions, adr, design]
verified: 2026-12-21
sources:
  - named rejected options are the most reusable content in a design document|new-new/adr-log/adr_log.py
---

> The rejected options are the most reusable part of a decision record, because they encode the couplings you chose not to take on.

## Symptom
A decision is revisited annually. Each time, the same alternatives are re-proposed and re-investigated,
because the record says what was chosen but not what was refused or why.

## Cause
Decision records optimise for stating the outcome. The analysis that produced it — and especially the
discarded branches — is treated as working material and discarded.

## Counter
Record each rejected option together with the coupling it would have created. Two worked examples:
reusing another team's build project was rejected because it couples your gate to their pipeline's
timeout, image and change cadence; a hosted third-party review product was rejected because it cannot
run your own repo-specific gates and moves review off controlled compute. An options table carries
evidence FOR and AGAINST every option — an option with nothing against it was not examined — plus
reversibility typed as a two-way or one-way door, a revisit-when condition, and recommended-versus-decided
recorded separately when a human overrode the analysis. Correct in place; never append a dated update
block.

## Evidence
Both rejection rationales above are verbatim-in-substance from real design records.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/symptom-cause-fix.md -->
---
id: symptom-cause-fix
title: A knowledge entry is symptom, cause and fix, with the cause non-optional
tags: [knowledge, runbooks, documentation]
verified: 2026-12-21
sources:
  - without the cause people re-hit the same class in a new disguise|new-new/adr-log/adr_log.py
---

> Without the cause, a reader can only match the symptom, so the same class of defect is re-hit in every new disguise.

## Symptom
A knowledge base full of specific fixes that nobody can generalise from. A recurring problem is
rediscovered under a different surface each time and gets a new entry rather than matching the old one.

## Cause
Symptom-and-fix is what an incident produces naturally. The cause requires a second pass that nobody
schedules, so it is omitted — and the entry becomes a lookup table rather than an explanation.

## Counter
Shape every entry as symptom, cause, fix, with the **cause non-optional**, plus a per-entry verified
date so staleness can be recognised rather than merely suspected. When a layout or value is superseded,
record the dead value and the migration date alongside the new one, so an older note can be identified
as stale rather than simply contradictory.

## Evidence
This library's own entries follow the shape; the verified date is the field that makes decay visible.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/per-stage-manifest-issues-summary.md -->
---
id: per-stage-manifest-issues-summary
title: Every stage emits a manifest, an issues list and a summary
tags: [pipelines, debuggability, reproducibility]
verified: 2026-12-21
sources:
  - a later stage reads the earlier stage's manifest rather than re-deriving it|new-new/workflow-runner/workflow_runner.py
---

> Three small artefacts per stage are what make a multi-stage generator debuggable and a run reproducible.

## Symptom
A multi-stage build fails somewhere in the middle. Reproducing the failure means re-running everything,
and determining what stage three actually received means re-deriving it from stage two's inputs.

## Cause
Stages pass data in memory or by convention. Nothing records what a stage produced, what it could not
do, or what parameters it ran under.

## Counter
Per stage: a manifest of what it produced, an issues list of what it could not do, and a summary of
counts — plus one run summary recording every parameter the run used. A later stage reads the earlier
stage's manifest rather than re-deriving it. Keep the three separate: the issues list is the one people
actually read, and folding it into the manifest hides it.

## Evidence
Observed in a seven-stage generator where this structure was what made failures tractable.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/generate-hash-order-attribute.md -->
---
id: generate-hash-order-attribute
title: Generate, hash, order and attribute the change — and do not execute it
tags: [sql, deploy, evidence, separation-of-duties]
counters: [one-shot-statement-in-redeployed-file]
verified: 2026-12-21
sources:
  - the run-by column is what makes a plan handable to an administrator|new-new/sql-migrate/sql_migrate.py
---

> A deploy artefact that names who runs each step, and does not run anything itself, is the thing you can hand to an administrator.

## Symptom
A change needs privileges the tooling does not have, so it becomes a document that is manually
transcribed — losing the ordering, the hashes and any record of what was actually applied.

## Cause
The tool is built to execute. When execution is not permitted there is no artefact in between, so the
plan degrades into prose.

## Counter
Emit a manifest: execution order, step name, target object, the generated file, its sha256, its
dependency, **who runs it**, and whether it has been executed. The tool writes the statements and never
runs them. One numbered step is a read-only pre-deploy check whose contract is that any row it returns
stops the deploy. The run-by column is the part that makes the plan handable.

## Evidence
Observed in a working DDL deploy artefact.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/fenced-machine-managed-region.md -->
---
id: fenced-machine-managed-region
title: Fence a machine-managed region inside a user-owned file
tags: [config, generation, safety]
verified: 2026-12-21
sources:
  - regenerate only the fenced region and never touch hand-written entries|new-new/env-doctor/env_doctor.py, new-new/repo-bootstrap/repo_bootstrap.py
---

> A generator writing into a file a human also edits must own a fenced region and nothing outside it.

## Symptom
A regeneration wipes hand-written entries, or a human edit is silently reverted on the next run. People
stop running the generator.

## Cause
The generator owns the whole file, or owns it by position. Either way there is no durable boundary
between generated and authored content.

## Counter
Fence the managed entries between begin and end markers. Back up before every write, regenerate only
the fenced region, and never touch hand-written entries. Related output rules: a read-only command
writes only to a temp directory, and a build command that rewrites committed artefacts needs a stated
discard rule or an ignore entry, or every user generates phantom diffs.

## Evidence
Observed where a tool managed entries inside a user-owned configuration file.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/liveness-by-movement.md -->
---
id: liveness-by-movement
title: Measure liveness by movement, never by elapsed time
tags: [observability, agents, timeouts]
verified: 2026-12-21
sources:
  - waiting on a prompt is indistinguishable from wedged once the prompt scrolls away|new-new/log-kit/log_kit.py, new-new/agent-loop/agent_loop.py
---

> Elapsed time cannot distinguish slow from stuck; advancing counters can, and a pending-input state must be said out loud.

## Symptom
A long run is killed because it looked hung, or a genuinely wedged run is left for hours. A process
waiting on an input prompt is reported as hung once the prompt has scrolled out of view.

## Cause
Liveness is inferred from a timeout. A timeout measures patience, not progress, and says nothing about
whether the work is advancing.

## Counter
Measure movement: advancing step counts, new tool calls, bytes written. Emit a progress counter so an
operator can tell wedged from working, and surface a pending-input state **explicitly** rather than
leaving it to look identical to a hang. The reportable signal is a repeat wedge on the SAME command,
not a one-off.

## Evidence
Observed where operators could not distinguish a prompt-blocked run from a hung one.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/declared-partial-coverage.md -->
---
id: declared-partial-coverage
title: Report what did not come back
tags: [fan-out, coverage, honesty]
verified: 2026-12-21
sources:
  - declared partial coverage is manageable, implied-complete coverage is false assurance|new-new/change-detect/change_detect.py
---

> A parent that fans out must name which children returned and how deeply each area was actually examined.

## Symptom
A survey reads as complete. Some workers failed, were cancelled, or skimmed an area at a fraction of
the depth of the others, and the summary presents all of it uniformly.

## Cause
Aggregation concatenates what came back. Absence contributes nothing to the output, so it is invisible
by construction.

## Counter
Name which children returned, which did not, and the depth each uncovered area actually got. Declared
partial coverage is manageable; implied-complete coverage is false assurance. The same discipline
applies to a human handoff: state what was checked, what was not, and what remains unknown.

## Evidence
Learned directly from a fan-out where several workers were stopped mid-flight and their areas were
indistinguishable from covered ones in the summary.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/evidence-by-reference.md -->
---
id: evidence-by-reference
title: Reference data evidence; never embed it
tags: [evidence, secrets, data-handling]
verified: 2026-12-21
sources:
  - every artefact touching real data stores a path and never the file|new-new/redact/redact.py
---

> The secrets-by-reference rule generalises: data evidence is referenced, and the committed record carries only counts and labels.

## Symptom
A repository accumulates exports, extracts and "just this once" samples of real data, which then
require the repository itself to be access-controlled as if it were a data store.

## Cause
The evidence and the record of the evidence are conflated. Attaching the file is the path of least
resistance and nothing distinguishes a count from a payload.

## Counter
Store a path, never the file. State where the real export may live, and that it must never be in
version control or on a shared data volume. The committed record carries counts, labels and hashes
only. This is the same rule as secrets-by-reference, applied to data.

## Evidence
Observed as a consistent convention across an estate's data-touching artefacts.
<!-- END ENTRY -->

---

# From parked security and release findings

These came out of weaknesses found during the survey. The findings themselves are held separately and
are not published; what is kept here is the transferable lesson, fully abstracted. No path content,
name or secret value appears.

<!-- ENTRY path=anti-patterns/token-written-to-a-credential-file.md -->
---
id: token-written-to-a-credential-file
title: A write-scoped token written to a credential file and left behind
tags: [ci, secrets, tokens, least-privilege]
verified: 2026-12-21
sources:
  - composite action embedded a write token in a clone URL and a credential helper file|new-new/pipeline-lint/pipeline_lint.py, new-new/secret-adapter/secret_adapter.py
---

> A token passed into a composite action, embedded in a URL, written cleartext to a credential helper and exported to the job environment is readable by every later step and outlives the step that needed it.

## Symptom
A build step needs to push. The token reaches it as an input, gets embedded in a clone URL, is written
in cleartext to a credential-helper file under the runner's home directory, and is exported into the
job environment. Nothing deletes it; cleanup relies on the runner being torn down.

## Cause
Each move is individually reasonable — an input to pass it, a URL to use it, a helper file to persist
it, an environment variable for convenience — and no single step looks wrong. The scope creep is in the
composition, which no reviewer sees end to end.

## Counter
Scope the token to the narrowest operation and the shortest life. Prefer a short-lived federated
credential over a long-lived token. Never embed a credential in a URL, because URLs reach logs, remote
configuration and error messages. If a credential-helper file is unavoidable, write it to a path you
created, and delete it in a trap that runs on every exit path rather than trusting teardown. Never
export a credential into the job environment when only one step needs it. Mask the derived value at the
point it is created, not at the point it is printed.

## Evidence
Found as a live weakness: a write-scoped token traversed all four of those hops in one composite
action, with no deletion step anywhere.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/credentials-in-the-instruction-file.md -->
---
id: credentials-in-the-instruction-file
title: Connection parameters in the file that tells the agent what to do
tags: [secrets, agents, configuration]
verified: 2026-12-21
sources:
  - repo-root instruction file carried plaintext connection parameters and a password pointer|new-new/secret-adapter/secret_adapter.py, new-new/redact/redact.py
---

> An agent instruction file is documentation, is committed, is read aloud into context, and is the last place a connection parameter should live.

## Symptom
The repository-root instruction file carries infrastructure connection parameters in plaintext along
with a pointer to where a database password is kept. It is committed, is loaded into every session's
context, and is quoted in logs and transcripts.

## Cause
The file is genuinely the right place for operational guidance, so operational *detail* follows it
there. Nothing distinguishes "how to connect" from "what to connect to", and the second drags the first
along.

## Counter
An instruction file names the mechanism, never the parameters: it may say which secret reference to
resolve and which tool resolves it, and nothing more. Connection parameters belong in configuration
that is resolved at run time and ignored by version control. Apply the kit's rule without exception —
a config holds the NAME of an env var or a `secret://` reference, never a value — and remember that an
instruction file is read into a model's context, so anything in it should be safe to see in a
transcript.

## Evidence
Observed in a repository-root agent instruction file.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/operator-identity-in-generated-output.md -->
---
id: operator-identity-in-generated-output
title: An operator's home path baked into generated output
tags: [privacy, generated-output, provenance]
verified: 2026-12-21
sources:
  - home path and account name embedded in generated metadata and tracebacks|new-new/redact/redact.py, new-new/sanitize/sanitize.py
---

> An absolute path in generated output discloses whoever ran the generator, and a traceback does the same thing without anyone choosing to publish it.

## Symptom
Generated metadata and committed tracebacks carry absolute paths from the machine that produced them.
The path contains the operator's account name, so the artefact silently identifies a person, and every
regeneration re-commits it.

## Cause
Generators record the paths they actually used, which are absolute. Tracebacks do the same by design.
Neither is thought of as published content, so neither is normalised before being committed.

## Counter
Normalise every path in generated output to be relative to a declared root before writing it, and strip
or rewrite absolute paths in any traceback that gets committed. Treat generated artefacts as published
content subject to the same content rules as prose. A cheap gate catches this: scan generated output for
a user-home path prefix and fail on a hit. Note the related build hazard — compiled bytecode embeds the
absolute path it was built from, which is one of the reasons it is never committed.

## Evidence
Found in generated metadata and in committed tracebacks in one repository, alongside named individuals
in per-unit documentation.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/self-grantable-carve-out.md -->
---
id: self-grantable-carve-out
title: An exemption whose own source is unprotected
tags: [gates, policy, privilege-escalation]
verified: 2026-12-21
sources:
  - identity carve-out could be self-granted because nothing protected the settings file supplying it|new-new/policy-check/policy_check.py, new-new/access-policy-test/access_policy_test.py
---

> A carve-out is only as strong as the file that supplies it; if the subject can edit that file, the exemption is self-service.

## Symptom
A gate has a legitimate exemption for a particular identity or role. The value establishing that
identity is read from a settings file, and no rule protects the settings file — so anything subject to
the gate can grant itself the exemption and then proceed.

## Cause
The exemption and the data backing it are designed separately. The gate is reviewed for whether the
carve-out is justified, never for whether its input is tamper-resistant, and the file looks like
configuration rather than like policy.

## Counter
Every exemption names the file or source that supplies its condition, and that source is itself
protected by a rule — ideally the same gate. Ask of any carve-out: who can write the thing this trusts?
If the answer includes the subject, it is not a carve-out. Standing rule, worth stating out loud:
never add yourself to a gate's allowlist, and never work around a gate.

## Evidence
Found as a live weakness in a gate battery where the settings file supplying the identity was
unguarded.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/empty-authority-set-noops-silently.md -->
---
id: empty-authority-set-noops-silently
title: An opt-in feature whose authority set is empty
tags: [config, fail-closed, gates]
verified: 2026-12-21
countered_by: [assert-the-population]
sources:
  - a manifest registered zero governed sources for weeks while every path no-op'd and reported success|new-new/config-contract/config_contract.py
---

> A feature that governs only what its manifest lists does nothing at all when the manifest is empty, and reports success while doing it.

## Symptom
A capability is enabled, configured and green. It is governing nothing, because the manifest naming
what it governs resolved to zero entries. Every code path that consults it short-circuits, returns
success, and leaves no trace.

## Cause
An empty set is a legal configuration and the natural identity for "nothing to do". The difference
between "nothing matched" and "nothing was registered" is never represented, so the second
masquerades as the first.

## Counter
An opt-in feature with an empty authority set fails loudly rather than passing quietly: exit 2 on a
manifest that resolves to zero entries, unless emptiness is explicitly declared as intended. Report the
count of governed items on every run so zero is visible rather than inferred. This is the same shape as
a selector that matches nothing — a filter returning no rows may be fine, but a selector selecting
nothing should fail.

## Evidence
One manifest registered zero governed sources for roughly three weeks. Every reuse path no-op'd and
reported success for the entire period.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/green-stage-beside-zero-output.md -->
---
id: green-stage-beside-zero-output
title: A green stage printed beside zero produced units
tags: [pipelines, contracts, reporting]
verified: 2026-12-21
countered_by: [assert-the-population]
sources:
  - per-stage greens printed next to zero produced units, exit 0|new-new/dq-assert/dq_assert.py, new-new/workflow-runner/workflow_runner.py
---

> A batch's contract is a count, not an absence of exceptions; "no errors" and "did the work" are different claims.

## Symptom
A multi-stage run reports every stage green and exits 0. The produced-unit count beside those greens is
zero. Nothing threw, so nothing failed, and the run is indistinguishable from a successful one.

## Cause
Stage success is defined as "completed without raising". A stage that correctly processes an empty
input set satisfies that definition perfectly, so the pipeline's success criterion never mentions
output at all.

## Counter
Assert the count, not the absence of exceptions. Declare an expected minimum per stage — even if it is
only "greater than zero" — and fail when output falls below it. Print the count next to the status so
the two are read together, and treat a zero-output stage as exit 1 unless an empty run is explicitly
expected and declared.

## Evidence
Observed directly: per-stage greens printed beside zero produced units, with exit 0 for the whole run.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/report-predates-the-artifact.md -->
---
id: report-predates-the-artifact
title: A gating report computed before the last thing that changed the artifact
tags: [gates, evidence, promotion]
verified: 2026-12-21
sources:
  - report computed before a later repair pass, so nothing was ever promoted|new-new/deploy-evidence/deploy_evidence.py, new-new/deploy-promote/deploy_promote.py
---

> A report that describes an earlier state of the artifact gates nothing, and if it is the promotion criterion, nothing is ever promoted correctly.

## Symptom
A quality or parity report is generated, then a repair or normalisation pass runs and changes the
artifact. The report still carries the pre-repair verdict. Promotion decisions are made against it, so
either good units are held back or repaired ones are promoted on stale evidence — across dozens of
units, for as long as the ordering stands.

## Cause
The report is placed where it is cheapest to produce rather than last. Any later mutation invalidates
it, and nothing ties the report to the bytes it described.

## Counter
Compute the gating report **after** the final mutation, and bind it to the artifact it describes with a
hash. A report whose recorded artifact hash does not match the artifact being promoted is a hard
failure, not a warning — that one check makes the ordering error impossible to repeat regardless of
pipeline shape.

## Evidence
Observed where a repair pass ran after the report that gated promotion, affecting dozens of units.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/test-asserts-on-source-text.md -->
---
id: test-asserts-on-source-text
title: A wiring test that greps the source, and passes on the comment that removed the wiring
tags: [tests, gates, false-green, evidence]
verified: 2026-12-22
countered_by: [assert-the-behaviour-not-the-source]
sources:
  - substring assertions over inspect.getsource standing in for a call-graph check|devtools/run_tests.py, new-new/golden-run/golden_run.py
---

> The assertion `"gate_name" in source` is satisfied by the eight-line comment explaining why the gate was removed.

## Symptom
A gate is implemented, documented as mandatory, covered by several passing tests, and called from
nothing but those tests. The test that was supposed to prove it was wired in asserts that the gate's
*name appears in the source text* of the calling function — so when someone replaces the call with a
comment that names the gate and explains its removal, every test still passes. The same shape appears
wherever a config path, flag or job name is checked with "is this string present in this file": a path
sitting in a comment satisfies a drift guard, and a flag named in prose satisfies "the flag is set".

## Cause
Asserting on behaviour requires constructing the state that makes the gate fire. Asserting on text
requires one line. Under deadline the text assertion looks like the same guarantee and costs nothing,
and it never fails afterwards — which reads as stability rather than as a test that cannot fail. The
failure is self-concealing: the more carefully someone documents why they removed the call, the more
certainly the test keeps passing.

## Counter
See `assert-the-behaviour-not-the-source`.

## Evidence
Reported from one repository in three independent forms: a freshness gate unit-tested six ways and
called only from tests, whose wiring check was a substring assertion satisfied by the comment that
replaced the call; a release gate guarded by four such assertions, one asserting that `strict=True`
appears in the source while the surrounding code prints advisory lines and falls through; and a
CI-coverage drift guard of the form "this path appears in the workflow file", satisfied by a path in a
comment, covering 3 of 224 test files. The three instances are as reported by a reading pass and not
independently confirmed; the mechanism needs no confirmation, since a substring test is satisfied by
any occurrence of the substring, comments included.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/assert-the-behaviour-not-the-source.md -->
---
id: assert-the-behaviour-not-the-source
title: Prove the gate fires by making it fire
tags: [tests, gates, fail-closed, evidence]
verified: 2026-12-22
counters: [test-asserts-on-source-text]
sources:
  - a test that constructs the failing state and asserts the run stops|new-new/golden-run/golden_run.py, new-new/policy-check/policy_check.py
---

> A gate is wired in if and only if removing the call turns a test red.

## Symptom this prevents
A mandatory gate quietly becoming dead code while its test suite stays green and its documentation
stays confident.

## Cause it addresses
Text-level assertions are cheap and never fail, so they accumulate wherever constructing real state is
expensive — and they certify nothing about the call graph.

## Counter
1. **Make the gate fire.** Build the input that should be rejected and assert the run stops: a non-zero
   exit, a raised error, an absent artifact. The assertion is on the *outcome*, so it cannot be
   satisfied by prose.
2. **Mutate to validate the test.** Delete or comment out the call and confirm the test goes red. If it
   stays green the test was measuring text, not wiring. This is the whole check, and it takes a minute.
3. **If you must assert statically, assert on structure, not substring.** Parse to an AST and look for
   a call node, not a name occurrence — comments and strings are not call nodes. Treat this as the
   fallback, because it proves the call exists and still not that it runs.
4. **Count the population the guard covers.** A drift guard over 3 of 224 files is not a drift guard; see
   `assert-the-population`. State the denominator in the test name or its output.

## Evidence
Derived from three instances of its anti-pattern in one repository. Rule 2 is the load-bearing one: every
instance would have been caught by deleting the call once and watching the suite.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/signal-discarded-at-the-call-site.md -->
---
id: signal-discarded-at-the-call-site
title: The one signal that would reveal a degradation, computed and then discarded
tags: [observability, fail-open, degradation, api]
verified: 2026-12-21
countered_by: [name-the-mode-you-ran-in]
sources:
  - a scanner label computed for the operator and unpacked into an underscore at its only call site|new-new/git-hooks/hook_runner.py, new-new/agent-loop/openai-compatible/translate.py
---

> The code took the trouble to compute exactly the fact that would have exposed the problem, and then threw it away one line later.

## Symptom
A component degrades to a weaker mode and the system keeps working, so nobody notices. Reading the
source shows the degradation *was* detected — a label, a status, a reason code was computed precisely
so a caller could act on it — and the single call site unpacks it into `_`, or maps it into a field no
branch ever reads.

## Cause
The producer did its job and the consumer was written later, by someone who needed only the other half
of the tuple. Nothing fails: the signal's absence has no test, because a test would have to assert on a
value the caller never binds. This is worse than never computing the signal, because the computation
reassures every subsequent reader that the case is handled.

## Counter
See `name-the-mode-you-ran-in`. In short: make the degraded mode part of the result the caller must
report, not a sibling value it may drop.

## Evidence
Two independent sightings in one kit, both confirmed by reading source. In a git-hook runner, the
secrets scanner falls back from a richer sibling scanner to built-in patterns, computes
`label = "built-in patterns"` so the operator can tell which ran, and the only call site is
`_, scan = secrets_scanner(cfg)`. In an API translation layer, an upstream truncation reason is
faithfully mapped to the local `max_tokens` name and no branch anywhere compares against it. Note the
shape: in both cases the gate still runs and still returns a verdict, so this reads as healthy from the
outside. It is the sibling of `empty-output-read-as-negative`, where the missing fact is an exit
status rather than a mode.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/name-the-mode-you-ran-in.md -->
---
id: name-the-mode-you-ran-in
title: Every result names the mode that produced it
tags: [observability, fail-open, degradation, evidence]
verified: 2026-12-21
counters: [signal-discarded-at-the-call-site]
sources:
  - return the mode alongside the verdict and require the reporter to print it|new-new/git-hooks/hook_runner.py, new-v3/capabilities/artifact_evidence.py
---

> A verdict that cannot say which implementation produced it is not evidence, because degraded and full strength look identical in the output.

## Symptom this prevents
A tool quietly running at reduced capability for months, passing the whole time, with no artifact that
would let anyone notice.

## Cause it addresses
Degradation is detected at the point it happens and discarded at the point it matters, because the
caller only wanted the verdict.

## Counter
Three moves, cheapest first:

1. **Put the mode in the result, not beside it.** Return one object carrying both verdict and mode
   rather than a tuple whose second element can be dropped with `_`. A caller cannot discard a field it
   has to name to reach the verdict.
2. **Print the mode in the report.** Whatever artifact the run produces — hook output, CI summary,
   evidence record — states which implementation answered. This is the line that makes a silent
   fallback visible on day one instead of at the next audit.
3. **Warn on fallback unconditionally, not only when configured.** A missing *default* dependency is
   more surprising than a missing configured one, so if only one case gets a warning it should be the
   default. Gating the warning on "the operator set this explicitly" silences the exact case nobody
   chose.

Then assert it: a test that forces the fallback and asserts the mode appears in the output. That test
is what makes the signal load-bearing, and without it rule 1 regresses the next time someone
destructures the return.

## Evidence
Derived from two confirmed sightings of its anti-pattern in one kit. Generalises to any component with
a fast path and a compatibility path: cache hit versus miss, native versus shim, full scanner versus
built-in patterns.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/empty-output-read-as-negative.md -->
---
id: empty-output-read-as-negative
title: Empty output from a crashed command read as a negative finding
tags: [tooling, fail-closed, evidence, shell]
verified: 2026-12-21
countered_by: [exit-status-before-output]
sources:
  - a history search aborted with fatal and its empty output was reported as "never happened"|new-new/ci-entrypoint/ci_entrypoint.py, devtools/run_tests.py
---

> A command that died produces the same empty output as a command that searched everything and found nothing, and the stronger claim is the one people write down.

## Symptom
A search reports that something never occurred. The command actually aborted partway — `fatal:`,
a parse error, a permission denial, an unsupported file type — and printed nothing to stdout. Empty
stdout was read as "no matches", and a negative finding was published from a crash.

## Cause
Errors go to stderr while the consumer reads stdout, so the failure is invisible at the point of
interpretation. Nothing distinguishes "searched and found nothing" from "could not search", and the
absence of results looks like the cleanest possible result. The asymmetry does the damage: a crash that
produces output gets noticed, a crash that produces none gets believed.

## Counter
See `exit-status-before-output`. In short: read the exit status before the output, and treat empty
output from a non-zero exit as UNKNOWN, never as a negative.

## Evidence
Failure class 1, found twice inside this survey's own methodology rather than in any target — once in a
scan that silently skipped unparseable paths (`silently-skipped-input`, the sibling of this entry), and
once here, where a repo-wide history search aborted on an editor lock file committed to history (see
`editor-lock-file-in-history`) and its silence became a "the gate held" claim. The re-run found the
opposite. Both times the author had the correct discipline written into the code they were proposing
and did not apply it to the shell command in their own hand.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/exit-status-before-output.md -->
---
id: exit-status-before-output
title: Read the exit status before the output, and treat silence as unknown
tags: [tooling, fail-closed, evidence, shell]
verified: 2026-12-21
counters: [empty-output-read-as-negative]
sources:
  - check=True on the subprocess, and the same discipline applied to interactive shell commands|new-new/ci-entrypoint/ci_entrypoint.py
---

> Absence of output is only evidence when the exit status says the command ran.

## Symptom this prevents
Publishing "this never happens" on the strength of a command that crashed before it finished looking.

## Cause it addresses
Empty stdout is ambiguous between two opposite meanings and the ambiguity is invisible, because the
error went to a stream nobody read.

## Counter
Three rules, in order of how often they are skipped:

1. **Status first.** Inspect the return code before interpreting output. In Python that is
   `check=True` or an explicit `returncode` test; in shell it is reading `$?`, or `set -o pipefail`
   when the real command sits upstream of a pipe — subject to rule 4, which is not optional.
2. **Empty plus non-zero is UNKNOWN.** Never collapse it to a negative. A finding derived from it is
   reported as "could not determine", which is a third state — the same one
   `assert-the-population` and `verdict-defaults-to-pass` arrive at from other directions.
3. **Scope a scan so it cannot abort on one bad input.** Restrict by path or filetype rather than
   sweeping everything, so one unparseable artifact cannot take down the whole pass — and have the scan
   report what it narrowed to, so the scope is visible in the result.
4. **`pipefail` inverts this rule under a short-circuiting consumer.** With `pipefail` set, a pipeline
   ending in `head`, `grep -q`, `grep -m1`, `sed q` or any reader that exits early returns **141**
   (SIGPIPE) whenever the producer is still writing when the consumer closes the pipe. The search
   *succeeded*; the status says it failed. Confirmed: `seq 1 500000 | grep -n 9 | head -1` prints the
   correct match and exits 141 under `pipefail`, and 0 without it. So **non-empty output with a
   non-zero status is ambiguous too**, and a reader applying rule 1 alone will throw away a correct
   result — the mirror image of the anti-pattern this pattern exists to prevent.

   The remedy is not to drop `pipefail`. It is to stop pairing it with an early-exiting consumer:
   capture the producer's output to a variable or file, check that status, then slice the result
   separately. Where the pipeline must stay, treat 141 as its own case and say which stage took the
   signal (`PIPESTATUS` in bash) rather than folding it into failure.

Apply this to one-off commands in your own hand, not only to the tool being shipped. Both recorded
instances of this failure were committed by authors whose *proposed code* had the discipline and whose
*own shell command* did not.

## Evidence
The counter generalises to any history-scanning or inventory capability: assert the return code and
fail loudly rather than yielding nothing.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/editor-lock-file-in-history.md -->
---
id: editor-lock-file-in-history
title: An editor lock file committed to history, which then breaks the audit tooling
tags: [git, hygiene, tooling, bootstrap]
verified: 2026-12-21
sources:
  - a word-processor lock file in history aborted a repo-wide history search|new-new/git-hooks/git_hooks.py, new-new/repo-bootstrap/repo_bootstrap.py
---

> A transient editor lock file in history is not merely clutter: it is an artifact that git tooling cannot diff, so it silently disables the audits that would have found everything else.

## Symptom
A repo-wide history search dies with `fatal: unable to read files to diff`. The cause is a
word-processor lock file (`~$<name>.docx`) committed alongside genuine documents, staged years ago by a
blanket `git add`. Nobody ever intended to commit it, and its cost is not its size — it is that every
history-wide audit now aborts on it, and (see `empty-output-read-as-negative`) the abort reads as a
clean result.

## Cause
A blanket `git add .` run while a document was open. Lock files are created and deleted by the editor
within seconds, so they are present only by accident — which is exactly why no one thinks to exclude
them, and why they survive in history long after the document is closed.

## Counter
Two cheap layers, both at bootstrap:

- **Ignore them by pattern from day one:** `~$*`, `.DS_Store`, `Thumbs.db`, and the lock conventions of
  whatever editors the team uses. This is a bootstrap concern because the cost is only paid later.
- **Reject them by name in the pre-commit hook.** A one-line addition to an existing large-or-binary
  file hook: match the lock-file patterns and refuse the commit with the reason. The hook already walks
  staged paths, so the marginal cost is nil.

State the real justification in the hook's message — that it protects history-wide tooling, not just
repository size — because "keeps the repo small" is a weak argument that gets waived under pressure,
while "this breaks every future audit" does not.

## Evidence
Found as the direct cause of an aborted history scan whose silence produced a false negative finding.
Failure class 1 by consequence, hygiene by origin.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/serial-fix-ladder.md -->
---
id: serial-fix-ladder
title: Fifteen sequential fixes against one element
tags: [debugging, process, ui, tests]
verified: 2026-12-21
sources:
  - numbered fix commits running fix2 through fix16 against a single control|new-new/golden-run/golden_run.py
---

> When the commit messages are numbered fixes against the same element, the diagnosis is wrong and no further attempt will land.

## Symptom
A repository's history contains a numbered ladder — `fix2`, `fix3`, … `fix16` — fifteen sequential
commits against one modal checkbox. Each attempt is plausible in isolation. None is informed by why the
previous one failed, because no attempt recorded a diagnosis, only a change.

## Cause
Guessing substituted for observation, and the cost of one more guess stayed lower than the cost of
stepping back. Numbered commit messages are the tell: a fix with a number rather than a cause is an
attempt, not a repair. Once the ladder starts, each rung also inherits the uncertainty of every rung
below, so the search space grows rather than narrows.

## Counter
Stop after the third fix against one element and change the activity: reproduce it in isolation,
instrument it, or read the implementation of whatever is being driven. State the hypothesis before
attempt four and record what would falsify it, so the next attempt produces knowledge whether or not it
works.

Make it detectable rather than relying on discipline, since this is a habit failure and habits do not
self-police: a cheap history check flags three or more commits whose messages differ only by a number
and whose diffs touch the same file or selector, and reports the ladder as a finding against the
process rather than the code.

## Evidence
Observed as a fifteen-rung ladder against a single control. The original report undercounted it as
eleven; the corrected figure makes the counter stronger rather than weaker.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/silently-skipped-input.md -->
---
id: silently-skipped-input
title: A discovery script that skips what it cannot parse and still exits 0
tags: [discovery, inventory, fail-closed, tooling]
verified: 2026-12-21
countered_by: [assert-the-population]
sources:
  - a scan silently skipped every path containing a space and reported a count as if total|new-new/change-detect/change_detect.py, devtools/run_tests.py
---

> A scan that quietly drops the inputs it cannot handle still prints a number, and that number reads as a total rather than a lower bound.

## Symptom
An inventory, scan or discovery pass reports "3 found" and exits 0. It never examined an unknown
fraction of its input — paths containing spaces, files in an unexpected encoding, directories it lacked
permission to enter, records that failed to parse. The 3 is a lower bound presented as a total, and
nothing in the output says so. Decisions get made against it as if the search were exhaustive.

## Cause
Shell globbing and naive field splitting drop awkward input without erroring; so do `try/except:
continue` loops written to keep a long scan alive. The skip is the normal, non-exceptional path, so it
produces no diagnostic. The script conflates "did not find any" with "did not look".

## Counter
See `assert-the-population`. In short: count what you skipped as rigorously as what you found, report
both, and fail when the skipped count is non-zero unless skipping was explicitly configured. Report the
population examined beside every finding, so a count can never be mistaken for a total.

## Evidence
The teaching point is the self-reference: the tool used to find a binding defect had the same defect
class as the defect it was hunting. Where a scan cannot be made exhaustive, its output must say "at
least N" rather than "N". Failure class 1.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/assert-the-population.md -->
---
id: assert-the-population
title: Assert the population — count what you examined and what you skipped
tags: [discovery, gates, fail-closed, evidence]
verified: 2026-12-21
counters: [silently-skipped-input, green-stage-beside-zero-output, empty-authority-set-noops-silently]
sources:
  - the executed-greater-than-zero rule, applied to every scan and not only to tests|devtools/run_tests.py, new-new/_integration/run_all.py
---

> Report the population a check examined, prove it is the population that exists, and fail when either is zero or incomplete.

## Symptom this prevents
Any variant of a check reporting success without having done work: a scan that skipped half its input,
a stage green beside zero produced units, an opt-in feature governing an empty set, a suite where every
test was skipped.

## Cause it addresses
"Nothing to do", "did nothing" and "could not look" share one representation — an empty result and exit
0. Findings are counted; the denominator is not. Without the denominator no reader can tell a clean
result from an absent one.

## Counter
Make the population a first-class output of every check, and assert three things rather than one:

1. **Examined is non-zero.** `executed > 0` belongs in the pass condition, not just the log. One
   codebase already had exactly this rule in its test runner and had not applied it to its integration
   runner or any of its scanners.
2. **Skipped is zero, or declared.** Count every input dropped — unparseable, inaccessible, filtered —
   and fail when that count is non-zero unless skipping was configured deliberately. A scan that cannot
   be exhaustive reports "at least N", never "N".
3. **Examined equals present.** Where the set that should exist is independently knowable, compare the
   two. "Specs examined == specs present" catches what a per-item loop never can.

Print the population beside the verdict so the two are read together. A reader seeing "0 findings over
0 files" draws the right conclusion immediately; "0 findings" alone does not.

## Evidence
The single most corroborated counter in this survey — it answers failure class 1, which recurs in every
repository examined so far and in the kit's own tooling. Cheap enough that its absence is never a
performance decision.
<!-- END ENTRY -->

<!-- ENTRY path=anti-patterns/merge-commit-is-the-largest-diff.md -->
---
id: merge-commit-is-the-largest-diff
title: The largest diff in the repository is a merge commit with an empty body
tags: [git, review, branches, provenance]
verified: 2026-12-21
countered_by: [resync-by-rebase-not-merge]
sources:
  - oversized resync merges dwarfed every feature commit|new-new/change-detect/change_detect.py, new-new/release-version/release_version.py
---

> When resyncing a long-lived branch produces a bigger diff than any feature, the least reviewable changes in the repository are also the ones nobody described.

## Symptom
The biggest commits in the recent window are not features. They are merges of the mainline into
long-lived personal branches — one at 169 files, 9,185 insertions and 1,509 deletions; another at 51
files and 7,792 insertions — against genuine feature commits of 3-10 files and 100-1,100 lines in the
same window. Each carries no description beyond a bare "merge main into <branch>", and over a thousand
deletions ride inside one of them. Alongside them sit conflict-resolution commits that silently choose
behaviour: "take main's pins and temp config", "preserve functional fixes".

## Cause
Long-lived per-person branches resynced by repeated merge rather than rebase. Every resync manufactures
a commit that no reviewer or future reader can diff meaningfully, because it mixes the mainline's whole
advance with whatever the resolver decided. The behaviour choice is real work and is recorded nowhere,
since a merge commit's body is conventionally empty.

## Counter
See `resync-by-rebase-not-merge`. In short: rebase or squash personal branches instead of merging the
mainline into them, and require any merge commit whose diff exceeds the repository's p90 feature commit
to state which behaviour it chose. A merge commit should never be the largest diff in a repository.

## Evidence
Failure class 7 (knowledge decays with no signal) compounded by class 3 (recorded evidence does not
describe what shipped). The deletions are the dangerous part: an addition in an unreviewable commit is
dead weight, a deletion is a behaviour change.
<!-- END ENTRY -->

<!-- ENTRY path=patterns/resync-by-rebase-not-merge.md -->
---
id: resync-by-rebase-not-merge
title: Resync a branch by rebase, and make an oversized merge declare what it chose
tags: [git, review, branches, gates]
verified: 2026-12-21
counters: [merge-commit-is-the-largest-diff]
sources:
  - p90 feature-commit threshold applied to merge commits|new-new/change-detect/change_detect.py
---

> Keep resyncs out of the history, and where a merge commit must be large, force it to say which behaviour it picked.

## Symptom this prevents
An unreviewable commit larger than any feature in the repository, whose body says nothing, carrying
silent behaviour decisions and deletions.

## Cause it addresses
A merge records that two histories met; it has no place to record what the resolver decided. Rebasing
removes the need for the record. Where a merge is genuinely required, the record has to be demanded
explicitly, because nothing about the format asks for it.

## Counter
Rebase or squash personal branches rather than merging the mainline into them, so a resync leaves no
commit at all. For merges that must exist, gate on shape rather than on intent, which is cheap and
needs only `git log`:

- compute the p90 of `--shortstat` across non-merge commits;
- for each merge commit, compare its own shortstat against that p90;
- fail when a merge exceeds it **and** has an empty body, with the message naming the threshold and
  asking which behaviour was chosen.

Gating on shape is what makes this enforceable: "describe your merge" is advice, while "a merge above
p90 needs a body" is a check. The same `git log` substrate serves a loosening audit, so the two share
one collection pass.

## Evidence
Derived from a repository where four separate resync and PR-merge commits each exceeded every feature
commit in the window. No module in the kit currently flags an oversized or behaviour-choosing merge —
a genuine gap, cheapest to add where change detection already reads history.
<!-- END ENTRY -->

---

## Backlog: lessons not yet written as entries

These are mined, abstracted and ready to convert; each line gives the intended slug and kind. Convert
in the same format above and re-run the splitter.

**Gates and enforcement** — `no-bypass-env-var` (pattern: hard gates have no environment-variable
bypass, only a reviewed allowlist change, with a ratification loop so the first trip of a legitimate
value becomes a one-line allowlist entry in the same change) · `deny-blocks-one-call` (pattern: a deny
blocks one tool call and never the session, before the write reaches disk, with the reason written as
an actionable fix instruction) · `llm-verdict-as-required-check` (anti-pattern: a merge blocker must be
deterministic — same input, same verdict) · `green-review-is-not-approval` (pattern: state the boundary
explicitly or people assume green means merged).

**Tests** — `suite-house-style` (pattern: `set -uo pipefail` without `-e` because you capture the exit
code while `-e` aborts at the first intentionally-failing fixture; no bare temp-directory creation;
assert both code and message; echo the actual code and output on failure) · `estate-pin-degrades-to-pass`
(pattern) · `skipped-test-policy-undeclared` (anti-pattern: one estate fails CI on any skip, another
tolerates no-tests-collected; both defensible, silence is not).

**Agents and models** — `per-tool-effect-over-session-mode` · `resume-restores-history-not-envelope`
(anti-pattern: tool allowlist, delegates, servers, model and auth must be re-passed and nothing errors
if you forget; record an envelope hash and refuse a resume whose envelope differs) ·
`vendor-workaround-without-expiry` (anti-pattern: a workaround carries the version it was found on and a
probe that detects obsolescence, or it outlives its cause) · `compaction-over-clean-start`
(anti-pattern: cost scales with transcript length; compaction keeps the summary and loses the detail) ·
`whole-repo-handed-to-a-reader` (anti-pattern) · `irreversible-phase-last` (pattern: write nothing
before the approval gate) · `state-to-files-not-transcript` (pattern).

**Reporting and reconciliation** — `exact-column-order-parity-is-its-own-test` (pattern: every other
comparison normalises names so it can match columns at all; one test must do the opposite) ·
`determinism-is-a-test` (pattern: run the resolved query twice, compare row count and an
order-independent hash) · `warm-median-not-one-run` (pattern: one discarded warm-up plus N measured
runs, cache disabled, compute neither started nor resized, take the median; carry an SLA, a higher
hard-fail limit, and a slow-outlier factor — observed: 30s SLA, 90s fail, 3× estate median outlier) ·
`spreadsheet-delivery-limits` (pattern: 1,048,576 rows, 32,767 chars per cell, 15 significant digits, a
leading zero means identifier-not-number; record the format chosen and the reason) ·
`exporter-quirks-are-part-of-the-comparison` (pattern: footer rows dropped before counting, line-feed-only
free text, run-time file names that are not an as-of) · `audit-table-with-no-verdict-column` (pattern,
with the loud caveat that filtering on a status of PASS returns nothing forever) ·
`recon-fingerprint-conventions` (pattern: hash business columns only, exclude audit columns, normalise
blank and NULL to one sentinel and record that you did, bucket by leading hex of the row hash, commit
expected fingerprint plus row count plus measure sum as a baseline) · `harvest-legacy-defaults`
(pattern: a report migrated from a prompt-driven tool has a default answer per prompt, and the old
answer set is what "the same report" means).

**Packaging and platform** — `stale-local-catalogue` (anti-pattern: update-everything against a stale
copy is a silent no-op; always refresh-then-reload) · `not-installed-versus-no-data` (pattern:
diagnostics must distinguish them, and platform is a mandatory escalation field because a
disproportionate share of defects are one-platform-only) · `shard-what-grows` (pattern: by subtopic
never by date, discovered by glob, merged back into one page) · `ration-the-nudge` (pattern: newest
headline not a count, auto-suppressed after a few unacknowledged sessions) ·
`arm-ci-before-the-executor-exists` (anti-pattern: a change-triggered workflow fires from the branch's
own copy and queues a job per change) · `mechanical-rewrite-must-be-reproducible` (pattern: compute it
deterministically and have the gate re-run the rewriter against the pre-image) · `vendored-copy-drift`
(anti-pattern: byte-identical or it is drift; list same-named scripts that must NOT be synced) ·
`freeze-the-baseline-for-a-round` (pattern: mechanical pass of asserted exact replacements first, each
old-to-new matching exactly once or the pass aborts, then semantic) · `single-file-html-blob`
(anti-pattern: produced a multi-megabyte committed artefact) · `exemptions-belong-in-the-contract`
(pattern, including: a list-of-records key written as a flat dict parses as ZERO entries, so a validator
must distinguish absent from parsed-to-empty; conditionally-required fields are a dependency rule, not
prose).

**Infrastructure** — `retained-resource-blocks-next-deploy` · `implicit-log-group-has-no-retention`
(pattern: declare every log group with retention and a shipping subscription — an estate with ~150
declared groups next to its functions) · `validation-layer-non-prod-only` (pattern, via a condition
resolving to no-value in production) · `parameter-constraints-as-validation` (pattern: allowed-values
list, pattern for a contact address, constraint description written as an instruction to a human) ·
`one-environment-table` (pattern: ten environment names on three accounts via one mapping block) ·
`derive-platform-tags-from-identity` (pattern: refuse hand-typing environment, region and business
unit) · `bootstrap-order-with-named-preconditions` (pattern: each unverified precondition with the exact
failure it would cause) · `accepted-finding-without-expiry` (anti-pattern: an accepted scanner finding
should expire like a waiver).

**Service behaviour** — `two-causes-one-403` (pattern: log the upstream error body and the
authentication challenge header on one truncated line, token never echoed — the difference between a
five-minute and a five-day diagnosis) · `generic-502-real-cause-logged` (pattern) ·
`unordered-list-endpoint-read-to-a-cap` (pattern: read to a hard cap and sort locally rather than
paging optimistically) · `half-state-server-config` (pattern: no model to serve, or a key missing with
no explicit opt-out, is exit-2 at startup) · `published-artifact-must-stay-loadable` (pattern: a change
to the contract module must stay backward compatible with already-published versions) ·
`platform-code-absent-from-the-item-contract` (pattern: a folder-level contract lets one generic suite
assert every item in the tree).

**Content and secrets** — `secrets-declared-by-name-only` (pattern: no value field at all; deployment
creates a missing one with a visible placeholder it never overwrites) · `browser-held-credential-in-memory-only`
(pattern: never in the URL, never in storage, forgotten on reload, disconnect and idle timeout; the
write it performs is an attributed commit) · `send-gate-controls` (pattern: allow-list recipient
domains, cap recipients at 25, destination URL as a secret, message read from the event file so it
never enters the run log, log only subject and recipient count) · `public-artifact-field-allowlist`
(pattern: strict allow-list with the reason in the header) · `capability-detect-then-label` (pattern:
never fail for a missing optional channel; a published view is a render of the file-of-record,
re-rendered to the same link on every change) · `escalation-contract` (pattern: exact command with
arguments, VERBATIM error text because paraphrase destroys the identifying wording, which entry was
already checked, the platform, component versions, an ordered cheap-first ladder, and an explicit
statement that it is not a brush-off).

**Defaults and constants** — `default-is-the-most-used-value` (pattern: pressing Run with nothing
changed reproduces previous behaviour; conversely a selector matching nothing should fail) ·
`timezone-and-substring-traps` (anti-pattern: a timezone conversion silently produces an all-NULL column
when the source format is unstated and does not match the engine default, so the source format must be
required; a substring rule's 1-based start position is the opposite of every surrounding language) ·
`positional-insert-column-order` (anti-pattern: a lint for an insert-select whose projection order does
not match the target DDL would be offline, instant and free) · `observed-default-constants` (pattern,
for scattering into module READMEs: request timeout 60s with a 20s connect/banner/auth timeout; health
probe 2s; upstream API 10s; token lifetime 1h with a 60s refresh margin; signed-link lifetime 1h; deploy
timeout cap 15 minutes because a hung run holds the per-repository-and-environment lock; destructive
batch cap 100 ids per run; recipient cap 25; log tail 200 lines).

## Open question for the kit

One lesson is a direct conflict rather than an addition: the surveyed estate uses **exit 3** for bad
input where `CONVENTIONS.md` specifies **exit 2**. The seed follows CONVENTIONS throughout. If the
estate's convention is ever adopted instead, every entry above that cites an exit code needs revisiting.
