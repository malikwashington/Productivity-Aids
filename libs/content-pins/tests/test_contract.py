"""The shared contract suite (P1 to P11 and the exception bases) over every public function of content-pins."""
import os
import sys

import _libpath  # noqa: F401

# The P6 subprocess imports this module as `tests.<name>` from this lib, so this lib's folder must come
# before ground-rules on the path it inherits: both folders hold a `tests` package.
_LIB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _LIB in sys.path:
    sys.path.remove(_LIB)
sys.path.insert(0, _LIB)
import content_pins
from content_pins import approval as ap
from content_pins import chain_verify as cv
from content_pins import config_cache_key as ck
from content_pins import descriptor_identity as di
from content_pins import intent_pin as ip
from content_pins import version_lock as vl
from ground_rules.contract import Param, Subject, contract_tests
from ground_rules.verdict import PASS

PLAN = {"amount": 100, "scope": "eu"}
SET_SAMPLE = {"tags": {"pear", "fig", "apple", "kiwi"}, "n": 1}
CONTRACT = {"query": "monthly", "account": "123", "threshold": 30}
LOCAL = {"image": "app:1", "replicas": 3, "artifacts": ["chart.tgz"], "token_ref": "vault://a"}
INTENT = {"endpoint": "<endpoint>", "retries": 3, "hosts": ["<host>"]}
DEPLOYED = {"endpoint": "https://x/v1", "retries": 5, "hosts": ["one.example.com"]}
MARK = ap.Mark(ap.digest_of(PLAN, scope="prod"), by="reviewer", at="2026-12-01", scope="prod")
LOCK = {"a": "sha256:1", "b": "sha256:2"}


def _chain_digest(index, payload_digest, previous_digest):
    return "%d|%s|%s" % (index, payload_digest, previous_digest or "")


def _build(count):
    records = []
    for index in range(count):
        records.append(cv.link(records, "p%d" % index, digest_of=_chain_digest))
    return records


CHAIN = _build(3)


def _in_stock(path):
    return path in ("chart.tgz",)


