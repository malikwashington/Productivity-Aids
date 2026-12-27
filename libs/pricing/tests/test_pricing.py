import json
import os
import random
import tempfile
import unittest
from decimal import Decimal
from fractions import Fraction

import _libpath  # noqa: F401
from pricing import cost as pricing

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


class AnthropicUsageTest(unittest.TestCase):
    WRITE = dict(PRICE, cache_write="1.25", cache_write_1h="2.00")

    def test_counts_include_reads_and_writes(self):
        usage = {"input_tokens": 100, "cache_read_input_tokens": 1000,
                 "cache_creation_input_tokens": 400, "output_tokens": 10}
        self.assertEqual(pricing.token_counts(usage), (1500, 1000, 10))

    def test_reads_at_cached_rate_writes_at_write_rate(self):
        usage = {"input_tokens": 100, "cache_read_input_tokens": 1000,
                 "cache_creation_input_tokens": 400, "output_tokens": 10}
        # 100*1.00 + 1000*0.10 + 400*1.25 + 10*5.00
        self.assertEqual(pricing.cost(usage, self.WRITE), "0.000750")

    def test_one_hour_writes_use_their_own_rate(self):
        usage = {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0,
                 "cache_creation_input_tokens": 400,
                 "cache_creation": {"ephemeral_5m_input_tokens": 100,
                                    "ephemeral_1h_input_tokens": 300}}
        self.assertEqual(pricing.cost(usage, self.WRITE), "0.000725")
        self.assertIsNone(pricing.cost(usage, dict(PRICE, cache_write="1.25")))

    def test_writes_without_a_write_rate_are_unknown(self):
        usage = {"input_tokens": 10, "cache_read_input_tokens": 20,
                 "cache_creation_input_tokens": 1, "output_tokens": 0}
        self.assertIsNone(pricing.cost(usage, PRICE))
        no_writes = dict(usage, cache_creation_input_tokens=0)
        self.assertEqual(pricing.cost(no_writes, PRICE), "0.000012")
        nulls = dict(usage, cache_creation_input_tokens=None, cache_read_input_tokens=None)
        self.assertEqual(pricing.cost(nulls, PRICE), "0.000010")

    def test_bad_write_rate_is_a_config_error(self):
        self.assertTrue(pricing.validate_price(dict(PRICE, cache_write="1.25x")))
        self.assertEqual(pricing.validate_price(self.WRITE), [])

    def test_missing_counts(self):
        self.assertIsNone(pricing.cost({"cache_read_input_tokens": 5, "output_tokens": 1},
                                       PRICE))


class EmbeddingCostTest(unittest.TestCase):
    PRICE = {"input": "0.12"}

    def test_tokens_times_input_rate(self):
        self.assertEqual(pricing.embedding_cost({"calls": 3, "tokens": 1_234_567},
                                                self.PRICE), "0.148148")

    def test_no_calls_and_unknown_tokens(self):
        self.assertEqual(pricing.embedding_cost({"calls": 0, "tokens": 0}, self.PRICE),
                         "0.000000")
        self.assertIsNone(pricing.embedding_cost({"calls": 2, "tokens": None}, self.PRICE))
        self.assertIsNone(pricing.embedding_cost(None, self.PRICE))

    def test_bad_price_raises(self):
        for bad in (None, {}, {"input": 0.12}):
            with self.assertRaises(ValueError):
                pricing.embedding_cost({"calls": 1, "tokens": 1}, bad)


class SumCostsTest(unittest.TestCase):
    def test_exact_and_keeps_every_digit(self):
        self.assertEqual(pricing.sum_costs(["0.10", "0.0205"]), "0.1205")
        self.assertEqual(pricing.sum_costs(["0.000001"] * 3), "0.000003")
        big = ["123456789012345678901234567890.000000001", "0.000000001"]
        self.assertEqual(pricing.sum_costs(big), "123456789012345678901234567890.000000002")
        self.assertEqual(pricing.sum_costs(["1.50", "-0.25"]), "1.25")
        self.assertEqual(pricing.sum_costs([]), "0")

    def test_random_against_fractions(self):
        rng = random.Random(3)
        for _ in range(300):
            parts = [f"{rng.randrange(10**rng.randrange(1, 25))}."
                     f"{rng.randrange(10**6):06d}{'0' * rng.randrange(3)}"
                     for _ in range(rng.randrange(1, 40))]
            got = pricing.sum_costs(parts)
            self.assertEqual(Fraction(got), sum(Fraction(p) for p in parts))

    def test_unknown_part_gives_none(self):
        for bad in (None, 0.1, "", "n/a", "1e3", "NaN", True):
            self.assertIsNone(pricing.sum_costs(["0.1", bad]), bad)


