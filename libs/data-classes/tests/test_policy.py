"""data_classes.policy: parsing, validation, the hash and rules_for."""
import copy
import json
import unittest
from pathlib import Path

import _libpath  # noqa: F401
from column_actions import resolve
from data_classes import policy

EXAMPLE = Path(__file__).resolve().parent.parent / "data-classes.example.json"


def doc():
    return {"version": "2026-12-25.1", "classes": {"person_identifier": {
        "severity": "high",
        "decision": {"by": "dpo", "justification": "names and emails identify a person", "covers": ["all clients"]},
        "rules": {"dev_copy": {"action": "hmac"}, "release": "drop", "message": {"action": "redact"}}}}}


class TestPolicy(unittest.TestCase):
    def test_validate_decision_is_public_and_strict(self):
        self.assertIn("validate_decision", policy.__all__)
        ok = {"by": "dpo", "justification": "names and emails identify a person", "covers": ["x"]}
        self.assertEqual(policy.validate_decision("c", ok), ok)
        with self.assertRaisesRegex(policy.PolicyError, "justification"):
            policy.validate_decision("c", {"by": "dpo"})

    def test_example_loads(self):
        p = policy.load_policy(EXAMPLE)
        self.assertEqual(sorted(p.classes), ["credential", "financial", "person_identifier"])
        self.assertEqual(p.classes["person_identifier"].rules["release"], {"action": "drop"})

    def test_missing_destination_rule_is_none(self):
        p = policy.parse_policy(doc())
        self.assertIsNone(p.classes["person_identifier"].rules["llm"])
        self.assertEqual(policy.rules_for(p, ["person_identifier"], "llm"), {"person_identifier": None})

    def test_decision_needs_by_justification_covers(self):
        for key in ("by", "justification", "covers"):
            d = doc()
            del d["classes"]["person_identifier"]["decision"][key]
            with self.assertRaises(policy.PolicyError, msg=key):
                policy.parse_policy(d)
        d = doc()
        d["classes"]["person_identifier"]["decision"]["covers"] = []
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(d)
        d = doc()
        d["classes"]["person_identifier"]["decision"]["by"] = "  "
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(d)

    def test_short_justification_refused(self):
        d = doc()
        d["classes"]["person_identifier"]["decision"]["justification"] = "x" * 19
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(d)
        d["classes"]["person_identifier"]["decision"]["justification"] = "x" * 20
        policy.parse_policy(d)

    def test_unknown_destination_refused(self):
        d = doc()
        d["classes"]["person_identifier"]["rules"]["warehouse"] = "drop"
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(d)

    def test_blank_or_missing_version_refused(self):
        for v in (None, "", "  "):
            d = doc()
            d["version"] = v
            with self.assertRaises(policy.PolicyError):
                policy.parse_policy(d)
        d = doc()
        del d["version"]
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(d)

    def test_unknown_severity_refused(self):
        d = doc()
        d["classes"]["person_identifier"]["severity"] = "critical"
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(d)

    def test_bad_rule_refused(self):
        d = doc()
        d["classes"]["person_identifier"]["rules"]["release"] = {"action": "shred"}
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(d)

    def test_hash_ignores_key_order(self):
        a = doc()
        b = json.loads(json.dumps(a, sort_keys=True))
        b["classes"]["person_identifier"]["rules"] = dict(reversed(list(b["classes"]["person_identifier"]["rules"].items())))
        self.assertNotEqual(json.dumps(a), json.dumps(b))
        self.assertEqual(policy.parse_policy(a).sha256, policy.parse_policy(b).sha256)

    def test_hash_changes_with_a_rule(self):
        a, b = doc(), copy.deepcopy(doc())
        b["classes"]["person_identifier"]["rules"]["release"] = "null"
        self.assertNotEqual(policy.parse_policy(a).sha256, policy.parse_policy(b).sha256)

    def test_hash_golden(self):
        d = {"version": "v1", "classes": {"é": {"severity": "low"}}}
        self.assertEqual(policy._hash(d),
                         "sha256:6fd51cc608e2157a7f1b6e94ac18aa9dd870f91f797454cb2f93ac3ecd448733")

    def test_unknown_class_in_rules_for_refused(self):
        p = policy.parse_policy(doc())
        with self.assertRaises(policy.PolicyError):
            policy.rules_for(p, ["person_identifier", "nope"], "release")
        with self.assertRaises(policy.PolicyError):
            policy.rules_for(p, ["person_identifier"], "warehouse")

    def test_unmapped_class_reaches_resolve_as_none_and_drops(self):
        p = policy.parse_policy(doc())
        r = resolve.resolve(policy.rules_for(p, ["person_identifier"], "llm"), destination="llm")
        self.assertEqual((r.action["action"], r.gaps), ("drop", ("person_identifier",)))

    def test_known_rule_resolves(self):
        p = policy.parse_policy(doc())
        r = resolve.resolve(policy.rules_for(p, ["person_identifier"], "release"), destination="release")
        self.assertEqual((r.action["action"], r.gaps), ("drop", ()))

    def test_unknown_class_never_resolves_to_keep(self):
        # resolve({}) keeps, so a caller that filtered an unknown class out would fail open.
        p = policy.parse_policy(doc())
        with self.assertRaises(policy.PolicyError):
            policy.rules_for(p, ["nope"], "release")
        r = resolve.resolve({"nope": None}, destination="release")
        self.assertEqual((r.action["action"], r.gaps), ("drop", ("nope",)))


if __name__ == "__main__":
    unittest.main()