SUBJECTS = [
    # approval
    Subject("approval.digest_of", call=lambda item, scope: ap.digest_of(item, scope=scope),
            valid=dict(item=PLAN, scope="prod"),
            params={"item": Param("parts"), "scope": Param("population")},
            golden=[(PLAN, "sha256:8c1c8a0a37b8ab7cf96440919c474043ad292538b5ca487a6e1f11aa92b48fd0"),
                    ({"set": {"pear", "fig", "apple"}, "n": 1},
                     "sha256:00d526bf080628b2a1c4f42017af275f84e8b083cdce6910742bed070af00d9a")]),
    Subject("approval.state_of", call=lambda scope: ap.state_of(MARK, PLAN, scope=scope),
            valid=dict(scope="prod"), params={"scope": Param("population")},
            judge=lambda state: state.verdict),
    # config_cache_key
    Subject("config_cache_key.key", call=lambda contract: ck.key(contract),
            valid=dict(contract=CONTRACT), params={"contract": Param("population")}),
    Subject("config_cache_key.key", call=lambda length: ck.key(CONTRACT, length=length),
            valid=dict(length=16), params={"length": Param("number")}),
    Subject("config_cache_key.key", call=lambda contract: ck.key(contract),
            valid=dict(contract={"query": "monthly", "threshold": 30}), params={"contract": Param("parts")},
            # {"a": 1.0}: the old v3 config_cache_key (658508a) kept the float, and so does X1.
            golden=[({"a": 1}, "c22fea5d7428e5cf47ef6354c97c9223"),
                    ({"a": 1.0}, "9d10a8c067aedbf750ae6d89cc36c1ab"),
                    ({"set": {"pear", "fig", "apple"}, "n": 1}, "f53b5751471d8eb086582f993b9c0320")]),
    Subject("config_cache_key.explain", call=lambda contract: ck.explain(contract, identifying=["account"]),
            valid=dict(contract=CONTRACT), params={"contract": Param("population")}),
    Subject("config_cache_key.differs", call=lambda left: ck.differs(left, CONTRACT),
            valid=dict(left=CONTRACT), params={"left": Param("population")},
            judge=lambda changed: PASS if not changed else "fail"),
    # descriptor_identity
    Subject("descriptor_identity.compare",
            call=lambda local, remote, reference: di.compare(local, remote, reference=reference,
                                                            artifacts_present=_in_stock),
            valid=dict(local=LOCAL, remote=dict(LOCAL), reference="tag:v1"),
            params={"local": Param("population"), "remote": Param("population"),
                    "reference": Param("population")},
            judge=lambda report: report.verdict),
    Subject("descriptor_identity.require_identical",
            call=lambda local, remote, reference: di.require_identical(local, remote, reference=reference,
                                                                       artifacts_present=_in_stock),
            valid=dict(local=LOCAL, remote=dict(LOCAL), reference="tag:v1"),
            params={"local": Param("population"), "remote": Param("population"),
                    "reference": Param("population")},
            judge=lambda report: report.verdict),
    Subject("descriptor_identity.digest", call=lambda document: di.digest(document, secret_keys=["token"]),
            valid=dict(document={"token": "a", "n": 1}), params={"document": Param("parts")},
            # n=1.0: the old v3 descriptor_identity (658508a) kept the float, and so does X1.
            golden=[({"token": "a", "n": 1},
                     "sha256:6b1b008213d7a3dff961b62efc1f5a8a2181281633d3cefaf11c43157c092549"),
                    ({"token": "a", "n": 1.0},
                     "sha256:0faaf38a521ad35dc831abc55cb0cf61b1c23a058c1312a719d42a584ecd8cc2"),
                    ({"n": 1, "s": {"x", "y"}},
                     "sha256:85534c2628edd4e5e8c31376dfee9806008c2872ada1978e672f92ef074d2e25")]),
    # intent_pin
    Subject("intent_pin.shape", call=lambda value: ip.shape(value), valid=dict(value=INTENT), params={}),
    Subject("intent_pin.shape_hash", call=lambda value: ip.shape_hash(value), valid=dict(value=INTENT),
            params={}),
    Subject("intent_pin.differences", call=lambda left, right: ip.differences(left, right),
            valid=dict(left=INTENT, right=DEPLOYED),
            params={"left": Param("population"), "right": Param("population")},
            judge=lambda found: PASS if not found else "fail"),
    Subject("intent_pin.assert_same_shape", call=lambda left, right: ip.assert_same_shape(left, right),
            valid=dict(left=INTENT, right=DEPLOYED),
            params={"left": Param("population"), "right": Param("population")},
            judge=lambda _result: PASS),
    # version_lock
    Subject("version_lock.check", call=lambda current: vl.check(current, LOCK), valid=dict(current=dict(LOCK)),
            params={"current": Param("population")}, judge=lambda report: report.verdict),
    Subject("version_lock.check", call=lambda current: vl.check(current, {}), valid=dict(current=dict(LOCK)),
            params={"current": Param("population")}, judge=lambda report: report.verdict),
    Subject("version_lock.assert_locked", call=lambda current: vl.assert_locked(current, LOCK),
            valid=dict(current=dict(LOCK)), params={"current": Param("population")},
            judge=lambda report: report.verdict),
    # chain_verify
    Subject("chain_verify.verify",
            call=lambda records, from_checkpoint: cv.verify(records, digest_of=_chain_digest,
                                                            from_checkpoint=from_checkpoint),
            valid=dict(records=CHAIN, from_checkpoint=1),
            params={"records": Param("population"), "from_checkpoint": Param("number")},
            judge=lambda report: report.verdict),
    Subject("chain_verify.link",
            call=lambda from_checkpoint: cv.link(CHAIN, "p3", digest_of=_chain_digest,
                                                 from_checkpoint=from_checkpoint),
            valid=dict(from_checkpoint=1), params={"from_checkpoint": Param("number")}),
    Subject("chain_verify.seal",
            call=lambda records, from_checkpoint: cv.seal(records, sealer="auditor", writer="pipeline",
                                                          digest_of=_chain_digest,
                                                          from_checkpoint=from_checkpoint),
            valid=dict(records=CHAIN, from_checkpoint=1),
            params={"records": Param("population"), "from_checkpoint": Param("number")}),
]

load_tests = contract_tests(SUBJECTS, package=content_pins, exempt={
    "approval.unresolved": "lists the names whose approval does not hold; no states gives no names, "
                           "and each State it reads came from state_of, which is registered",
    "intent_pin.path_key": "builds a shape key from steps; the empty path is the root, a valid key",
    "version_lock.lock_entries": "builds a lock from items; no items builds an empty lock, which "
                                 "check judges INCONCLUSIVE as the current side",
    "version_lock.updated": "returns the lock plus additions after check has judged the same inputs; "
                            "check and assert_locked, which are registered, carry the empty-current verdict",
})