class RollupTest(unittest.TestCase):
    def test_total_and_parts(self):
        r = pricing.rollup({"answer": "0.010", "judge": "0.0025"})
        self.assertEqual(r, {"total": "0.0125", "parts": {"answer": "0.010",
                                                          "judge": "0.0025"},
                             "excluded": [], "mismatch": None})

    def test_unknown_optional_part_is_excluded_and_listed(self):
        r = pricing.rollup({"answer": "0.01", "embeddings": None}, optional=["embeddings"])
        self.assertEqual((r["total"], r["excluded"]), ("0.01", ["embeddings"]))
        r = pricing.rollup({"answer": None, "embeddings": "0.01"}, optional=["embeddings"])
        self.assertIsNone(r["total"])
        self.assertEqual(r["parts"]["answer"], None)

    def test_mismatch_against_tracked_total(self):
        parts = {"answer": "0.01", "judge": "0.002", "enough": "0.003"}
        r = pricing.rollup(parts, tracked="0.005", tracked_parts=["judge", "enough"])
        self.assertIsNone(r["mismatch"])
        r = pricing.rollup(parts, tracked="0.004", tracked_parts=["judge", "enough"])
        self.assertEqual(r["mismatch"], {"tracked": "0.004", "summed": "0.005"})
        r = pricing.rollup(parts, tracked="0.0150")
        self.assertIsNone(r["mismatch"])
        r = pricing.rollup(dict(parts, judge=None), tracked="1",
                           tracked_parts=["judge"])
        self.assertIsNone(r["mismatch"])


LLM_PRICE = dict(PRICE, input="3.00", cached_input="0.30", output="15.00")


class LlmClientUsageTest(unittest.TestCase):
    def test_llm_client_usage_shape_bills_cache_reads(self):
        usage = {"input_tokens": 1000, "output_tokens": 500, "cache_read": 2000,
                 "cache_write": 0}
        self.assertEqual(pricing.cost(usage, LLM_PRICE), "0.011100")
        self.assertEqual(pricing.token_counts(usage), (3000, 2000, 500))

    def test_llm_client_cache_write_needs_its_rate(self):
        usage = {"input_tokens": 1000, "output_tokens": 500, "cache_read": 0,
                 "cache_write": 100}
        self.assertIsNone(pricing.cost(usage, LLM_PRICE))
        self.assertEqual(pricing.cost(usage, dict(LLM_PRICE, cache_write="3.75")),
                         "0.010875")

    def test_llm_client_shape_with_only_one_cache_key(self):
        self.assertEqual(pricing.cost({"input_tokens": 1000, "output_tokens": 500,
                                       "cache_read": 2000}, LLM_PRICE), "0.011100")

    def test_llm_client_bad_cache_count_is_unpriced(self):
        for bad in ("x", -5, None, True, 1.5):
            for key in ("cache_read", "cache_write"):
                usage = {"input_tokens": 1, "output_tokens": 1, key: bad}
                self.assertIsNone(pricing.cost(usage, dict(LLM_PRICE, cache_write="3.75")),
                                  (key, bad))

    def test_llm_client_1h_writes_bill_at_their_rate(self):
        # cache_write counts every write; cache_write_1h is the 1-hour part of it
        usage = {"input_tokens": 1000, "output_tokens": 500, "cache_write": 100,
                 "cache_write_1h": 40}
        price = dict(LLM_PRICE, cache_write="3.75", cache_write_1h="6.00")
        # 1000*3 + 500*15 + 60*3.75 + 40*6 = 10965 micro-dollars
        self.assertEqual(pricing.cost(usage, price), "0.010965")
        no_1h_rate = dict(LLM_PRICE, cache_write="3.75")
        self.assertIsNone(pricing.cost(usage, no_1h_rate))
        for bad in ("x", -1, None, 1.5):
            self.assertIsNone(pricing.cost(dict(usage, cache_write_1h=bad), price), bad)

    def test_llm_client_1h_writes_above_all_writes_are_unpriced(self):
        # a 1-hour part larger than the writes it is part of is a corrupt count: never billed at 0
        price = dict(LLM_PRICE, cache_write="3.75", cache_write_1h="6.00")
        for usage in ({"input_tokens": 1, "output_tokens": 1, "cache_write": 10, "cache_write_1h": 40},
                      {"input_tokens": 1, "output_tokens": 1, "cache_write_1h": 40},
                      {"input_tokens": 1, "output_tokens": 1, "cache_read": 0, "cache_write_1h": 1}):
            self.assertIsNone(pricing.cost(usage, price), usage)

    def test_other_shapes_still_read_as_before(self):
        # no cache_read/cache_write key: the Responses reading, cached inside the total
        usage = {"input_tokens": 3000, "output_tokens": 500,
                 "input_tokens_details": {"cached_tokens": 2000}}
        self.assertEqual(pricing.cost(usage, LLM_PRICE), "0.011100")
        self.assertEqual(pricing.cost({"prompt": 3000, "completion": 500,
                                       "cache_hit": 2000, "cache_miss": 1000}, LLM_PRICE),
                         "0.011100")


