# Productivity Aids — Repository analysis and next steps

**28 December 2026 · master · f43e2ee**
Scope includes the tracked repository, its design and migration notes, review by three specialist agents, local tests and synthetic examples. Paths and line numbers refer to this commit. The review sampled implementations across all major areas. Live accounts, remote databases, provider calls and deployments were outside the exercise.

## Executive summary

The strongest use case is a client engagement where the team needs to explain what it shipped, which data it used and how it checked the result. Project Forge starts the repository. Data tools document the inputs and the transformations. AI tools constrain what a model may return. Reporting tools turn the supporting evidence into something a reviewer can inspect.

**Prioritize reliability, verification and distribution before expanding the toolkit.** All six generated projects passed their local demos. Several individual checks still report success after examining only a subset of the data, losing track of a source or omitting part of the cost. Those errors matter most when someone relies on the result to certify a report, release data or authorize a paid action.

## Recommended sequence

| Phase | Work | How to tell it is done |
|---|---|---|
| 1. Reliability | Fix report certification, comparison limits, workbook coverage, withdrawn documents, privacy checks, duplicate writes and spending limits. | Each defect below has a regression test that reproduces the old behavior and verifies the fix. |
| 2. Verification | Establish repository CI, cover optional dependencies and close known resource leaks. | Every required suite executes in at least one job. Unexplained skips and new resource warnings fail the build. |
| 3. Consolidation | Migrate remaining V3 helpers, resolve known defects and organize modules by function. | The migration ledger passes its final check. Registry, path and link checks pass after moves. |
| 4. Distribution | Add dependency-aware exports, installable libraries and a searchable capability catalog. | A clean project can run a selected tool and its tests without access to the original checkout. |
| 5. Integration | Qualify one database, model provider and CI environment together. | A reproducible run traces a classified dataset through a pipeline to a cited answer and a verified report. |
| 6. Expansion | Add provider batch jobs, PDF and Word ingestion or further database adapters according to demand. | Each addition has a documented use case, failure tests and a working example. |

## Maturity assessment

These scores are the reviewers’ engineering judgments at the reviewed commit. They reflect the implementation, observed behavior and remaining work. They do not measure test coverage.

| Area | Score out of 10 | Basis |
|---|---:|---|
| AI engineering | 9 | Evidence grounding, replay and evaluation |
| Data engineering | 8.5 | Broad coverage of the pipeline lifecycle |
| Testing philosophy | 9 | Explicit checks for silent failures and cross-module behavior |
| Project scaffolding | 9 | All six recipes passed locally |
| Privacy and governance | 7.5 | Substantial controls with uneven enforcement |
| Financial engineering | 8 | Specialized filing and workbook validation |
| Deployment readiness | 6 | Extensive tooling with limited live validation |
| Architecture and maintainability | 6.5 | Consolidation underway, with multiple generations of tools |
| Discoverability | 5 | The root documentation omits much of the inventory |
| Packaging and distribution | 4.5 | Individual tools can require an undocumented set of sibling modules |

## Capability map

The reviewed commit has **1,930 tracked files**, including **945 Python files**. The [registry](registry.json) contains **112 modules**, including 68 Forge modules and 16 shared libraries. The remaining 28 include the integration runner, domain tools and the registry itself. The 93 top-level Python files in `new-v3/capabilities` belong to a single registry entry. These counts describe the code inventory. Several modules work together to deliver a single capability.

