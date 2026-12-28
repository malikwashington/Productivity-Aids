"""Exact dollar cost of model calls, from token counts and a dated price table.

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
output count in every supported usage shape, so they are not added again.

Cache writes. Anthropic reports tokens written to the prompt cache separately
(`cache_creation_input_tokens`) and bills them above the plain input rate: 1.25x
`input` for the 5-minute TTL and 2x for the 1-hour TTL at the time of writing. Those
multipliers are the provider's to change, so they are not built in. An entry may carry
`cache_write` (5-minute writes, and any write whose TTL the usage does not break down)
and `cache_write_1h`; a call that wrote to the cache is priced only when the entry has
the rate it needs, and otherwise costs None rather than a guess. Calls that wrote
nothing never need either field.

Embedding models bill input only: `embedding_cost` reads just `input`. To keep one in
a table that `load_prices` checks, give it `"cached_input": "0"` and `"output": "0"`.

`sum_costs` and `rollup` add costs already computed, exactly, and say which were
unknown instead of quietly treating them as zero.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Context, Decimal, localcontext

__all__ = ["RATE_FIELDS", "CACHE_WRITE_FIELDS", "validate_price", "validate_table",
           "load_prices", "price_for", "token_counts", "cost", "embedding_cost",
           "sum_costs", "rollup", "estimate_max"]

RATE_FIELDS = ("input", "cached_input", "output")
CACHE_WRITE_FIELDS = ("cache_write", "cache_write_1h")

# Plain digits only. Decimal() would also accept "1_0", " 1.0", "1e3" and "NaN", and a
# typo of that kind in a hand-edited table should fail loudly, not price at 10x.
_RATE = re.compile(r"\d+(\.\d+)?")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Costs being summed may be negative (a credit or refund line).
_AMOUNT = re.compile(r"[+-]?\d+(\.\d+)?")


def _rate_problem(field, value):
    if isinstance(value, str) and _RATE.fullmatch(value):
        return None
    return f"{field}: expected a non-negative decimal string such as \"0.10\", got {value!r}"


def validate_price(price) -> list:
    """Readable problems with one model's entry; [] when it is usable. The cache-write
    rates are optional but checked when present."""
    if not isinstance(price, dict):
        return [f"expected an object, got {type(price).__name__}"]
    errors = [err for field in RATE_FIELDS
              for err in [_rate_problem(field, price.get(field))] if err]
    errors += [err for field in CACHE_WRITE_FIELDS if field in price
               for err in [_rate_problem(field, price[field])] if err]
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


def _breakdown(usage) -> tuple | None:
    """(uncached input, cached input, 5-minute writes, 1-hour writes, output)."""
    if not isinstance(usage, dict):
        return None
    if "cache_read" in usage or "cache_write" in usage or "cache_write_1h" in usage:
        # llm-client's normalised usage: input_tokens already excludes cache reads, which
        # are reported beside it. Checked first: without it this shape reads as the
        # Responses one below, where cache reads are never found and bill at nothing.
        # cache_write counts every write; cache_write_1h, when reported, is the 1-hour
        # part of it, so never larger.
        fresh = _count(usage.get("input_tokens"))
        output = _count(usage.get("output_tokens"))
        if fresh is None or output is None:
            return None
        # A cache key that is present but not a count is not read as 0: that would
        # undershoot, so the usage is left unpriced.
        read = _count(usage["cache_read"]) if "cache_read" in usage else 0
        written = _count(usage["cache_write"]) if "cache_write" in usage else 0
        hour = _count(usage["cache_write_1h"]) if "cache_write_1h" in usage else 0
        # A 1-hour part larger than the writes it is part of is a corrupt count, and capping
        # it would bill those writes at nothing: unpriced.
        if read is None or written is None or hour is None or hour > written:
            return None
        return fresh, read, written - hour, hour, output
    if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
        # Anthropic: input_tokens is only the uncached remainder; reads and writes are
        # reported beside it, not inside it.
        fresh = _count(usage.get("input_tokens"))
        output = _count(usage.get("output_tokens"))
        if fresh is None or output is None:
            return None
        cached = _count(usage.get("cache_read_input_tokens")) or 0
        written = _count(usage.get("cache_creation_input_tokens")) or 0
        detail = usage.get("cache_creation")
        hour = _count(detail.get("ephemeral_1h_input_tokens")) if isinstance(detail, dict) \
            else None
        hour = min(hour or 0, written)
        return fresh, cached, written - hour, hour, output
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
    cached = min(cached or 0, total)
    return total - cached, cached, 0, 0, output


def token_counts(usage) -> tuple | None:
    """`(input, cached_input, output)` from any supported usage shape, or None when the
    input or output count is missing. `input` is the whole prompt, cached part included.

    Accepted: the older llmkit normalized shape (from its retired OpenAI-compatible runner)
    (`prompt`, `completion`, `cache_hit`, `cache_miss`); the OpenAI Responses API
    `usage` (`input_tokens`, `input_tokens_details.cached_tokens`, `output_tokens`); and
    llm-client's normalised usage (`input_tokens` without the cache reads, `cache_read`,
    `cache_write`, `output_tokens`, and `cache_write_1h`, the 1-hour part of `cache_write`),
    recognised by its cache keys;
    the Anthropic Messages `usage` (`input_tokens`, `cache_read_input_tokens`,
    `cache_creation_input_tokens`, `output_tokens`), recognised by its cache fields.
    For Anthropic and llm-client, `input` is the sum of all the input counts, so cache
    writes are inside it here; `cost` bills them at their own rate. Raw Chat Completions usage is
    not accepted; normalize it first, since its cache fields differ by provider. An
    unreported cached count is taken as 0, which makes the cost an upper bound. A cached
    count above the input count is capped at it."""
    parts = _breakdown(usage)
    if parts is None:
        return None
    fresh, cached, written, hour, output = parts
    return fresh + cached + written + hour, cached, output


def _micro_dollars(pairs, rounding=ROUND_HALF_EVEN) -> str:
    """Sum of count * rate (rate per million) as dollars rounded to 1e-6, half-even
    unless `rounding` says otherwise. The one place a call's cost is formatted."""
    rates = [rate for _, rate in pairs]
    # count * rate is micro-dollars. Size the context to hold every digit of every
    # product and of their sum, whatever the rates' scales, so the only rounding is the
    # final one to a whole micro-dollar.
    lowest_place = min(0, *(rate.as_tuple().exponent for rate in rates))
    highest_place = max(0, *(rate.adjusted() for rate in rates))
    count_digits = Decimal(max(count for count, _ in pairs)).adjusted() + 1
    precision = highest_place - lowest_place + count_digits + len(str(len(pairs))) + 1
    with localcontext(Context(prec=precision, rounding=rounding)):
        micro = sum(Decimal(count) * rate for count, rate in pairs)
        dollars = micro.quantize(Decimal(1)).scaleb(-6)
    return format(dollars, "f")


