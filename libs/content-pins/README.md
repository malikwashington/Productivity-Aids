# content-pins

A digest that binds an approval, lock or record to its content. Package `content_pins`; depends on `ground-rules`, found by name. A lib never prints or exits: bad input raises an `InputError`, and a requirement that failed raises `Unsatisfied` or its subclass `ChainBroken`.

| Submodule | What it does |
|---|---|
| `approval` | `digest_of(item, scope=, defaults=, drop=, collapse_whitespace=)` pins content to a mandatory scope. `state_of(mark, item, scope=, upstream=, upstream_unapproved=)` gives approved, changed, stale-upstream or unapproved; a mark that recorded upstream digests is stale-upstream when `upstream` is not supplied. `unresolved(states)` names the ones that do not hold. Merges approval_digest and review_hash. |
| `config_cache_key` | `key(contract, identifying=, prefix=, length=)` hashes the whole resolved contract, with identifying fields hashed too; `explain` and `differs` show what went in or moved. Sets and other unordered values key the same in every process. |
| `descriptor_identity` | `compare(local, remote, reference=, artifacts_present=)` proves the reviewed descriptor is the one at the reference, with artifacts resolved on it. A failed fetch is `fetch-failed` (UNREADABLE). A differing field is reported by key and digests, never values. `require_identical` raises `Unsatisfied`. |
| `intent_pin` | `shape`, `shape_hash`, `differences`, `assert_same_shape` prove two copies share a shape while placeholder values differ. Paths are `encode_parts` keys, so `1` and `"1"`, and `"a.b"` and `a` over `b`, stay apart; `Difference.path` is the readable form. |
| `version_lock` | `lock_entries`, `check`, `updated`, `assert_locked` pin `Item(key, version, content)` to a digest so nothing changes in place. An empty current is INCONCLUSIVE. Entry ids are `encode_parts` of (key, version). |
| `chain_verify` | `verify(records, digest_of=, from_checkpoint=)` recomputes every digest and checks every link; `link` and `seal` verify first. A checkpoint past the last record raises; an empty chain is EMPTY (INCONCLUSIVE, not `ok`; `link` still appends to it). |

`approval`, `descriptor_identity`, `intent_pin`, `version_lock` and `chain_verify` declare `VERDICT_OF` (`intent_pin` lists its states in `STATES`, since `MASKED` is a kind token). `config_cache_key` exports `MASK`, a prefix, and declares `STATES = ()`.

`chain_verify` has no digest layout of its own: the caller's `digest_of(index, payload_digest, previous_digest)` is what each record is recomputed with. `seal` takes `digest_of` too, since it verifies first.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `ground-rules` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
