import json
import os
import random
import tempfile
import unittest
from fractions import Fraction

from llmkit import pricing

PRICE = {"input": "1.00", "cached_input": "0.10", "output": "5.00",
         "source": "https://example.com/pricing", "read": "2026-01-31"}


def reference_cost(total, cached, output, price):
    # Exact rational arithmetic, rounded half-even to whole micro-dollars.
    rates = [Fraction(price[f]) for f in pricing.RATE_FIELDS]
    micro = round((total - cached) * rates[0] + cached * rates[1] + output * rates[2])
    return f"{micro // 10**6}.{micro % 10**6:06d}"


class ValidateTest(unittest.TestCase):
    def test_good_entry(self):
        self.assertEqual(pricing.validate_price(PRICE), [])

    def test_bad_rates(self):
        for bad in ("-1", "NaN", "Infinity", "1e3", "1_0", " 1.0", "", "1.", ".5", 0.1, None):
            errors = pricing.validate_price(dict(PRICE, output=bad))
            self.assertEqual(len(errors), 1, bad)
            self.assertIn("output", errors[0])

    def test_source_and_read_required(self):
        for field, bad in (("source", None), ("source", "pricing page"),
                           ("read", None), ("read", "31/01/2026"), ("read", "2026-02-30")):
            errors = pricing.validate_price(dict(PRICE, **{field: bad}))
            self.assertEqual(len(errors), 1, (field, bad))
            self.assertTrue(errors[0].startswith(field))
        no_source = {k: v for k, v in PRICE.items() if k != "source"}
        self.assertTrue(pricing.validate_price(no_source))

    def test_table_names_the_model(self):
        errors = pricing.validate_table({"m": dict(PRICE, input="x"), "_note": "skip me"})
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("m: input"))
        self.assertTrue(pricing.validate_table([PRICE]))


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, obj):
        path = os.path.join(self.dir, "prices.json")
        with open(path, "w") as fh:
            fh.write(obj if isinstance(obj, str) else json.dumps(obj))
        return path

    def test_example_file_loads_and_drops_comments(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        table = pricing.load_prices(os.path.join(here, "prices.example.json"))
        self.assertTrue(table)
        self.assertTrue(all(model.startswith("example-") for model in table))

    def test_bad_table_raises_with_every_error(self):
        path = self.write({"a": dict(PRICE, input="1,00"), "b": dict(PRICE, read="")})
        with self.assertRaises(ValueError) as ctx:
            pricing.load_prices(path)
        self.assertIn("a: input", str(ctx.exception))
        self.assertIn("b: read", str(ctx.exception))

    def test_not_json(self):
        with self.assertRaisesRegex(ValueError, "not valid JSON"):
            pricing.load_prices(self.write("{"))

    def test_price_for(self):
        table = {"m": PRICE}
        self.assertIs(pricing.price_for(table, "m"), PRICE)
        self.assertIsNone(pricing.price_for(table, "other"))
        self.assertIs(pricing.price_for(PRICE, "anything"), PRICE)


class CostTest(unittest.TestCase):
    def test_responses_shape(self):
        usage = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 200},
                 "output_tokens": 500, "output_tokens_details": {"reasoning_tokens": 300}}
        # 800 * 1.00 + 200 * 0.10 + 500 * 5.00 = 3320 micro-dollars; reasoning is
        # already inside output_tokens.
        self.assertEqual(pricing.cost(usage, PRICE), "0.003320")

    def test_normalized_shape_matches(self):
        usage = {"prompt": 1000, "completion": 500, "cache_hit": 200, "cache_miss": 800}
        self.assertEqual(pricing.cost(usage, PRICE), "0.003320")
        derived = {"prompt": None, "completion": 500, "cache_hit": 200, "cache_miss": 800}
        self.assertEqual(pricing.cost(derived, PRICE), "0.003320")

    def test_unreported_cache_is_billed_as_uncached(self):
        self.assertEqual(pricing.cost({"prompt": 1000, "completion": 0, "cache_hit": None,
                                       "cache_miss": None}, PRICE), "0.001000")
        self.assertEqual(pricing.cost({"input_tokens": 1000, "output_tokens": 0}, PRICE),
                         "0.001000")

    def test_cached_above_input_is_capped(self):
        usage = {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 500},
                 "output_tokens": 0}
        self.assertEqual(pricing.cost(usage, PRICE), "0.000010")

    def test_missing_counts_give_none(self):
        for usage in (None, {}, {"input_tokens": 10}, {"output_tokens": 10},
                      {"input_tokens": True, "output_tokens": 1},
                      {"input_tokens": -1, "output_tokens": 1},
                      {"prompt": 10, "completion": None},
                      {"prompt_tokens": 10, "completion_tokens": 5}):
            self.assertIsNone(pricing.cost(usage, PRICE), usage)

    def test_bad_price_raises(self):
        with self.assertRaises(ValueError):
            pricing.cost({"input_tokens": 1, "output_tokens": 1}, dict(PRICE, input="0.1x"))

    def test_rounds_half_even_to_the_micro_dollar(self):
        price = dict(PRICE, input="0.5", cached_input="0", output="0")
        self.assertEqual(pricing.cost({"input_tokens": 1, "output_tokens": 0}, price),
                         "0.000000")
        self.assertEqual(pricing.cost({"input_tokens": 3, "output_tokens": 0}, price),
                         "0.000002")

    def test_zero(self):
        self.assertEqual(pricing.cost({"input_tokens": 0, "output_tokens": 0}, PRICE),
                         "0.000000")

    def test_exact_across_scales_and_large_counts(self):
        # Mixed scales are where a default 28-digit context would round before the sum.
        rng = random.Random(7)
        rates = ["0", "0.000000001", "0.15", "3", "12.345678901234", "999999", "0.0000005"]
        for _ in range(500):
            price = dict(PRICE, **{f: rng.choice(rates) for f in pricing.RATE_FIELDS})
            total = rng.choice([0, 1, 7, 10**6, 10**12, 10**18 + 3, rng.randrange(10**15)])
            cached = rng.randrange(total + 1)
            output = rng.choice([0, 5, 10**9, 10**17 + 1])
            usage = {"input_tokens": total, "input_tokens_details": {"cached_tokens": cached},
                     "output_tokens": output}
            self.assertEqual(pricing.cost(usage, price),
                             reference_cost(total, cached, output, price),
                             (price, total, cached, output))


if __name__ == "__main__":
    unittest.main()
