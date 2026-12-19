"""Offline tests for handover_pack.py using project.example.json in temporary folders."""
import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import handover_pack as hp  # noqa: E402

EXAMPLE = json.loads((ROOT / "project.example.json").read_text(encoding="utf-8"))
EXPECTED = {"INDEX.md", "ARCHITECTURE.md", "COMPONENTS.md", "ENVIRONMENTS.md", "RACI.md", "ONCALL.md", "SLOS.md",
            "RISKS.md", "RUNBOOK-web-ui.md", "RUNBOOK-intake-api.md", "RUNBOOK-worker.md", "RUNBOOK-work-queue.md",
            "RUNBOOK-requests-db.md"}


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = hp.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


class ManifestChecks(unittest.TestCase):
    def test_example_is_valid(self):
        errors, warnings = hp.validate_manifest(EXAMPLE)
        self.assertEqual(errors, [])
        self.assertTrue(any("work-queue" in w for w in warnings))

    def test_people_and_structure_rejected(self):
        m = copy.deepcopy(EXAMPLE)
        m["components"][0]["owner_role"] = "Jane Smith"
        m["components"][1]["depends_on"].append("ghost-service")
        m["components"][2]["runbook"][0].pop("not_applicable")
        m["raci"][0]["A"] = ["release-manager", "backend-lead"]
        m["envs"][1]["data_classes"] = ["secret-stuff"]
        m["risks"][0]["impact"] = "huge"
        m["oncall"]["routing"][0]["severity"] = "p0"
        m["oncall"]["escalation"].append("someone@corp.test")
        m["components"].append(copy.deepcopy(m["components"][0]))
        errors, _ = hp.validate_manifest(m)
        text = "\n".join(errors)
        for needle in ("'Jane Smith' is not a role", "'ghost-service' is neither", "missing not_applicable",
                       "exactly one accountable role", "unknown data class", "impact: one of",
                       "severity: one of", "contains an email address", "duplicate name 'web-ui'"):
            self.assertIn(needle, text)

    def test_check_command_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "project.json"
            bad = copy.deepcopy(EXAMPLE)
            del bad["oncall"]
            p.write_text(json.dumps(bad))
            self.assertEqual(run("check", "--manifest", ROOT / "project.example.json")[0], 0)
            self.assertEqual(run("check", "--manifest", p)[0], 1)
            self.assertEqual(run("build", "--manifest", p, "--out", Path(d) / "out")[0], 2)
            self.assertFalse((Path(d) / "out").exists())     # nothing written on a bad manifest
            p.write_text("{not json")
            self.assertEqual(run("check", "--manifest", p)[0], 2)


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.manifest = self.d / "project.json"
        self.manifest.write_text(json.dumps(EXAMPLE, indent=2))
        self.out = self.d / "docs"

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, *extra, date="2026-12-01"):
        return run("build", "--manifest", self.manifest, "--out", self.out, "--date", date, *extra)

    def verify(self, *extra):
        return run("verify", "--manifest", self.manifest, "--out", self.out, "--date", "2026-12-31", *extra)

    def test_full_set_and_content(self):
        self.assertEqual(self.build("--html")[0], 0)
        names = {p.name for p in self.out.iterdir()}
        self.assertEqual(names, EXPECTED | {"HANDOVER.html"})
        arch = (self.out / "ARCHITECTURE.md").read_text()
        self.assertTrue(arch.startswith(hp.MARKER))
        self.assertIn("<!-- last_updated: 2026-12-01 -->", arch)
        self.assertIn("```mermaid", arch)
        self.assertIn("n_intake_api --> n_requests_db", arch)
        self.assertIn("n_worker -.-> n_ext_email_relay", arch)
        order = arch[arch.index("## Dependency order"):]
        self.assertLess(order.index("requests-db"), order.index("intake-api"))
        self.assertLess(order.index("intake-api"), order.index("web-ui"))
        rb = (self.out / "RUNBOOK-worker.md").read_text()
        for needle in ("## 1. Queue depth grows", "**Why it happens:**", "**Check:**", "**Fix:**",
                       "**When this does NOT apply:**", "**Escalation:**"):
            self.assertIn(needle, rb)
        self.assertIn("No runbook entries", (self.out / "RUNBOOK-work-queue.md").read_text())
        env = (self.out / "ENVIRONMENTS.md").read_text()
        self.assertIn("| confidential | **no** | **no** | yes |", env)
        raci = (self.out / "RACI.md").read_text()
        self.assertIn("| Production deploy |", raci)
        self.assertIn("release-manager", raci)
        slos = (self.out / "SLOS.md").read_text()
        self.assertIn("0.5% (216 min / 30d)", slos)
        risks = (self.out / "RISKS.md").read_text()
        self.assertLess(risks.index("R-03"), risks.index("R-01"))   # 2x3 scores above 1x3
        index = (self.out / "INDEX.md").read_text()
        self.assertIn("## Day one", index)
        self.assertIn("## By day 90", index)
        html_text = (self.out / "HANDOVER.html").read_text()
        self.assertIn("<table>", html_text)
        self.assertIn('id="RUNBOOK-intake-api.md"', html_text)
        self.assertEqual(self.verify("--html")[0], 0)

    def test_notes_survive_and_stamp_is_stable(self):
        self.build()
        p = self.out / "ONCALL.md"
        p.write_text(p.read_text().replace(hp.NOTES_PLACEHOLDER, "Pager test every Monday 09:00."))
        code, out, _ = self.build(date="2026-12-15")
        self.assertIn("unchanged ONCALL.md", out)                    # notes alone do not count as drift
        self.assertIn("<!-- last_updated: 2026-12-01 -->", p.read_text())
        m = json.loads(self.manifest.read_text())
        m["oncall"]["hours"] = "24x7 for everything"
        self.manifest.write_text(json.dumps(m))
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("DRIFT differs: ONCALL.md", out)
        self.build(date="2026-12-20")
        text = p.read_text()
        self.assertIn("24x7 for everything", text)
        self.assertIn("Pager test every Monday 09:00.", text)
        self.assertIn("<!-- last_updated: 2026-12-20 -->", text)
        self.assertIn("<!-- last_updated: 2026-12-01 -->", (self.out / "RISKS.md").read_text())
        self.assertEqual(self.verify()[0], 0)

    def test_hand_written_file_is_never_overwritten(self):
        self.out.mkdir(parents=True)
        (self.out / "RACI.md").write_text("# Our RACI\nmaintained by hand\n")
        code, out, _ = self.build()
        self.assertEqual((self.out / "RACI.md").read_text(), "# Our RACI\nmaintained by hand\n")
        self.assertTrue((self.out / "RACI.generated.md").exists())
        self.assertIn("hand-maintained", out)
        self.assertEqual(self.verify()[0], 0)

    def test_removed_component_is_stale_then_pruned(self):
        self.build()
        m = json.loads(self.manifest.read_text())
        m["components"] = [c for c in m["components"] if c["name"] != "web-ui"]
        self.manifest.write_text(json.dumps(m))
        self.build()
        self.assertTrue((self.out / "RUNBOOK-web-ui.md").exists())
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("stale: RUNBOOK-web-ui.md", out)
        code, out, _ = self.build("--prune")
        self.assertFalse((self.out / "RUNBOOK-web-ui.md").exists())
        self.assertEqual(self.verify()[0], 0)

    def test_missing_file_is_drift_and_config_file(self):
        cfg = self.d / "hp.json"
        cfg.write_text(json.dumps({"manifest": str(self.manifest), "out_dir": str(self.out), "html": True,
                                   "adr_index": "../adr/README.md"}))
        self.assertEqual(run("build", "--config", cfg, "--date", "2026-12-01")[0], 0)
        self.assertTrue((self.out / "HANDOVER.html").exists())
        self.assertIn("(../adr/README.md)", (self.out / "INDEX.md").read_text())
        (self.out / "SLOS.md").unlink()
        code, out, _ = run("verify", "--config", cfg)
        self.assertEqual(code, 1)
        self.assertIn("missing: SLOS.md", out)
        cfg.write_text(json.dumps({"manifest": "x", "colour": "red"}))
        self.assertEqual(run("build", "--config", cfg)[0], 2)


if __name__ == "__main__":
    unittest.main()
