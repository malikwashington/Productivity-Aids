"""ollama/embed_adapter.py - embeddings from a local Ollama server (POST /api/embed).

Answers "how do I embed chunks when nothing may leave this machine?"

Config:
    {"vendor": "ollama", "base_url": "http://127.0.0.1:11434", "model": "<embedding-model>",
     "batch_size": 32, "timeout": 120}

Interface: Embedder(cfg).embed(texts) -> list[list[float]].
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
        if not cfg.get("model"):
            raise RuntimeError("ollama embedder needs model")

    def request(self, texts):
        base = self.cfg.get("base_url", "http://127.0.0.1:11434").rstrip("/")
        return base + "/api/embed", {"model": self.cfg["model"], "input": list(texts)}, {}

    def embed(self, texts):
        out = []
        for chunk in batched(list(texts), self.cfg.get("batch_size", 32)):
            url, body, headers = self.request(chunk)
            data = post_json(url, body, headers, self.cfg.get("timeout", 120))
            vecs = data.get("embeddings") or []
            if len(vecs) != len(chunk):
                raise RuntimeError(f"expected {len(chunk)} embeddings, got {len(vecs)}")
            out.extend([float(x) for x in v] for v in vecs)
        return out


def embed(texts, cfg):
    return Embedder(cfg).embed(texts)