def cost(counts, price: dict) -> str | None:
    """USD for one call as a decimal string rounded half-even to the micro-dollar
    ("0.012345"), or None when `counts` lacks the input or output count, or reports
    cache writes the entry has no rate for.

    `counts` is any usage shape `token_counts` accepts. Raises ValueError for a
    malformed `price`: that is a configuration error, unlike a provider omitting
    usage on one response."""
    errors = validate_price(price)
    if errors:
        raise ValueError("price: " + "; ".join(errors))
    parts = _breakdown(counts)
    if parts is None:
        return None
    fresh, cached, written, hour, output = parts
    pairs = [(fresh, Decimal(price["input"])), (cached, Decimal(price["cached_input"])),
             (output, Decimal(price["output"]))]
    for tokens, field in ((written, "cache_write"), (hour, "cache_write_1h")):
        if tokens:
            if field not in price:
                return None
            pairs.append((tokens, Decimal(price[field])))
    return _micro_dollars(pairs)


def estimate_max(price: dict, *, prompt_bytes: int, max_tokens: int,
                 cache: bool = False) -> str | None:
    """An upper bound on one call's cost before it is made, as a decimal string rounded
    up to the micro-dollar: the prompt at its highest possible rate plus `max_tokens` at
    the `output` rate. The bound holds for any split of the same tokens: the prompt is
    priced at the highest of `input` and `cached_input` and, with `cache=True`, of
    `cache_write` and `cache_write_1h` too (whichever the entry has). A byte is never
    fewer than a token's worth of text, so counting bytes as tokens errs high. None when
    `cache=True` and the entry has no `cache_write`. Raises ValueError for a malformed
    rate."""
    if not isinstance(price, dict):
        raise ValueError(f"price: expected an object, got {type(price).__name__}")
    fields = ["input", "cached_input", "output"] if "cached_input" in price \
        else ["input", "output"]
    if cache:
        fields += [f for f in CACHE_WRITE_FIELDS if f in price]
    errors = [err for field in fields for err in [_rate_problem(field, price.get(field))]
              if err]
    if errors:
        raise ValueError("price: " + "; ".join(errors))
    if cache and "cache_write" not in price:
        return None
    prompt_rate = max(Decimal(price[f]) for f in fields if f != "output")
    return _micro_dollars([(int(prompt_bytes), prompt_rate),
                           (int(max_tokens), Decimal(price["output"]))],
                          rounding=ROUND_CEILING)


