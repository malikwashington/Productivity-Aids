"""column_actions.manifest: the one redaction-manifest writer, with the fields segregation-check reads."""
import json
import tempfile
import unittest
from pathlib import Path

import _libpath  # noqa: F401
from column_actions import manifest
from column_actions.actions import ActionError


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name) / "manifest.json"

    def write(self, **kw):
        args = dict(tool="t", version="1", destination="dev_copy", policy=("v1", "sha256:ab"), inputs=[],
                    outputs=[{"path": "o.csv", "sha256": "00"}], counts={}, key_fingerprint=None,
                    flow={"source_env": "prod", "target_env": "dev"}, now="2026-12-25T00:00:00Z")
        args.update(kw)
        return manifest.write_manifest(self.p, **args)

    def test_manifest_has_segregation_fields(self):
        p = self.p
        m = manifest.write_manifest(p, tool="t", version="1", destination="dev_copy", policy=("v1", "sha256:ab"),
                                    inputs=[], outputs=[{"path": "o.csv", "sha256": "00"}], counts={},
                                    key_fingerprint=None, flow={"source_env": "prod", "target_env": "dev"}, now="2026-12-25T00:00:00Z")
        self.assertEqual((m["kind"], m["flow"]["target_env"], m["outputs"][0]["sha256"]), ("redaction-manifest", "dev", "00"))

    def test_file_is_the_returned_dict(self):
        m = self.write(counts={"b:hmac": 2, "a:null": 1}, key_fingerprint="25d1d4867915", extra={"gaps": []})
        text = self.p.read_text(encoding="utf-8")
        self.assertTrue(text.endswith("}\n"))
        self.assertEqual(json.loads(text), m)
        self.assertEqual(list(m), ["kind", "tool", "version", "created_at", "destination", "policy",
                                   "key_fingerprint", "inputs", "outputs", "counts", "flow", "gaps"])
        self.assertEqual(list(m["counts"]), ["a:null", "b:hmac"])
        self.assertEqual(m["policy"], {"version": "v1", "sha256": "sha256:ab"})
        self.assertEqual(m["created_at"], "2026-12-25T00:00:00Z")

    def test_missing_flow_side_is_written_as_null(self):
        self.assertEqual(self.write(flow={})["flow"], {"source_env": None, "target_env": None})

    def test_output_without_sha256_raises(self):
        with self.assertRaisesRegex(ActionError, "outputs\\[0\\] has no sha256"):
            self.write(outputs=[{"path": "o.csv"}])
        self.assertFalse(self.p.exists())

    def test_no_outputs_raises(self):
        with self.assertRaisesRegex(ActionError, "no outputs"):
            self.write(outputs=[])
        self.assertFalse(self.p.exists())

    def test_extra_cannot_overwrite_a_core_field(self):
        with self.assertRaisesRegex(ActionError, "extra may not set flow, kind"):
            self.write(extra={"kind": "other", "flow": None})


if __name__ == "__main__":
    unittest.main()
