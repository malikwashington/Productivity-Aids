# artifacts

The bytes that shipped: built reproducibly, never republished, sealed to the evidence that describes them, and verified as a set. Package `artifacts`; depends on `ground-rules`, found by name. A lib never prints or exits: bad input raises an `InputError`, and a requirement that failed raises an `Unsatisfied`.

| Submodule | What it does |
|---|---|
| `artifact_evidence` | `seal(record, paths, root=, now=)` adds each file's `sha256` and size, keyed by a path relative to `root`; `verify(record, root=)` lists what no longer matches; `require` raises `EvidenceMismatch`. A record with no artifacts block gives the one problem `UNSEALED`. |
| `deterministic_archive` | `build(entries, executable=, text=)` writes a zip whose bytes depend only on the names and contents: fixed epoch, sorted, stored, pinned modes. Only the entries named in `text` have line endings changed. |
| `immutable_archive` | `check(name, data, existing_digest=, allow_replace=)` returns WRITE for a free name, SKIP for identical bytes, and raises `AlreadyPublished` for different bytes. |
| `set_manifest` | `build(members, set_id=, built_from=)` and `verify(record, observed)` find a missing, extra, altered, empty or colliding member of a set that each verified alone; `require_set` raises. |
| `generated_artifact` | `compare(rendered, present)` splits a generated surface into stale, missing, orphaned and matching files. |
| `step_binding` | `verify(specs, observed)` binds each artifact to the step that declared it, in order, at the declared count; `require_bound` raises. |

## Verdicts

- `artifact_evidence.verify` returns a list: empty is PASS, `[UNSEALED]` is INCONCLUSIVE, anything else is FAIL.
- `generated_artifact.Comparison.verdict`: any stale, missing or orphaned file is FAIL; no difference and at least one match is PASS. Nothing compared (both surfaces empty) is INCONCLUSIVE, and `clean` is False.
- `set_manifest.Report.verdict` and `step_binding.Report.verdict` follow `VERDICT_OF`. An empty set member is INCONCLUSIVE; every other defect is FAIL.
- `immutable_archive` is a decision. `PERMISSIVE` is `{write, skip}`; empty data is refused.

## Digests

A digest is `ground_rules.bytes_digest`. Two stored forms are bare hex and stay so, so records written before the move still verify: the `sha256` of each artifact in an `artifact_evidence` record, and `SetRecord.set_digest`. The tests pin both against literals recorded from the old code.

`artifact_evidence.digest` streams the file through `ground_rules.canonical.file_digest`, so its memory does not grow with the artifact.

## Defects fixed in the move

- b1 D12: `deterministic_archive` rewrote the line endings of every entry, which corrupted binary ones. The flag `normalise_newlines` is removed; `text=` names the entries to normalise.
- b1 D14: `artifact_evidence.verify` followed `../` and absolute paths out of `root`, and raised on an entry that was not an object. Both are now problems in the list.
- b2 D28: non-bytes input to `generated_artifact` and `immutable_archive` was a `TypeError`; it is an `InputError`. The same holds in `deterministic_archive`.
- b3 7: `set_manifest.verify` keyed `observed` by name, so a repeated name hid a bad member. It now raises `DuplicateName`, and it also compares `source_path`, recomputes the record's `set_digest`, and reports observed members that share a source path.

## Removed

`deterministic_archive.digest` and `immutable_archive.digest_of`: use `ground_rules.bytes_digest`. A caller that wants the bare hex of an archive takes `bytes_digest(data).split(":", 1)[1]`.