def embedding_cost(usage, price: dict) -> str | None:
    """USD for a run of embedding calls, rounded like `cost`, from a usage dict with
    `calls` and `tokens` (what `embed`'s `usage=` accumulates) and the model's `input`
    rate per million tokens.

    "0.000000" when no call was made. None when calls were made but `tokens` is None,
    which `embed` sets when any response left its token count out: a partial count
    would understate the cost. Raises ValueError when `price` has no valid `input`."""
    problem = _rate_problem("input", price.get("input") if isinstance(price, dict)
                            else None)
    if problem:
        raise ValueError("price: " + problem)
    calls = _count(usage.get("calls")) if isinstance(usage, dict) else None
    if calls == 0:
        return _micro_dollars([(0, Decimal(price["input"]))])
    tokens = _count(usage.get("tokens")) if isinstance(usage, dict) else None
    if calls is None or tokens is None:
        return None
    return _micro_dollars([(tokens, Decimal(price["input"]))])


def _amount(value) -> Decimal | None:
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, str) and _AMOUNT.fullmatch(value):
        return Decimal(value)
    return None


def _exact_sum(amounts) -> Decimal:
    if not amounts:
        return Decimal(0)
    # A context wide enough for the widest operand at the finest scale, plus the
    # carry digits n additions can produce, so no digit is ever rounded away.
    places = min(0, *(a.as_tuple().exponent for a in amounts))
    digits = max(0, *(a.adjusted() for a in amounts)) - places + 1
    with localcontext(Context(prec=digits + len(str(len(amounts))) + 1)):
        return sum(amounts, Decimal(0))


def sum_costs(parts) -> str | None:
    """The exact sum of `parts` as a decimal string, keeping every digit of every part
    ("0.10" + "0.0205" gives "0.1205"), or None when any part is unknown.

    A part is a decimal string such as "0.012345" (a sign is allowed, for credits) or a
    finite Decimal. None, floats, "", "n/a" and anything else count as unknown, so a
    total is never silently short. No parts sum to "0"."""
    amounts = [_amount(part) for part in parts]
    if any(amount is None for amount in amounts):
        return None
    return format(_exact_sum(amounts), "f")


def rollup(parts: dict, *, optional=(), tracked=None, tracked_parts=None) -> dict:
    """Total a named set of costs and say what the total leaves out.

    `parts` maps a name ("answer", "judge", "embeddings") to a cost as `sum_costs`
    takes it. An unknown part named in `optional` is left out of the total and listed
    in `excluded`; any other unknown part makes the total None. Returns

        {"total": str | None, "parts": {name: str | None}, "excluded": [names],
         "mismatch": None | {"tracked": str, "summed": str}}

    `tracked` is a total kept separately while the work ran (a running counter on the
    client, say). It is compared with the exact sum of `tracked_parts` (default: every
    part), and a difference is reported in `mismatch`, which is the sign that a call
    was counted in one place and not the other. No comparison is made when either
    side is unknown."""
    optional = set(optional)
    shown = {name: (format(_amount(v), "f") if _amount(v) is not None else None)
             for name, v in parts.items()}
    excluded = [name for name, value in shown.items() if value is None and name in optional]
    total = sum_costs(value for name, value in shown.items() if name not in excluded)
    mismatch = None
    tracked_amount = _amount(tracked)
    if tracked_amount is not None:
        names = list(parts) if tracked_parts is None else list(tracked_parts)
        summed = sum_costs(shown.get(name) for name in names)
        if summed is not None and Decimal(summed) != tracked_amount:
            mismatch = {"tracked": format(tracked_amount, "f"), "summed": summed}
    return {"total": total, "parts": shown, "excluded": excluded, "mismatch": mismatch}
