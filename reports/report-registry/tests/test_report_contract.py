"""Offline tests for report_contract.py."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(ROOT))
import report_contract  # noqa: E402

EXAMPLE = ROOT / "reports.example.json"


def run(*argv):
    p = subprocess.run([sys.executable, "-B", str(ROOT / "report_contract.py"), *map(str, argv)],
                       capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


class ReportContractTests(unittest.TestCase):
    def test_duplicate_columns_refused(self):
        code, out, err = run("check", "--registry", EXAMPLE, "RPT-001",
                             "--columns", "order_number,order_number")
        self.assertEqual(code, 2)
        self.assertIn("duplicate column: order_number", out + err)
        self.assertNotIn("ad hoc", out + err)
        self.assertNotIn("OK ", out)

    def test_duplicate_columns_refused_in_library(self):
        report = report_contract.load(EXAMPLE).get("RPT-001")
        with self.assertRaises(report_contract.ContractError) as ctx:
            report.resolve(columns=["order_status", "order_status"])
        self.assertIn("duplicate column: order_status", str(ctx.exception))

    def test_distinct_columns_still_labelled_ad_hoc(self):
        code, out, _ = run("check", "--registry", EXAMPLE, "RPT-001", "--columns", "order_number")
        self.assertEqual(code, 0)
        self.assertIn("ad hoc: variant of RPT-001", out)

    def test_help_and_example_run(self):
        code, _, _ = run("--help")
        self.assertEqual(code, 0)
        code, _, _ = run("validate", "--registry", EXAMPLE)
        self.assertNotEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
