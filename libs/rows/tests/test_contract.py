"""The shared contract suite (P1 to P11 and the exception bases) over every public function of rows."""
import json

import _libpath  # noqa: F401
import rows
from rows import batch_envelope as be
from rows import key_fitness as kf
from rows import keyed_random as kr
from rows import rowset_fingerprint as rf
from ground_rules.contract import Param, Subject, contract_tests
from ground_rules.require import require_sequence_not_str
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

STATEMENT = "load.sql:MERGE ON t.id = s.id"
ROWS = [["a", 1], ["b", 2]]


def _serialize(envelope):
    return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()


def _typed(parts):
    # row_digest folds None with "" and 1 with "1" on purpose (that is the NULL rule), so P8's typed
    # collision pairs would fail it by design. Tagging each part with its type keeps P8 about what it is
    # for -- separators and escapes -- while the digest literals pin the escaping end to end.
    return rf.row_digest(["%s:%s" % (type(part).__name__, part) for part in require_sequence_not_str(parts, what="parts")])


def _fingerprinted(fingerprint):
    # A fingerprint holds no verdict; it has described rows, or it described nothing.
    return PASS if fingerprint.row_count else INCONCLUSIVE


def _differences(buckets):
    return PASS if not buckets else FAIL


SUBJECTS = [
    Subject("rowset_fingerprint.normalise",
            call=lambda value: rf.normalise(value), valid=dict(value="x"), params={}),
    Subject("rowset_fingerprint.fixed",
            call=lambda value, places: rf.fixed(value, places), valid=dict(value=3, places=2),
            params={"places": Param("number")}),
    Subject("rowset_fingerprint.row_digest",
            call=lambda values: rf.row_digest(values), valid=dict(values=["a", "b"]),
            params={"values": Param("population")}),
    Subject("rowset_fingerprint.row_digest",
            call=lambda parts: _typed(parts), valid=dict(parts=("a", "b")), params={"parts": Param("parts")},
            golden=[(("a", "b"), "9404f90d9dc21d3ed88021585260765f"),
                    (("~",), "0d689c6864e34cd17419d04ccb169329"),
                    ((None, ""), "87b0543f7d03bec5de3bf9441eb7c774"),
                    (("a|b", "c"), "72d4306f6c0a18b759cd1fe25504efa1"),
                    (("\\|",), "3d90090359eb4fc53079384e02b69475"),
                    (("x\\", "|y"), "0ffb828ac5768682358712021b87db11"),
                    ((1, True), "7d59d5bfa716e07b6c2b09ddbd955022")]),
    Subject("rowset_fingerprint.fingerprint",
            call=lambda rows, metric, width, places: rf.fingerprint(rows, metric=metric, width=width, places=places),
            valid=dict(rows=ROWS, metric=1, width=2, places=6),
            params={"rows": Param("population"), "metric": Param("number"), "width": Param("number"),
                    "places": Param("number")},
            judge=_fingerprinted),
    Subject("rowset_fingerprint.differing_buckets",
            call=lambda left, right: rf.differing_buckets(left, right),
            valid=dict(left=rf.fingerprint(ROWS), right=rf.fingerprint(ROWS)),
            params={"left": Param("population"), "right": Param("population")},
            judge=_differences),
    Subject("key_fitness.check",
            call=lambda rows, key_columns, sample_limit: kf.check(
                rows, key_columns=key_columns, declared_by=STATEMENT, sample_limit=sample_limit),
            valid=dict(rows=[{"id": 1}, {"id": 2}], key_columns=["id"], sample_limit=10),
            params={"rows": Param("population"), "key_columns": Param("names"), "sample_limit": Param("number")},
            judge=lambda report: report.verdict),
    Subject("key_fitness.assert_fit",
            call=lambda rows, key_columns, sample_limit: kf.assert_fit(
                rows, key_columns=key_columns, declared_by=STATEMENT, sample_limit=sample_limit),
            valid=dict(rows=[{"id": 1}, {"id": 2}], key_columns=["id"], sample_limit=10),
            params={"rows": Param("population"), "key_columns": Param("names"), "sample_limit": Param("number")},
            judge=lambda report: report.verdict),
    Subject("batch_envelope.pack",
            call=lambda rows, max_rows, max_bytes: be.pack(
                rows, max_rows=max_rows, max_bytes=max_bytes, serialize=_serialize),
            valid=dict(rows=[{"id": 1}, {"id": 2}], max_rows=5, max_bytes=500),
            params={"rows": Param("population"), "max_rows": Param("number"), "max_bytes": Param("number")},
            permissive=lambda batches: bool(batches)),
    Subject("batch_envelope.row_id",
            call=lambda identity: be.row_id("batch-1", identity),
            valid=dict(identity=("graph-a", "subject-1")), params={"identity": Param("parts")},
            golden=[(("graph-a", "subject-1"),
                     "sha256:680d4a02866c70317f61b0fdc7ad236fb8873dbe8c7a84d6992c937296d5d09b"),
                    (("a|b", "c"), "sha256:39618fbd835bd6d9afb2b9427204b4e689882c49ddd6dd3834fa9350206e5fb9"),
                    ((None, "", 1, True, "1"),
                     "sha256:c4e13802dfd2107601a9aa7bde06386a119594a6e0576a59caae38c851d6d639")]),
    Subject("batch_envelope.unpack",
            call=lambda batch: be.unpack(batch), valid=dict(batch={"rows": [{"a": 1}]}),
            params={"batch": Param("population")},
            permissive=lambda records: bool(records)),
    Subject("keyed_random.stream_for",
            call=lambda key: kr.stream_for("run-1", key=key), valid=dict(key="acct-1"),
            params={"key": Param("population")}),
    Subject("keyed_random.uniform",
            call=lambda low, high: kr.uniform("run-1", key="acct-1", purpose="age", low=low, high=high),
            valid=dict(low=0, high=10), params={"low": Param("number"), "high": Param("number")}),
    Subject("keyed_random.choice",
            call=lambda options: kr.choice("run-1", key="acct-1", purpose="colour", options=options),
            valid=dict(options=["red", "green"]), params={"options": Param("population")}),
    Subject("keyed_random.shuffled",
            call=lambda items: kr.shuffled("run-1", key="acct-1", purpose="order", items=items),
            valid=dict(items=[1, 2, 3]), params={"items": Param("population")}),
    Subject("keyed_random.chance",
            call=lambda probability: kr.chance("run-1", key="acct-1", purpose="arm", probability=probability),
            valid=dict(probability=0.5), params={"probability": Param("number")}),
    Subject("keyed_random.provenance",
            call=lambda seed: kr.provenance(seed), valid=dict(seed="run-1"), params={}),
]

load_tests = contract_tests(SUBJECTS, package=rows, exempt={
    "rowset_fingerprint.md5_hex": "one str in, hex out; its output is pinned by the row_digest goldens",
})
