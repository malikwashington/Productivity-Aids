"""azure-openai/embed_adapter.py - embeddings from an Azure OpenAI deployment over urllib.

Answers "how do I embed chunks with a private Azure OpenAI deployment without the SDK?"

Config:
    {"vendor": "azure-openai", "endpoint": "https://<resource-name>.openai.azure.com",
     "deployment": "<embedding-deployment>", "api_version": "2024-10-21",
     "api_key_env": "<ENV_VAR_NAME>"            # header api-key
     # or "bearer_token_env": "<ENV_VAR_NAME>"  # Entra ID token, e.g. from
     #     az account get-access-token --resource https://cognitiveservices.azure.com --query accessToken -o tsv
     , "batch_size": 16, "timeout": 60}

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
        for k in ("endpoint", "deployment"):
            if not cfg.get(k):
                raise RuntimeError(f"azure-openai embedder needs {k}")

    def request(self, texts):
        c = self.cfg
        url = (f"{c['endpoint'].rstrip('/')}/openai/deployments/{urllib.parse.quote(c['deployment'])}"
               f"/embeddings?api-version={urllib.parse.quote(c.get('api_version', '2024-10-21'))}")
        headers = {}
        if c.get("bearer_token_env"):
            headers["Authorization"] = "Bearer " + secret_from_env(c["bearer_token_env"], "bearer token")
        else:
            headers["api-key"] = secret_from_env(c.get("api_key_env"), "api key") or ""
        body = {"input": list(texts)}
        if c.get("dimensions"):
            body["dimensions"] = int(c["dimensions"])
        return url, body, headers

    def embed(self, texts):
        out = []
        for chunk in batched(list(texts), self.cfg.get("batch_size", 16)):
            url, body, headers = self.request(chunk)
            data = post_json(url, body, headers, self.cfg.get("timeout", 60))
            rows = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
            if len(rows) != len(chunk):
                raise RuntimeError(f"expected {len(chunk)} embeddings, got {len(rows)}")
            out.extend([float(x) for x in r["embedding"]] for r in rows)
        return out


def embed(texts, cfg):
    return Embedder(cfg).embed(texts)
