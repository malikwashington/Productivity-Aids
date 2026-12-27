import unittest

import _libpath  # noqa: F401
from ground_rules import canonical
from ground_rules.errors import EmptyInput, InputError, LoneString, Unsatisfied
from content_pins.descriptor_identity import (
    ARTIFACT_ABSENT,
    DESCRIPTOR_DIFFERS,
    FETCH_FAILED,
    MASK,
    SECRET_ABSENT,
    SECRET_DIFFERS,
    EQUAL,
    VERDICT_OF,
    compare,
    digest,
    require_identical,
)

LOCAL = {
    "image": "registry.example.com/app:1.2.3",
    "replicas": 3,
    "artifacts": ["chart.tgz", "values.yaml"],
    "token_ref": "vault://path/a",
}

PRESENT = frozenset({"chart.tgz", "values.yaml"})


def artifacts_present(path):
    return path in PRESENT


class AFailedFetchIsFatal(unittest.TestCase):
    def test_an_unfetched_remote_is_not_a_clean_comparison(self):
        # The defining property: "no differences found" and "nothing was
        # compared" must not share a verdict.
        report = compare(
            LOCAL, None, reference="tag:v1.2.3", artifacts_present=artifacts_present
        )
        self.assertFalse(report.ok)
        self.assertEqual(report.defects[0].kind, FETCH_FAILED)
        self.assertIn("which is not a pass", report.defects[0].detail)
        self.assertIsNone(report.remote_digest)

    def test_an_empty_remote_document_is_not_the_same_as_an_unfetched_one(self):
        report = compare(
            LOCAL, {}, reference="tag:v1.2.3", artifacts_present=artifacts_present
        )
        self.assertEqual(report.of_kind(FETCH_FAILED), ())
        self.assertTrue(report.of_kind(DESCRIPTOR_DIFFERS))


class ByteIdentity(unittest.TestCase):
    def test_identical_copies_pass(self):
        report = compare(
            LOCAL, dict(LOCAL), reference="tag:v1.2.3", artifacts_present=artifacts_present
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.local_digest, report.remote_digest)

    def test_a_differing_field_reports_both_digests(self):
        remote = dict(LOCAL, replicas=5)
        report = compare(
            LOCAL, remote, reference="tag:v1.2.3", artifacts_present=artifacts_present
        )
        defect = report.of_kind(DESCRIPTOR_DIFFERS)[0]
        self.assertEqual(defect.subject, "replicas")
        # S3: the key and both digests, never the values.
        self.assertIn(canonical.digest(3), defect.detail)
        self.assertIn(canonical.digest(5), defect.detail)

    def test_a_field_present_on_one_side_only_is_reported(self):
        remote = dict(LOCAL)
        del remote["replicas"]
        report = compare(
            LOCAL, remote, reference="tag:v1.2.3", artifacts_present=artifacts_present
        )
        self.assertIn("local copy only", report.of_kind(DESCRIPTOR_DIFFERS)[0].detail)


class ArtifactsResolveOnTheReference(unittest.TestCase):
    def test_an_artifact_absent_on_the_reference_is_a_defect(self):
        remote = dict(LOCAL, artifacts=["chart.tgz", "added-later.yaml"])
        report = compare(
            LOCAL, remote, reference="tag:v1.2.3", artifacts_present=artifacts_present
        )
        defect = report.of_kind(ARTIFACT_ABSENT)[0]
        self.assertEqual(defect.subject, "added-later.yaml")
        self.assertIn("newest revision would pass", defect.detail)

    def test_the_artifact_count_is_reported(self):
        report = compare(
            LOCAL, dict(LOCAL), reference="tag:v1.2.3", artifacts_present=artifacts_present
        )
        self.assertEqual(report.artifacts_checked, 2)

    def test_a_single_string_artifact_is_handled(self):
        local = {"artifacts": "chart.tgz"}
        report = compare(
            local, dict(local), reference="r", artifacts_present=artifacts_present
        )
        self.assertEqual(report.artifacts_checked, 1)

    def test_the_artifact_keys_are_configurable(self):
        local = {"bundles": ["chart.tgz"]}
        report = compare(
            local,
            dict(local),
            reference="r",
            artifacts_present=artifacts_present,
            artifact_keys=("bundles",),
        )
        self.assertEqual(report.artifacts_checked, 1)

    def test_a_reference_is_required(self):
        with self.assertRaises(InputError) as caught:
            compare(LOCAL, dict(LOCAL), reference="", artifacts_present=artifacts_present)
        self.assertIn("whatever is newest", str(caught.exception))


