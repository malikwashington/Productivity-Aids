"""Run a provenance worklist through a model, batched and deduplicated.

Generated statements repeat (many outputs drawing on one source set say the same true
sentence), and source sets repeat even more. So work is deduplicated on (text, sources),
each verdict is fanned out to every item that shares it, and the remaining statements
are batched by source set, so a large source block travels once per batch rather than
once per statement. On the corpus this came from, 2,664 items collapsed to 1,388
judgments over 11 source sets.

Sources and statements are untrusted text (retrieved documents, model output), so each
batch is sent inside one data fence (see llmkit.untrusted).
"""
from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor

from .._kit import structured_output
from ..runners import FencedJson, Json, render_parts
from .core import INSTRUCTIONS, VERDICT_SCHEMA

__all__ = ["plan_batches", "build_prompt", "build_parts", "judge_batch", "judge_items"]

# A batch where at least this share of statements came back valid is kept and its gaps
# are left unanswered (ingest reports them); below it, the whole batch is retried.
MIN_ANSWERED = 0.8


def _key(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def plan_batches(items: list, chunk: int) -> tuple[list, dict]:
    """-> (batches, groups).

    groups   judgment key -> every item sharing that (text, sources)
    batches  [(sources, [representative items])], at most `chunk` statements each"""
    groups: dict = {}
    for it in items:
        groups.setdefault(_key([it["text"], it["sources"]]), []).append(it)
    by_src: dict = {}
    for members in groups.values():
        rep = members[0]
        by_src.setdefault(_key(rep["sources"]), []).append(rep)
    batches = []
    for reps in by_src.values():
        for i in range(0, len(reps), chunk):
            batches.append((reps[i]["sources"], reps[i:i + chunk]))
    return batches, groups


def build_prompt(sources: list, statements: list) -> str:
    """-> the prompt as one string, unredacted: for a caller that builds or stores a prompt
    itself. The judge never sends this string; it sends `build_parts` through the gate."""
    return render_parts(build_parts(sources, statements), lambda text: text)[0]


def build_parts(sources: list, statements: list) -> list:
    """-> the prompt as parts for a gated runner's `send_parts`. Sources and statements go
    as one `FencedJson` value, so the gate redacts every string (at any depth, keys
    included: statement ids are keys) before it serializes and fences them; nothing here
    turns caller data into text. Raises ValueError on a statement id that is not a string
    or repeats."""
    texts = {}
    for st in statements:
        if not isinstance(st["id"], str) or st["id"] in texts:
            raise ValueError(f"statement id {st['id']!r} must be a string, unique in its batch")
        texts[st["id"]] = st["text"]
    return [INSTRUCTIONS
            + "\nEvery statement below shares the same `sources`. Return ONLY a JSON object "
            '{"responses": {"<statement id>": {...}, ...}} with one entry per statement '
            "id, each matching this schema:\n",
            Json(VERDICT_SCHEMA),
            "\n\n",
            FencedJson({"sources": list(sources), "statements": texts},
                       intro="The sources and statements are in one data fence: ")]


def _send(runner, redact):
    """-> send(parts, label) -> (reply, redacted values): how the judge's parts reach `runner`.

    A gated runner redacts and serializes them itself (`send_parts`). A runner with no gate
    is refused unless the caller passes `redact` explicitly (tests with a fake runner); the
    parts are then rendered with that redactor, the same way the gate does."""
    send_parts = getattr(runner, "send_parts", None)
    if send_parts is not None:
        return lambda parts, label: send_parts(parts, label=label)
    if redact is None:
        raise ValueError("the judge sends source text to a model, so its runner must be "
                         "gated (llmkit.runners.gated or claude_cli) or the caller must "
                         "pass an explicit redact= callable; refusing an ungated runner")

    def send(parts, label):
        text, values = render_parts(parts, redact)
        return runner(text, label=label), values
    return send


def judge_batch(sources: list, statements: list, runner, *, attempts: int = 3,
                label: str = "", redact=None) -> tuple[dict | None, str | None]:
    """-> (verdicts by statement id, problem). verdicts is None when every attempt
    failed; problem names a partial answer or the last failure."""
    send = _send(runner, redact)
    parts = build_parts(sources, statements)
    n_ids = len(statements)
    need = max(1, int(MIN_ANSWERED * n_ids))
    problem = None
    so = structured_output()
    for attempt in range(1, attempts + 1):
        try:
            reply, values = send(parts, label)
            # The reply uses the ids as sent (redacted); the gate kept their order.
            idmap = dict(zip(values[-1]["statements"], (st["id"] for st in statements)))
            parsed = so.extract_json(reply, envelope_key="responses")
        except Exception as exc:          # a runner error is retried like a bad reply
            problem = f"attempt {attempt}: {type(exc).__name__}: {exc}"
            time.sleep(2 * attempt)
            continue
        got = parsed.get("responses") if isinstance(parsed, dict) else None
        if not isinstance(got, dict):
            problem = f"attempt {attempt}: no responses object in the reply"
            continue
        kept = {idmap[k]: v for k, v in got.items()
                if k in idmap and not so.validate(v, VERDICT_SCHEMA)}
        if len(kept) >= need:
            return kept, (None if len(kept) == n_ids else f"partial: {len(kept)}/{n_ids}")
        problem = f"attempt {attempt}: only {len(kept)}/{n_ids} valid answers"
    return None, problem


def judge_items(items: list, runner, *, chunk: int = 20, workers: int = 4,
                attempts: int = 3, log=print, redact=None) -> tuple[dict, list]:
    """Judge a worklist. -> ({"responses": {item id: verdict}}, failures).

    The runner must be gated (its `send_parts` redacts and serializes the worklist), or the
    caller passes an explicit `redact` callable; an ungated runner without one is refused
    with ValueError. Every string in the sources, statements and ids, at any depth, is
    redacted before the prompt is serialized.

    The first batch runs alone so a provider's prompt cache is warm before the rest
    run in parallel."""
    _send(runner, redact)             # refuse an ungated runner before any work
    batches, groups = plan_batches(items, chunk)
    log(f"{len(items)} item(s) -> {len(groups)} unique judgment(s) -> "
        f"{len(batches)} call(s) of <= {chunk}")
    landed, failures = {}, []

    def work(n):
        sources, statements = batches[n]
        return n, judge_batch(sources, statements, runner, attempts=attempts, redact=redact,
                              label=f"provenance:{n:04d}")

    def record(n, outcome):
        verdicts, problem = outcome
        if verdicts is None:
            failures.append((n, problem))
            log(f"  ! batch {n}: {problem}")
            return
        landed.update(verdicts)
        if problem:
            log(f"  ~ batch {n}: {problem}")

    if batches:
        record(*work(0))
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for done, (n, outcome) in enumerate(pool.map(work, range(1, len(batches))), 2):
                record(n, outcome)
                if done % 10 == 0 or done == len(batches):
                    log(f"  {done}/{len(batches)} calls, {len(failures)} failed")

    responses = {}
    for members in groups.values():
        verdict = landed.get(members[0]["id"])
        if verdict is not None:
            for m in members:
                responses[m["id"]] = verdict
    return {"responses": responses}, failures