| Work | What is useful today | Boundary to plan around |
|---|---|---|
| Start a project | Forge renders Python and Node APIs, data pipeline, MCP tool, RAG app and static docs. It plans collisions, records file hashes, checks drift and preserves manual edits on upgrade. | A recipe chooses what to bring along. Generated approvals, pricing, image digests and integrations still need project-specific decisions. |
| Govern data | Classify columns, apply destination-specific policy, mask a tenant subset, suppress sensitive profile values, generate synthetic rows and document transfers. | Coverage depends on policy, object names and classification. Verify negative cases for joins, renamed fields and extracts. |
| Engineer pipelines | API pull, schema and data quality checks, SQL generation and migration, reconciliation, backfills, catalog differences and lineage. | SQLite is the strongest executable example. Generated dialect SQL needs tests on each target engine. |
| Deliver AI features | Provider adapters, mock and replay, structured output and repair, tool approval, prompt locks, retrieval, injection cases, judge calibration, regression tests, costs and audit logs. | The caller has to join these controls. Checking that a cited passage was retrieved establishes its identity. Whether it supports the answer is a separate question. |
| Investigate and report | Read-only evidence tools, interactive lineage, machine-readable graph shards, definition pins, report comparisons, report registry, financial and root-cause HTML, Word export. | Source connection setup and report interpretation remain engagement-specific. Verify output schema and completeness independently before sign-off. |
| Validate financial work | Inline XBRL numbers, units, statement context, label checks, metric selection, workbook formulas, cached values, VBA inspection and Python parity checks. | Callers supply filings and calculations. Workbook checks depend on a trustworthy recalculation and mapping. The bundled company sector data is marked illustrative in the [finkit documentation](finkit/README.md). |
| Operate and release | Claude Code guards, CI templates, policy and supply-chain checks, artifact digests, change windows, promotion, smoke checks, rollback, access reviews and handover packs. | Some controls detect a problem after the action. Vendor fixtures and source templates need environment-specific verification. |

## Project generation results

[Project Forge](new-new/project-forge/README.md) generated these projects in temporary directories. Times reflect a single local demonstration on Python 3.14.8 and Node 26.10.0.

| Recipe | What ran | Result | Time |
|---|---|---|---:|
| `api-python` | Generated CI, service tests, localhost smoke probes and drift verification | Passed | 2.9 s |
| `api-node` | Generated CI, service tests, localhost smoke probes and drift verification | Passed | 3.3 s |
| `data-pipeline` | Lint, synthetic data, SQLite migrations, quality checks and verification | Passed | 1.5 s |
| `agent-tool-mcp` | Lint, tests and verification | Passed | 1.3 s |
| `rag-app` | Lint, retrieval tests, scripted evaluations and verification | Passed | 1.8 s |
| `static-docs` | Generation, post steps, CI and verification | Passed | 1.3 s |