class EstimateMaxTest(unittest.TestCase):
    RATES = {"input": "3.00", "cached_input": "0.30", "output": "15.00"}

    def test_estimate_max(self):
        self.assertEqual(pricing.estimate_max(self.RATES, prompt_bytes=1000,
                                              max_tokens=500), "0.010500")

    def test_rounds_up_to_the_micro_dollar(self):
        self.assertEqual(pricing.estimate_max(dict(self.RATES, input="0.10"),
                                              prompt_bytes=1, max_tokens=0), "0.000001")

    def test_cache_needs_a_write_rate(self):
        self.assertIsNone(pricing.estimate_max(self.RATES, prompt_bytes=1000,
                                               max_tokens=500, cache=True))
        # the prompt is priced at the write rate when it is above the input rate
        self.assertEqual(pricing.estimate_max(dict(self.RATES, cache_write="3.75"),
                                              prompt_bytes=1000, max_tokens=500,
                                              cache=True), "0.011250")

    def test_upper_bound_for_the_1h_write_tier(self):
        price = dict(PRICE, input="3.00", cached_input="0.30", output="15.00",
                     cache_write="3.75", cache_write_1h="6.00")
        usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 1000,
                 "cache_creation": {"ephemeral_1h_input_tokens": 1000}}
        real = pricing.cost(usage, price)
        est = pricing.estimate_max(price, prompt_bytes=1000, max_tokens=0, cache=True)
        self.assertEqual((real, est), ("0.006000", "0.006000"))
        usage["output_tokens"] = 150
        est = pricing.estimate_max(price, prompt_bytes=1000, max_tokens=150, cache=True)
        self.assertGreaterEqual(Decimal(est), Decimal(pricing.cost(usage, price)))

    def test_upper_bound_when_cached_input_costs_more(self):
        price = dict(PRICE, input="3.00", cached_input="9.00", output="15.00")
        usage = {"input_tokens": 0, "output_tokens": 0, "cache_read": 1000}
        real = pricing.cost(usage, price)
        est = pricing.estimate_max(price, prompt_bytes=1000, max_tokens=0)
        self.assertEqual(real, "0.009000")
        self.assertGreaterEqual(Decimal(est), Decimal(real))

    def test_bad_rate_raises(self):
        with self.assertRaises(ValueError):
            pricing.estimate_max(dict(self.RATES, output="1e3"), prompt_bytes=1,
                                 max_tokens=1)


if __name__ == "__main__":
    unittest.main()