class SecretsAreComparedNotPrinted(unittest.TestCase):
    def test_a_changed_secret_reference_is_reported_without_its_value(self):
        remote = dict(LOCAL, token_ref="vault://path/b")
        report = compare(
            LOCAL,
            remote,
            reference="tag:v1.2.3",
            artifacts_present=artifacts_present,
            secret_keys=("token_ref",),
        )
        defect = report.of_kind(SECRET_DIFFERS)[0]
        self.assertEqual(defect.subject, "token_ref")
        self.assertNotIn("vault://path/a", defect.detail)
        self.assertNotIn("vault://path/b", defect.detail)

    def test_a_secret_present_on_one_side_only_is_its_own_class(self):
        remote = dict(LOCAL)
        del remote["token_ref"]
        report = compare(
            LOCAL,
            remote,
            reference="r",
            artifacts_present=artifacts_present,
            secret_keys=("token_ref",),
        )
        self.assertEqual(report.of_kind(SECRET_ABSENT)[0].subject, "token_ref")

    def test_the_digest_masks_secret_values(self):
        one = digest({"token": "a"}, secret_keys=("token",))
        two = digest({"token": "b"}, secret_keys=("token",))
        self.assertEqual(one, two)
        self.assertEqual(digest({"token": MASK}), one)

    def test_the_digest_still_distinguishes_non_secret_fields(self):
        self.assertNotEqual(
            digest({"token": "a", "n": 1}, secret_keys=("token",)),
            digest({"token": "a", "n": 2}, secret_keys=("token",)),
        )

    def test_the_digest_is_independent_of_key_order(self):
        self.assertEqual(digest({"a": 1, "b": 2}), digest({"b": 2, "a": 1}))


class RequireIdentical(unittest.TestCase):
    def test_raises_naming_the_reference_and_both_digests(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_identical(
                LOCAL,
                dict(LOCAL, replicas=5),
                reference="tag:v1.2.3",
                artifacts_present=artifacts_present,
            )
        message = str(caught.exception)
        self.assertIn("tag:v1.2.3", message)
        self.assertIn("replicas", message)

    def test_says_unfetched_rather_than_printing_a_missing_digest(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_identical(
                LOCAL, None, reference="r", artifacts_present=artifacts_present
            )
        self.assertIn("unfetched", str(caught.exception))

    def test_an_identical_descriptor_does_not_raise(self):
        require_identical(
            LOCAL, dict(LOCAL), reference="r", artifacts_present=artifacts_present
        )


class Hardening(unittest.TestCase):
    def test_s3_a_changed_value_is_never_printed_even_when_not_declared_secret(self):
        remote = dict(LOCAL, image="registry.example.com/app:hunter2")
        report = compare(LOCAL, remote, reference="r", artifacts_present=artifacts_present)
        defect = report.of_kind(DESCRIPTOR_DIFFERS)[0]
        self.assertNotIn("hunter2", defect.detail)
        self.assertNotIn("1.2.3", defect.detail)

    def test_s3_require_identical_does_not_print_the_values_either(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_identical(LOCAL, dict(LOCAL, image="app:hunter2"), reference="r",
                              artifacts_present=artifacts_present)
        self.assertNotIn("hunter2", str(caught.exception))

    def test_the_verdicts_of_each_defect_kind(self):
        report = compare(LOCAL, None, reference="r", artifacts_present=artifacts_present)
        self.assertEqual(report.verdict, "unreadable")
        same = compare(LOCAL, dict(LOCAL), reference="r", artifacts_present=artifacts_present)
        self.assertEqual((same.verdict, VERDICT_OF[EQUAL]), ("pass", "pass"))
        differing = compare(LOCAL, dict(LOCAL, replicas=9), reference="r", artifacts_present=artifacts_present)
        self.assertEqual(differing.verdict, "fail")

    def test_an_unfetched_remote_raises_unreadable(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_identical(LOCAL, None, reference="r", artifacts_present=artifacts_present)
        self.assertEqual(caught.exception.verdict, "unreadable")

    def test_an_empty_local_descriptor_is_refused(self):
        with self.assertRaises(EmptyInput):
            compare({}, {}, reference="r", artifacts_present=artifacts_present)

    def test_a_non_mapping_remote_is_an_input_error(self):
        with self.assertRaises(InputError):
            compare(LOCAL, ["not", "a", "mapping"], reference="r", artifacts_present=artifacts_present)

    def test_a_bare_string_of_secret_keys_is_refused(self):
        with self.assertRaises(LoneString):
            digest({"token": "a"}, secret_keys="token")

    def test_the_digest_does_not_follow_set_order(self):
        self.assertEqual(digest({"s": {"a", "b"}}), digest({"s": ["a", "b"]}))


if __name__ == "__main__":
    unittest.main()
