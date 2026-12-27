"""llmkit's way to a model: llm-client's `Client`, built with llmkit's write allowlist.

llm-client owns the wire (providers, retries, price table, budget ledger, cassettes, the DeepSeek,
Moonshot and vLLM presets). llmkit adds one thing, `fsio.assert_write_allowed`, passed as the client's
`write_guard`: the ledger, exact cache, cassette and cache-ledger paths of every call are checked
against `fsio.set_write_roots` before anything is sent. Build clients here, not with `Client(...)`, or
those paths are unchecked.

    from llmkit import llm
    client = llm.client({"provider": "openai-compatible", "preset": "deepseek", "mode": "live",
                         "privacy": {"policy": "client-policy.json", "approval_ref": "<decision id>"},
                         "pricing": "pricing.json", "ledger": "out/ledger.jsonl"})
    ask = client.runner("deepseek-v4-pro", cache_ledger="out/cache.jsonl")
    text = ask(llm.join_prompt(rubric, case), label="case-7")

A sending mode (`live`, `record`) needs a `privacy` decision or llm-client refuses to start (exit 2): a
redaction policy, or an explicit opt-out `{"policy": None, "approval_ref": "<decision id>"}`. Either way
`approval_ref` names who decided; there is no default. `mock` and `replay` send nothing and need none.
`ledger`, `cache_ledger` and the other written paths must sit under `fsio.set_write_roots`.

`join_prompt`, `split_prompt`, `PREFIX_MARKER` and `PrefixChanged` are the promptcache lib's stable-prefix
rule, re-exported for callers that build prompts. A runner built from `llm.client` hands that lib's
`PrefixTracker` the same guard. A changed prefix surfaces from the runner as llm-client's `LLMError`.
"""
from __future__ import annotations

from . import fsio
from ._kit import llm_client as _llm_client
from ._kit import promptcache as _promptcache

_prefix = _promptcache().prefix
PREFIX_MARKER, PrefixChanged = _prefix.PREFIX_MARKER, _prefix.PrefixChanged
join_prompt, split_prompt = _prefix.join_prompt, _prefix.split_prompt

__all__ = ["client", "from_config", "PREFIX_MARKER", "PrefixChanged", "join_prompt", "split_prompt"]


def client(config=None, **kwargs):
    """An llm-client `Client` whose written paths go through `fsio.assert_write_allowed`. `kwargs` are
    `Client`'s (`base_dir`, `transport`, `mock_responder`, `pre_send`, `audit`, ...), except `write_guard`."""
    return _llm_client().Client(config, write_guard=fsio.assert_write_allowed, **kwargs)


def from_config(path_or_dict, **kwargs):
    """`Client.from_config`, with the same guard."""
    return _llm_client().Client.from_config(path_or_dict, write_guard=fsio.assert_write_allowed, **kwargs)