The [vendor validation notes](README.md#what-the-kit-has-not-run-against-real-vendors) identify which integrations have only been exercised with fixtures, generated configuration or local simulations.

## Three strengths to preserve

1. **Decisions backed by evidence.** In [`llmkit/grounded.py:1–25`](llmkit/grounded.py#L1), the model points at served text and code inserts figures and quotations. This removes a class of transcription errors. In `new stuff/report-pin`, a change in an underlying view can invalidate the earlier certification of a report. Together these suggest a useful design for reporting from financial or operational evidence.
2. **Tests that cross module boundaries.** `new-new/_integration/tests/test_seam_column_classify.py` checks how classification drives several consumers, including a missing policy action that must leave no output. `test_seam_privacy_manifests.py` passes the receipts from three tools into segregation checks. `test_seam_dag_lineage.py` checks node and edge preservation. The generated data pipeline tests run real SQLite migrations and a tenant-scoped query.
3. **Portability with traceability.** The standard-library emphasis and local mock modes work well for restricted environments. The registry gives modules stable names. Forge resolves required and optional dependencies and generates a project registry. The consolidation ledger preserves test identities, even documenting prior assertions that encoded a defect.

## What could lead to a wrong decision

These are prioritized by the consequence of relying on the result. Reproductions used local fixtures or simulated effects.

### Before approving reports or releasing data

**A certified report can gain undeclared columns.** The sample contract for RPT-001 declared three columns. A fake warehouse returning one additional column produced a four-column result and CSV, each still labeled certified. With the columns argument omitted, the contract resolves the declared set but the query builder emits `SELECT *`. Project `binding.columns` explicitly and compare returned names, ordering and types with the binding before returning or exporting. Test both paths against a changed view.

[`reports/report-registry/server/report_contract.py:406–425`](reports/report-registry/server/report_contract.py#L406) · [`reports/report-registry/server/report_core.py:283–284,319–350`](reports/report-registry/server/report_core.py#L283)

*Fixed in part in 3fb88dd, 3f11da8 (reliability plan Task 1; 0ddbecd's refusal of a column declared twice was removed by the audit round, e3d245c). Still open: swapped columns that differ only in letter case (`id`, `ID`) are still certified, as at 15a6e0f; a declared type with an inner space (`DECIMAL (18,2)`) and a returned name that upper-cases to the declared one (`Straße` for `STRASSE`) are refused, both introduced by this branch; a driver that returns fewer types than columns leaves the rest unchecked; SHORT, BYTE and DEC cannot be declared as types; a definition id, name or output, notes, filters, column picks or params of the wrong type raise raw errors, and wrong-typed notes leave an empty workbook after the SQL ran; a blocked report given a duplicate filter reports the duplicate, not the block; each has an expected-failure test in reports/report-registry/tests.*

**A display limit changes report sign-off.** A keyed CSV test had two changed names and only the first difference classified. Changing only `--max-diffs` gave these outcomes.

| Limit | Reported outcome | Exit |
|---|---|---|
| 0 | Match | 0 |
| 1 | All differences classified | 0 |
| 2 | One unclassified difference | 1 |

The warning about truncation does not prevent automation from accepting the result. The default limit of 100,000 can encounter the same problem on a large comparison. Count and classify every difference before limiting the rows written. A cap should never change the decision.

[`reports/reference-compare/reference_compare.py:245–259,281–314`](reports/reference-compare/reference_compare.py#L245)

*Fixed in part in 7b67d34, 35d24a8 (reliability plan Task 2). Still open: a ledger row copied from a new diffs file into a seven-column ledger, or marked `key_format` 1, can approve a different key, and two rows of different versions for a repeated column are both dropped, all three introduced by this branch; a negative `--max-diffs` is accepted; a difference left unclassified because the limit kept it out of the earlier file is not named as such; memory grows with the number of differences, not the limit, introduced by this branch (the verdict now counts every difference); a diffs file without `key_format` read by the other tool can tag a different difference, as at 15a6e0f; recon writes a bool key part as `True` where the rows lib writes `true`; each has an expected-failure test in reports/reference-compare/tests and new-new/recon/tests.*

**Spreadsheet parity can succeed without evidence.** An empty link list passed under default coverage. In another fixture an unlinked formula fell out of coverage when its cached value disappeared. Require at least one comparison and distinguish a missing cache from a formula known to return an empty string. Report incomplete coverage separately.

[`xlkit/parity.py:56–58,143–145,160–191`](xlkit/parity.py#L56)

*Fixed in part in a0dd39f (reliability plan Task 3). Still open: absolute (`$B$1`) and lower-case references read blank in parity and in `Workbook.value` and `formula`, and defined-name references in parity; cells without an `r` attribute collide, and duplicate addresses or a cell in the wrong row are not errors; a broken package (a missing or malformed workbook, relationships or shared-strings part, a shared-formula follower without its master) raises KeyError, ParseError or IndexError, and a ValueError from the reader exits 1, instead of exit 2; a one-shot `cover` iterator is spent before the scan, as at 15a6e0f; the workbook dump prints an uncached data-table cell as a bare `=`, where 15a6e0f left the cell out, introduced by this branch; an unlinked, uncached data-table master cell on a covered sheet passes parity, as on master (15a6e0f; fixed during the run and undone by its audit round), contrary to a ruling pinned by a passing test, so which side stands is undecided; each has an expected-failure test in xlkit/tests.*

**A withdrawn document can remain searchable.** In a fresh generated RAG project, three sample documents were indexed. After moving retention.md outside the source tree and rebuilding, the script reported two documents, the index reported three unchanged files, and retention.md ranked first. The script reuses a redacted staging directory. Pruning sees the obsolete copy as a current source. Build a fresh staging directory and atomically publish a verified replacement. Test removal, rename and failed rebuilds. A second probe showed two roots with the same relative filename can overwrite each other. Add a root identifier or reject collisions.

[`new-new/project-forge/templates/rag-app/scripts/build_index.py:33–45`](new-new/project-forge/templates/rag-app/scripts/build_index.py#L33) · [`new-new/rag-lite/rag_lite.py:442–452,492–535`](new-new/rag-lite/rag_lite.py#L442)

*Fixed in part in 1c2804d, c8bcf0e (reliability plan Task 4). Still open: a withdrawn document stays retrievable through a write-ahead log left beside the index, and after two overlapping builds, both as on master (at 15a6e0f any rebuild left it retrievable; these are the two cases the fix does not cover); an empty source folder with an invalid redaction config replaces a populated index with an empty one, as at 15a6e0f; a rebuild makes a private (0600) corpus document world-readable, and one folder named in two letter cases is refused as a root collision, both introduced by this branch; a root named twice counts each file twice; a binary file collides with a text file of the same name although only one is indexed, introduced by this branch; the indexer's exit 2 is reported as 1; an interrupt at four points escapes without the state report; an output or staging folder that cannot be made, or a cleanup error after a verified publish, ends in a traceback; a set-aside folder left by cleanup is not named, and temporary indexes left by killed runs are not removed; each has an expected-failure test in new-new/rag-lite/tests and the rag-app template tests.*

**Privacy decisions are uneven across callers.** The central model client requires a policy or explicit opt-out with an approval reference. Independent embedding adapters and the Claude CLI runner lack the same mandatory step. Evaluation results store a 300-character output preview. A known data-quality sampling issue can also leave a value visible when the classification belongs to another object. Apply one policy at outbound calls and retained outputs, then test with recognizable synthetic values. Default to withholding ambiguous samples.

[`new-new/llm-client/llm_client.py:519–549`](new-new/llm-client/llm_client.py#L519) · [`llmkit/embed.py:222–250`](llmkit/embed.py#L222) · [`llmkit/runners.py:42–57`](llmkit/runners.py#L42) · [`new-new/llm-eval/llm_eval.py:544`](new-new/llm-eval/llm_eval.py#L544) · [`new-new/dq-assert/dq_assert.py:378–388`](new-new/dq-assert/dq_assert.py#L378)

*Fixed in part in ac6cec2, 1ffd12b, 72903af, with 62c3569 and 4ed1197 (reliability plan Tasks 5, 6, 7). Still open: an email split across two text blocks goes out on the Anthropic adapter, as at 15a6e0f; an opt-out built through llm-client and through llmkit's own loaded copy, or checked against a `Gate` imported by bare name after a client was built, has a different `Gate` class, both introduced by this branch; a pickle round trip drops values held in a subclass's `__slots__`, which 15a6e0f's code kept (not confirmed by a run there: the test needs a part of llm-client that 15a6e0f lacks); a failed import of pricing, spend or promptcache leaves the lib folder on `sys.path`, and a module of that name imported earlier is used instead of the registry's, as at 15a6e0f; a policy whose llm rule is hmac with no key loads and fails at the first redaction; outbound-privacy imports `_kitpath` by bare name; in llmkit, statements `"7"` and `7` share one verdict, so a supported one can replace an unsupported one, introduced by this branch; a system prompt passed in `extra_args` is not redacted, as at 15a6e0f; the gated runner's inner runner and gate can still be reached or swapped through closures and slots; in evaluation previews, a card or an IBAN cut by an overlapping detection shows part of its digits (the IBAN as at 15a6e0f), and a hand-built `Gate` with a blank approval reference turns retention on; in dq-assert, a name with an empty schema part clears a column for another object, as at 15a6e0f, and one name quoted two ways hides its own unclassified column, introduced by this branch; each has an expected-failure test in new-new/llm-client/tests, libs/outbound-privacy/tests, llmkit/tests, new-new/llm-eval/tests and new-new/dq-assert/tests.*

### Before automating paid calls or writes

**A write may happen twice.** A simulated step recorded a delivery then raised an exception before acknowledging it. One configured retry delivered again and the workflow succeeded, despite an explicit local idempotency key. Timeouts already get special handling. Extend review to ambiguous failures, or pass a stable key to a destination that actually deduplicates the write. Test a lost acknowledgment and recovery.

[`new-new/workflow-runner/workflow_runner.py:655–707,725–747`](new-new/workflow-runner/workflow_runner.py#L655)

*Fixed in part in 1eaba75 (reliability plan Task 8; 3239c97 was removed by the audit round, 94c0a0e). Still open: a step that passes its own `idempotency_key` has it replaced by the runner's, and on Python 3.14 a target whose annotation names a type imported only under `TYPE_CHECKING` goes to review instead of running, both introduced by this branch; a target behind a `functools.wraps` decorator gets no key, and a target whose import raises SystemExit escapes the step, both as at 15a6e0f; a write step that provably never ran (missing module, bad arguments, missing binary) goes to review, introduced by this branch (15a6e0f failed it); an exception message with a lone surrogate leaves the run `running`; each has an expected-failure test in new-new/workflow-runner/tests.*

**An agent can overshoot its stated budget.** A simulated response consumed 10 tokens and $2 against limits of five tokens and $1. The loop returned completed. A variant also dispatched a tool before the next budget check. Reserve projected spend with the client where possible, cap the request and check actual usage before completion or tool dispatch.

[`new-new/agent-loop/agent_loop.py:438–498`](new-new/agent-loop/agent_loop.py#L438)

*Fixed in part in 5818825, 843a10e (reliability plan Task 9). Still open: cached reads and writes do not count toward `max_tokens`, as at 15a6e0f; a token count given as the string `"10.0"` is written to the audit log in a form llm-audit's report cannot read, and a blank `max_cost_usd` crashes a zero-token run, both introduced by this branch; a non-numeric `max_cost_usd` raises instead of exiting 2; limits given as int or float subclasses are read through the subclass's own conversion (the cost limit given as a non-finite float subclass introduced by this branch; the others as on master); with both 5-minute and 1-hour cache writes and no aggregate, one is dropped; a call that ran can be logged `budget_stopped`; a refusal that carries tool calls does not log them; wherever the int-to-str digits limit is in force (Python 3.11 and later, and the security releases 3.9.14+ and 3.10.7+), the CLI raises on a token count over 4300 digits; a usage mapping whose `dict()` view is empty is audited as no tokens; llm-audit's CSV export writes an approval reference that begins with `=`, `+`, `-` or `@` where a spreadsheet evaluates it; each has an expected-failure test in new-new/agent-loop/tests and new-new/llm-audit/tests. A usage key the loop does not know is ignored again, as at 15a6e0f.*

**Evaluation totals omit judge costs.** One simulated candidate and three judge calls at $1 each produced a $1 run manifest. Report separate candidate and judge usage, total known spend, and the number of unpriced calls. The generated RAG example also tests scripted prompt cases independently of its runtime retrieval and answer path. Add one evaluation that replays the actual serving path and checks evidence for each required claim.

[`new-new/llm-eval/llm_eval.py:398,525–554`](new-new/llm-eval/llm_eval.py#L398) · `new-new/project-forge/templates/rag-app/ci.json:17–22` · [`new-new/rag-lite/rag_lite.py:755–787`](new-new/rag-lite/rag_lite.py#L755)

*Fixed in part in 2164854, a79e594 (reliability plan Task 10). Still open: rendering a run manifest written before the cost object raises KeyError, and `calibrate` refuses a row whose output is an empty array, both introduced by this branch; a reply that is a mapping and carries its cost as an attribute, or a `Fraction` cost, is counted unpriced; `gate`, `diff` and `baseline` crash or pass on hand-edited malformed result rows, and `baseline` accepts NaN and Infinity token counts; the rag-app serving-path check reads a withdrawn period stated as a myth, struck through or inside an HTML comment as supporting the claim, introduced by this branch; agent-loop and llm-eval read eleven kinds of cost differently (true, false, NaN, infinite, negative, Decimal, beyond float range), each as its module did at 15a6e0f or as a kept check requires; each has an expected-failure test in new-new/llm-eval/tests, the rag-app template's tests/test_serve_path.py and new-new/_integration/tests.*

**A successful deployment can still have an approval or evidence problem.** In the shipped integration test, a committer approves their own change, simulated promotion succeeds and subsequent checks flag it. A failed evidence hook can produce a warning while promotion exits successfully. If independent approval is required, check the verified identities before deployment. Record release health and evidence completeness as distinct results, and require both for sign-off.

[`new-new/_integration/tests/test_seam_promote_evidence_sod.py:74–83`](new-new/_integration/tests/test_seam_promote_evidence_sod.py#L74) · [`new-new/deploy-promote/deploy_promote.py:334–348,477–479`](new-new/deploy-promote/deploy_promote.py#L334)

*Fixed in part in 695be6f (reliability plan Task 11). Still open: a full-width or small `@` (U+FF20, U+FE6B) before the `@time` suffix leaves the time in the name, so a committer who writes it is counted as independent; a deployer given with a trailing space (`--who "ops "`) can approve, as at 15a6e0f; who and committer are stored unstripped; a concurrent promote of the same digest, environment and deployer in the same second writes a record that satisfies the match; `ledger` and `evidence_ledger` pointing at one file are not refused; promote reports `evidence: recorded` for an unterminated ledger the verifier rejects, as on master (15a6e0f); a release recorded into a ledger rotated while deploy-evidence waited for its lock exits 3, introduced by this branch; with a deployer and a committer both given with trailing spaces, the gate's note names only the committer, a defect in the note the branch added; each has an expected-failure test in new-new/deploy-promote/tests.*

## What to change in the engineering workflow

- **Align every gate with the shared rules.** `libs/ground-rules` distinguishes invalid, inconclusive and failing inputs. Extend that discipline to the older CLIs. A synthetic empty test stage in `new-new/ci-entrypoint/ci.py` succeeded. In [`new-v3/capabilities/freshness_window.py:165–181`](new-v3/capabilities/freshness_window.py#L165), a future timestamp still qualified as ready. Test absence, truncation, unexpected input and stale data at the public entry points.
  *Fixed in part in b9e6eca, cac11bd (reliability plan Task 12): the empty `ci.py` stage is now exit 2. Still open: `--preset` with a missing `--config` runs the preset alone; with a preset, an unused config value nested 600 deep exits 1; malformed config documents (a numeric `cwd`, a timeout `"x"`, a null `env_allowlist`, a list where an object is wanted) raise a traceback instead of exiting 2, as at 15a6e0f; a host override that gives an unselected stage `"needs": null` crashes validation, and an unresolved host-override dependency stops a `--no-deps` run, both introduced by this branch; a dependency cycle that exists only in this host's override names no OS in its message (15a6e0f did not report the cycle at all), contrary to a ruling pinned by a passing test, so which side stands is undecided; each has an expected-failure test in new-new/ci-entrypoint/tests. The `freshness_window.py` future-timestamp case was not in the plan.*
- **Make deployment instructions executable.** Forty registry entries declare required dependencies. Copying only llmkit and importing llmkit.llm failed because the registry was absent. Its five direct dependencies expand to eight required modules. Generate a self-contained export with a minimal registry and test it outside the original checkout. Preserve copy-only instructions for genuinely independent tools.
- **Reconcile the root README with the registry.** Put six recipes and three complete workflows up front. Mark the maturity of each integration and the command that last proved it. The 68 Forge manifests all say 0.1.0, so version alone conveys little readiness. Keep design history in the plans and current status in one generated inventory.
- **Run a meaningful CI matrix.** Check the minimum and current Python, add a job with optional SQL, workbook and AI dependencies, and exercise Windows and PowerShell separately. Include the Node report suites and evidence self-tests. Require coverage of each expected suite in at least one job. Record explicit reasons for legitimate platform skips.
  *Written and generated in 2caa336 and 361695e (verification plan): .github/workflows/ci.yml, generated from guardrails/registry/ci-profiles.json. First green run 52718877128 on branch ci/verification (2026-12-30), all six jobs, after five rounds of fixes to the profiles, the allowlist and three tests.*
- **Use the test ledger to finish consolidation incrementally.** The [ledger](docs/superpowers/plans/v3-test-ledger.tsv) check returned zero violations for 2,735 original entries. Of those, 869 moved, 126 were rewritten, 21 inverted to pin fixes, and 1,719 remain pending migration. Pending refers to location, not a failing test. The root README lists known defects in 20 remaining capabilities. Resolve those before promoting affected helpers to shared dependencies.

## Architecture and distribution

The current names `new stuff/`, `new-new/` and `new-v3/` describe when code arrived. Organizing tools by function would make the repository easier to navigate. The [existing layout analysis](NEW-MODULES-ANALYSIS.md) and [module migration procedure](standards/MOVING-AND-RENAMING-MODULES.md) provide a starting point.

One possible layout groups the code under `libs/`, `ai/`, `data/`, `finance/`, `governance/`, `delivery/`, `reporting/`, `scaffolding/`, `integrations/`, `standards/`, `examples/` and `docs/`. Treat these as candidate names. Start with the catalog and dependency-aware export so users benefit before the directory moves finish.

## Revised roadmap

The [root README](README.md) and [roadmap](ROADMAP.md) understate several capabilities already present in the repository. Use this assessment to distinguish existing tools from the remaining work.

| Original item | Current assessment | Next investment |
|---|---|---|
| Masking | Substantial implementation | Consistent outbound and retained-data controls |
| Profiling and contracts | Implemented across files and tables | Connect contract scope to actual returned rows and columns |
| Read-only database access | Per-tool checks and a strong SQLite example | Shared driver with enforced read-only sessions, deadlines, row limits and query receipts |
| Provider batch jobs | Work splitting exists | Add submit, poll, collect, retry and accounting only when workloads justify it |
| Document ingestion | Good HTML and workbook coverage | PDF pages and Word sections with durable citation locations |
| Whole-repo checks | Local runner exists | CI matrix, missing suites, reliable skip and failure reporting |
| Packaging | Forge handles whole projects | Reliable export or installation of selected libraries |
| Evaluation | Real scorer, baseline and gate support | End-to-end replay through the deployed path and complete cost reporting |

## Three practical applications

- **AI engineering accelerator.** Start with a generated application, then add controlled model access, retrieval, tool approval, privacy checks, evaluation and audit records.
- **Data modernization toolkit.** Inventory existing systems, map lineage, validate migrations, reconcile results and produce handover documentation.
- **Financial intelligence platform.** Combine financial statement extraction, workbook validation, evidence-grounded AI and executive reporting.

The strongest demonstration would connect all three. Classify a synthetic financial dataset, apply the destination policy, run a verified pipeline, produce an answer with figures copied from served evidence, and generate a report. Include the input hashes, quality results, citations, costs and report definition so a reviewer can trace a number back to its source. Then remove a source or change a view and demonstrate that the affected result can no longer be certified.

## Verification record

Two temporary checkouts from the committed tree kept the working directory unchanged. Sandbox restrictions initially blocked local test servers. The checks below used a rerun with localhost available. Both interpreters produced identical summaries. No external services were exercised.

| Check | Result |
|---|---|
| Python 3.9.6 and 3.14.8, each running `check_all.py --fail-on-skip` | Registry, path and Markdown link checks passed. Zero failed steps. The strict command exited unsuccessfully due to skips. |
| 100 module suites on each interpreter | 7,517 counted including 228 skips, leaving 7,289 executed. The four biggest gaps were lineage 93/149 skipped, Claude hooks 60/106, llmkit 46/508 and report profiling 19/19. |
| Integration phase on each interpreter | 1,931 counted as run and seven skipped. This includes reruns of the 68 Forge modules. Adding phases would overstate distinct coverage. |
| Resource handling | The runner lists 12 module exceptions for known unclosed connections, files or HTTP responses. See the [resource warning exceptions](guardrails/registry/known-resource-leaks.txt). Since then all twelve are closed and the list is empty (cbea10d, a0e66c1). |
| Forge demo on Python 3.14.8 and Node 26.10.0 | Six of six passed. Both services ran localhost smoke probes. The pipeline, MCP and RAG recipes ran lint, tests and verification. Static docs ran generation, post steps and verification. |
| Node reports, run separately | 53 finance, 43 root-cause and 13 Word conversion tests passed. Both sample HTML reports rendered. |
| Evidence fetchers, run separately | The object DDL, metric and catalog self-tests passed 135, 331 and 10 checks respectively. The Glue self-test could not run because boto3 was unavailable. |
| Other checks | Migration ledger had zero violations. The sample lineage builder emitted 16 nodes and 18 edges. |

### Repeat the main checks

Run from the repository root with the intended Python interpreter. The demos need localhost access for the service probes. Install the report dependencies in each report directory before running the Node suites.

```sh
python3 -B check_all.py --fail-on-skip
python3 -B new-v3/v3_ledger.py check
python3 -B new-new/project-forge/demo.py --all
(cd reports/finance && npm test)
(cd reports/root-cause && npm test)
(cd reports/md2docx && npm test)
```

### Reproduce two priority findings

**Comparison limits.** Use two CSV files with headers `id,name`. In the actual file, use rows `1,Alpha` and `2,Beta`. In the reference file, use `1,Gamma` and `2,Delta`. Run [reference-compare](reports/reference-compare/reference_compare.py) with `--keys id`, classify only the first difference as `timing`, then supply that file through `--classified` on subsequent runs. Vary `--max-diffs` between 0, 1 and 2. The unresolved difference should prevent sign-off regardless of the display limit.

**Withdrawn documents.** The following commands create a temporary RAG project, move one sample document outside the source folder and rebuild. At the reviewed commit, the withdrawn document was the top result.

```sh
work=$(mktemp -d)
python3 -B new-new/project-forge/forge.py new --recipe rag-app --name review-rag --out "$work/review-rag" --apply
(
  cd "$work/review-rag" || exit 1
  python3 -B scripts/build_index.py
  mv docs/source/retention.md ../withheld.md
  python3 -B scripts/build_index.py
  python3 -B tools/rag-lite/rag_lite.py query --index out/rag.sqlite --q 'how long are request records retained' -k 1 --json
)
```

*Note, 2026-12-30.* Phase 1 of the roadmap was executed on branch `fix/reliability` by the reliability plan (docs/superpowers/plans/2026-12-28-reliability.md). Every code task (1–12 and 14) was checked, reviewed and attacked by a second model; no task passed the adversarial seat cleanly. A fix pass, an audit round that removed validation the task briefs did not ask for, and three further adversary passes followed; the defects the last pass found were recorded, not fixed (one, Task 6 F3, was judged a broken proof and not recorded). The remaining gaps are expected-failure tests: at 19731de the tree holds 149 `expectedFailure` decorator lines, against 0 at 15a6e0f (`git grep -c "expectedFailure" -- '*.py'`, summed, gives 150; one of those lines is prose in a docstring and none is an import; one decorator in llm-eval makes 16 tests, so a test run reports more expected failures than there are lines). Task 14 (agent-loop: a partial or unreadable approval file is not an approval) was added during the run and has no finding above. Still open there: a partial approval file completed after the timeout still approves, and an approval file whose reference is `NaN` grants approval, both as on master (at 15a6e0f any file named `.approved` approved), fixed in the run and undone by its audit round; a reference of `0` lowers the SIEM severity of an approved irreversible action, introduced by this branch (its audit round). Also open there: a decision file left by an earlier identical call answers a new request, and one decision approves the same irreversible call made twice in one step, both as at 15a6e0f; a non-numeric approver timeout ends in a traceback, and a NaN timeout never fires; a tool call made from inside a tool handler has no outcome record; each has an expected-failure test in new-new/agent-loop/tests. fix/reliability is not merged into master. It is merged into ci/verification (fafa643); ci/verification is pushed and not merged to master, and CI has run the whole repository green there (first green run 52718877128 on branch ci/verification). The last whole-repo run on fix/reliability itself was at 449bf90, where one step failed (the integration money-rule seam test, since resolved in a01e308 by pinning the disagreements as expected failures); at 19731de only the suites of the touched modules, the integration seam tests and the rag-app recipe were run, on Python 3.14 and 3.9.
