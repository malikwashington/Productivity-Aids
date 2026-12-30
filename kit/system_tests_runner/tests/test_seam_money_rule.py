"""Seam: the money rule exists twice, as agent-loop's and llm-eval's `_exact_cost`, and both must read
one reported cost the same way: the same exact Decimal, or both unpriced (None).

The two copies agree on every input class a provider adapter returns today (llm-client returns a float).
The final review of the reliability branch (C1) found four classes on which they disagree, and the audit
round (lanes t7-10 and t9-14) left seven more: each copy reads those as its own module did at 15a6e0f,
except where its inventory keeps a check (llm-eval rows 1-2 of inventory-t7-10.md; agent-loop rows 2-3 of
inventory-t9-14.md). Each is an expected failure below, until the two copies become one module.
"""
import decimal
import importlib.util
import sys
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import resolve  # noqa: E402


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


AL = load(resolve("agent-loop", start=HERE) / "agent_loop.py", "seam_money_agent_loop")
EV = load(resolve("llm-eval", start=HERE) / "llm_eval.py", "seam_money_llm_eval")


class MoneyRuleSeam(unittest.TestCase):
    def assert_agree(self, cost):
        a, e = AL._exact_cost(cost), EV._exact_cost(cost)
        self.assertEqual((a is None, a), (e is None, e), f"agent-loop {self.shown(a)}, llm-eval {self.shown(e)} "
                         f"for {self.shown(cost)}")

    @staticmethod
    def shown(x):
        """repr(x), except for an int past the 4300-digit limit of Python 3.11+, where repr raises ValueError."""
        return f"an int of {x.bit_length()} bits" if isinstance(x, int) and x.bit_length() > 4000 else repr(x)

    def test_the_two_copies_agree_on_every_ordinary_cost(self):
        for cost in (None, 0, 1, 7, 10 ** 6, 0.0, 0.1, 0.1 + 0.2, 1e-9, 2.5, 1e300, "0.1", "", Fraction(1, 10),
                     [0.1]):
            with self.subTest(cost=cost):
                self.assert_agree(cost)

    # Audit round disagreements. Wanted: the two copies agree. Today agent-loop prices each of these as a
    # Decimal (its base summed them as floats; with max_cost_usd set it still treats a NaN or negative cost
    # as unpriced, inventory-t9-14 rows 2-3), and llm-eval reads each as unpriced (inventory-t7-10 rows 1-2:
    # a bool, negative, NaN or infinite cost would hide or invent spend in the run's totals).
    @unittest.expectedFailure
    def test_a_true_cost(self):
        self.assert_agree(True)

    @unittest.expectedFailure
    def test_a_false_cost(self):
        self.assert_agree(False)

    @unittest.expectedFailure
    def test_a_nan_cost(self):
        self.assert_agree(float("nan"))

    @unittest.expectedFailure
    def test_an_infinite_cost(self):
        self.assert_agree(float("inf"))

    @unittest.expectedFailure
    def test_a_negative_infinite_cost(self):
        self.assert_agree(float("-inf"))

    @unittest.expectedFailure
    def test_a_negative_int_cost(self):
        self.assert_agree(-1)

    @unittest.expectedFailure
    def test_a_negative_float_cost(self):
        self.assert_agree(-0.5)

    @unittest.expectedFailure
    def test_a_decimal_cost(self):
        """Disagreement (C1): agent-loop reads a Decimal as unpriced (an error stop when a cost limit is
        set); llm-eval prices it."""
        self.assert_agree(decimal.Decimal("0.1"))

    @unittest.expectedFailure
    def test_an_int_cost_of_401_digits(self):
        """Disagreement (C1): agent-loop prices 10**400 exactly; llm-eval holds it beyond range."""
        self.assert_agree(10 ** 400)

    @unittest.expectedFailure
    def test_an_int_cost_of_5001_digits(self):
        """Disagreement (C1): agent-loop prices 10**5000 exactly; llm-eval holds it beyond range."""
        self.assert_agree(10 ** 5000)

    @unittest.expectedFailure
    def test_a_decimal_cost_beyond_float_range(self):
        """Disagreement (C1): agent-loop reads Decimal('1E+500') as unpriced; llm-eval as beyond range."""
        self.assert_agree(decimal.Decimal("1E+500"))


if __name__ == "__main__":
    unittest.main()
