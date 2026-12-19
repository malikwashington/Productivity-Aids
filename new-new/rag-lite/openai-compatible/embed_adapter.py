"""openai-compatible/embed_adapter.py - embeddings from any server that speaks POST {base_url}/embeddings.

Answers "how do I embed chunks with an internal gateway, vLLM, LiteLLM or any OpenAI-shaped endpoint?"

Config (rag-lite "embedder" block):
    {"vendor": "openai-compatible", "base_url": "https://<gateway-host>/v1", "model": "<embedding-model>",
     "api_key_env": "<ENV_VAR_NAME>", "dimensions": null, "batch_size": 32, "timeout": 60}

Interface: Embedder(cfg).embed(texts) -> list[list[float]];  embed(texts, cfg) does the same.
Plain http is refused except to loopback. The key is read from the env var NAMED in config.
"""
# ---- shared helper (copied into every adapter so each folder stands alone) -------------------
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def secret_from_env(name, what="credential"):
    """Read a secret from the env var NAMED in config. The value is never printed."""
    if not name:
        return None
    val = os.environ.get(name)
    if not val:
        raise RuntimeError(f"{what}: env var {name} is not set")
    return val


def check_url(url):
    u = urllib.parse.urlparse(url)
    if u.scheme == "https" or (u.scheme == "http" and u.hostname in LOOPBACK):
        return url
    raise RuntimeError(f"refusing non-https endpoint (plain http is allowed for loopback only): {u.scheme}://{u.hostname}")


def post_json(url, body, headers=None, timeout=60):
    req = urllib.request.Request(check_url(url), data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", errors="replace")
        e.close()
        raise RuntimeError(f"embedding call failed: HTTP {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"embedding call failed: {e.reason}") from None


def batched(items, size):
    size = max(1, int(size))
    for i in range(0, len(items), size):
        yield items[i:i + size]


class Embedder:
    def __init__(self, cfg):
        self.cfg = cfg
        if not cfg.get("base_url") or not cfg.get("model"):
            raise RuntimeError("openai-compatible embedder needs base_url and model")

    def request(self, texts):
        body = {"model": self.cfg["model"], "input": list(texts)}
        if self.cfg.get("dimensions"):
            body["dimensions"] = int(self.cfg["dimensions"])
        headers = {}
        key = secret_from_env(self.cfg.get("api_key_env"), "api key")
        if key:
            headers["Authorization"] = "Bearer " + key
        return self.cfg["base_url"].rstrip("/") + "/embeddings", body, headers

    def embed(self, texts):
        out = []
        for chunk in batched(list(texts), self.cfg.get("batch_size", 32)):
            url, body, headers = self.request(chunk)
            data = post_json(url, body, headers, self.cfg.get("timeout", 60))
            rows = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
            if len(rows) != len(chunk):
                raise RuntimeError(f"expected {len(chunk)} embeddings, got {len(rows)}")
            out.extend([float(x) for x in r["embedding"]] for r in rows)
        return out


def embed(texts, cfg):
    return Embedder(cfg).embed(texts)
