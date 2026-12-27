"""Offline tests for param_template.py."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(ROOT))
import param_template  # noqa: E402

TEMPLATE = (
    "SELECT * FROM g\n"
    "WHERE ( :p_region IS NULL OR g.region = :p_region )\n"
    "  AND ( :p_region_code IS NULL OR g.region_code = :p_region_code OR g.region = :p_region_code )\n"
)
# the shorter name appears inside the longer one within a single group
NESTED = "SELECT 1 WHERE ( :p_region IS NULL OR g.a = :p_region AND g.b = :p_region_code )\n"


class ParamTemplateTests(unittest.TestCase):
    def test_prefix_placeholder_not_replaced_inside_longer_one(self):
        out = param_template.render(NESTED, {"p_region": "EU"}, mode="literal")
        self.assertIn("g.a = 'EU'", out.sql)
        self.assertIn(":p_region_code", out.sql)
        self.assertNotIn("'EU'_code", out.sql)

    def test_prefix_placeholder_bind_mode_keeps_markers(self):
        out = param_template.render(NESTED, {"p_region": "EU"})
        self.assertIn(":p_region_code", out.sql)
        self.assertIn("g.a = :p_region ", out.sql)
        self.assertEqual(out.bound, {"p_region": "EU"})

    def test_placeholder_before_punctuation_and_end_still_replaced(self):
        out = param_template.render("SELECT 1 WHERE ( :p_x IS NULL OR f(g.x, :p_x) = :p_x)\n",
                                    {"p_x": "a"}, mode="literal")
        self.assertIn("f(g.x, 'a') = 'a'", out.sql)
        self.assertNotIn(":p_x", out.sql)

    def test_full_template_both_given(self):
        out = param_template.render(TEMPLATE, {"p_region": "EU", "p_region_code": "E1"}, mode="literal")
        self.assertIn("g.region = 'EU'", out.sql)
        self.assertIn("g.region_code = 'E1' OR g.region = 'E1'", out.sql)

    def test_dates_and_timestamps_read_alike_on_every_python(self):
        """I1(b): 3.11+ fromisoformat also reads 20270101, week dates and more; 3.9 does not."""
        self.assertEqual(param_template.literal("2027-01-01", "DATE"), "DATE '2027-01-01'")
        self.assertEqual(param_template.literal("2027-01-01T10:30:00Z", "TIMESTAMP"),
                         "TIMESTAMP '2027-01-01 10:30:00+00:00'")
        for odd, kind in (("20270101", "DATE"), ("2027-W01-1", "DATE"), ("20270101T103000", "TIMESTAMP"),
                          ("2027-01-01T10:30:00.1", "TIMESTAMP"), ("2027-01-01T10:30+0100", "TIMESTAMP")):
            with self.assertRaises(param_template.TemplateError, msg=odd):
                param_template.literal(odd, kind)

    def test_help_and_example_run(self):
        # this module ships no example config; --help only
        p = subprocess.run([sys.executable, "-B", str(ROOT / "param_template.py"), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()
