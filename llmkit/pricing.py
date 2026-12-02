"""Exact dollar cost of one model call, from token counts and a dated price table.

Prices are USD per million tokens, kept as decimal strings ("0.10", not 0.1) so no
binary float ever touches them. A table is JSON shaped

    {"model-name": {"input": "1.00", "cached_input": "0.10", "output": "5.00",
                    "source": "https://provider.example/pricing", "read": "2026-01-31"}}

`source` is the page the numbers were copied from and `read` the day they were copied
(YYYY-MM-DD). Prices change without notice, so a cost is only as good as that date;
copy them from the provider's own pricing page and record when. Top-level keys that
start with "_" are comments and are skipped. `prices.example.json` shows the shape and
holds no real prices.

Billing model: cached input tokens are charged at `cached_input`, the rest of the
input at `input`, and output at `output`. Reasoning tokens are already inside the
output count in both supported usage shapes, so they are not added again.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext

__all__ = ["RATE_FIELDS", "validate_price", "validate_table", "load_prices",
           "price_for", "token_counts", "cost"]

RATE_FIELDS = ("input", "cached_input", "output")

# Plain digits only. Decimal() would also accept "1_0", " 1.0", "1e3" and "NaN", and a
# typo of that kind in a hand-edited table should fail loudly, not price at 10x.
_RATE = re.compile(r"\d+(\.\d+)?")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def validate_price(price) -> list:
    """Readable problems with one model's entry; [] when it is usable."""
    if not isinstance(price, dict):
        return [f"expected an object, got {type(price).__name__}"]
    errors = []
    for field in RATE_FIELDS:
        value = price.get(field)
        if not isinstance(value, str) or not _RATE.fullmatch(value):
            errors.append(f"{field}: expected a non-negative decimal string such as "
                          f"\"0.10\", got {value!r}")
    source = price.get("source")
    if not isinstance(source, str) or not source.startswith(("https://", "http://")):
        errors.append(f"source: expected the URL the prices were read from, got {source!r}")
    read = price.get("read")
    try:
        if not isinstance(read, str) or not _DATE.fullmatch(read):
            raise ValueError
        dt.date(*map(int, read.split("-")))
    except ValueError:
        errors.append(f"read: expected the date the prices were read as YYYY-MM-DD, "
                      f"got {read!r}")
    return errors


def validate_table(table) -> list:
    """Problems with a whole table, each prefixed with its model name."""
    if not isinstance(table, dict):
        return [f"price table: expected an object, got {type(table).__name__}"]
    return [f"{model}: {err}" for model, price in table.items()
            if not str(model).startswith("_") for err in validate_price(price)]


def load_prices(path: str) -> dict:
    """The table at `path`, without its "_" comment keys. Raises ValueError listing
    every bad entry, so a typo stops the run before any call is priced with it."""
    with open(path, encoding="utf-8") as fh:
        try:
            table = json.load(fh)
        except ValueError as exc:
            raise ValueError(f"{path}: not valid JSON ({exc})") from exc
    errors = validate_table(table)
    if errors:
        raise ValueError(f"{path}: " + "; ".join(errors))
    return {model: price for model, price in table.items() if not model.startswith("_")}


def price_for(prices: dict, model: str) -> dict | None:
    """The entry for `model` from a table, or `prices` itself when it is already a
    single entry. None when the table has no such model."""
    if isinstance(prices, dict) and all(isinstance(prices.get(f), str) for f in RATE_FIELDS):
        return prices
    entry = prices.get(model) if isinstance(prices, dict) else None
    return entry if isinstance(entry, dict) else None


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 \
        else None


def token_counts(usage) -> tuple | None:
    """`(input, cached_input, output)` from either supported usage shape, or None when
    the input or output count is missing.

    Accepted: llmkit's normalized shape from `openai_compat.normalize_usage`
    (`prompt`, `completion`, `cache_hit`, `cache_miss`), and the OpenAI Responses API
    `usage` (`input_tokens`, `input_tokens_details.cached_tokens`, `output_tokens`).
    Raw Chat Completions usage is not accepted; normalize it first, since its cache
    fields differ by provider. An unreported cached count is taken as 0, which makes
    the cost an upper bound. A cached count above the input count is capped at it."""
    if not isinstance(usage, dict):
        return None
    if "input_tokens" in usage or "output_tokens" in usage:
        details = usage.get("input_tokens_details")
        total = _count(usage.get("input_tokens"))
        cached = _count(details.get("cached_tokens")) if isinstance(details, dict) else None
        output = _count(usage.get("output_tokens"))
    else:
        total = _count(usage.get("prompt"))
        cached = _count(usage.get("cache_hit"))
        miss = _count(usage.get("cache_miss"))
        if total is None and cached is not None and miss is not None:
            total = cached + miss
        output = _count(usage.get("completion"))
    if total is None or output is None:
        return None
    return total, min(cached or 0, total), output


def cost(counts, price: dict) -> str | None:
    """USD for one call as a decimal string rounded half-even to the micro-dollar
    ("0.012345"), or None when `counts` lacks the input or output count.

    `counts` is either usage shape `token_counts` accepts. Raises ValueError for a
    malformed `price`: that is a configuration error, unlike a provider omitting
    usage on one response."""
    errors = validate_price(price)
    if errors:
        raise ValueError("price: " + "; ".join(errors))
    parsed = token_counts(counts)
    if parsed is None:
        return None
    total, cached, output = parsed
    rates = [Decimal(price[field]) for field in RATE_FIELDS]
    billed = (total - cached, cached, output)
    # Rates are per million tokens, so count * rate is micro-dollars. Size the context
    # to hold every digit of every product and of their sum, whatever the rates'
    # scales, so the only rounding is the final one to a whole micro-dollar.
    lowest_place = min(0, *(rate.as_tuple().exponent for rate in rates))
    highest_place = max(0, *(rate.adjusted() for rate in rates))
    count_digits = Decimal(max(billed)).adjusted() + 1
    precision = highest_place - lowest_place + count_digits + 2
    with localcontext(Context(prec=precision, rounding=ROUND_HALF_EVEN)):
        micro = sum(count * rate for count, rate in zip(billed, rates))
        dollars = micro.quantize(Decimal(1)).scaleb(-6)
    return format(dollars, "f")
