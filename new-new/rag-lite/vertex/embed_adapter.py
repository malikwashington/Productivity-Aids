"""vertex/embed_adapter.py - embeddings from a Vertex AI text-embedding model (:predict) over urllib.

Answers "how do I embed chunks in a cloud project that allows only its own model endpoint?"

Config:
    {"vendor": "vertex", "project": "<project-id>", "region": "<region>", "model": "<embedding-model>",
     "token_env": "<ENV_VAR_NAME>",     # an access token, e.g. from: gcloud auth print-access-token
     "task_type": "RETRIEVAL_DOCUMENT", "output_dimensionality": null,
     "endpoint": null,                  # optional override (private endpoint / tests)
     "batch_size": 5, "timeout": 60}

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
        for k in ("project", "region", "model"):
            if not cfg.get(k):
                raise RuntimeError(f"vertex embedder needs {k}")

    def request(self, texts):
        c = self.cfg
        base = (c.get("endpoint") or f"https://{c['region']}-aiplatform.googleapis.com").rstrip("/")
        url = (f"{base}/v1/projects/{urllib.parse.quote(c['project'])}/locations/{urllib.parse.quote(c['region'])}"
               f"/publishers/google/models/{urllib.parse.quote(c['model'])}:predict")
        inst = [{"content": t, "task_type": c.get("task_type", "RETRIEVAL_DOCUMENT")} for t in texts]
        body = {"instances": inst}
        if c.get("output_dimensionality"):
            body["parameters"] = {"outputDimensionality": int(c["output_dimensionality"])}
        headers = {"Authorization": "Bearer " + secret_from_env(c.get("token_env"), "access token")}
        return url, body, headers

    def embed(self, texts):
        out = []
        for chunk in batched(list(texts), self.cfg.get("batch_size", 5)):
            url, body, headers = self.request(chunk)
            data = post_json(url, body, headers, self.cfg.get("timeout", 60))
            preds = data.get("predictions") or []
            if len(preds) != len(chunk):
                raise RuntimeError(f"expected {len(chunk)} embeddings, got {len(preds)}")
            out.extend([float(x) for x in p["embeddings"]["values"]] for p in preds)
        return out


def embed(texts, cfg):
    return Embedder(cfg).embed(texts)
