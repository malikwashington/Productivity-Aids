"""bedrock/embed_adapter.py - embeddings from an Amazon Bedrock embedding model.

Answers "how do I embed chunks inside an AWS account without boto3?"

Two transports, no SDK:
  "http" (default) - POST {endpoint}/model/{model_id}/invoke over urllib with a Bedrock API key
                     (bearer token) read from the env var NAMED in token_env.
  "cli"            - shells out to the approved CLI, using whatever credentials it already has:
                     aws bedrock-runtime invoke-model --model-id <id> --body fileb://<tmp>
                         --content-type application/json --accept application/json <outfile>

Config:
    {"vendor": "bedrock", "region": "<region>", "model_id": "<embedding-model-id>",
     "format": "titan" | "cohere", "transport": "http" | "cli",
     "token_env": "<ENV_VAR_NAME>", "dimensions": null, "endpoint": null, "timeout": 60,
     "aws_profile": null}

"titan" sends one text per call ({"inputText"}); "cohere" sends a batch ({"texts", "input_type"}).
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
import tempfile


class Embedder:
    def __init__(self, cfg):
        self.cfg = cfg
        if not cfg.get("model_id") or not cfg.get("region"):
            raise RuntimeError("bedrock embedder needs region and model_id")
        if cfg.get("format", "titan") not in ("titan", "cohere"):
            raise RuntimeError("bedrock format must be titan or cohere")

    def bodies(self, texts):
        c = self.cfg
        if c.get("format", "titan") == "cohere":
            for chunk in batched(list(texts), c.get("batch_size", 64)):
                yield len(chunk), {"texts": chunk, "input_type": c.get("input_type", "search_document")}
        else:
            for t in texts:
                body = {"inputText": t}
                if c.get("dimensions"):
                    body["dimensions"] = int(c["dimensions"])
                yield 1, body

    def url(self):
        base = (self.cfg.get("endpoint") or f"https://bedrock-runtime.{self.cfg['region']}.amazonaws.com").rstrip("/")
        return f"{base}/model/{urllib.parse.quote(self.cfg['model_id'], safe='')}/invoke"

    def cli_argv(self, body_file, out_file):
        argv = ["aws", "bedrock-runtime", "invoke-model", "--region", self.cfg["region"],
                "--model-id", self.cfg["model_id"], "--body", "fileb://" + body_file,
                "--content-type", "application/json", "--accept", "application/json"]
        if self.cfg.get("aws_profile"):
            argv += ["--profile", self.cfg["aws_profile"]]
        return argv + [out_file]

    def _invoke(self, body):
        if self.cfg.get("transport", "http") == "cli":
            with tempfile.TemporaryDirectory() as td:
                bf, of = os.path.join(td, "body.json"), os.path.join(td, "out.json")
                with open(bf, "w", encoding="utf-8") as fh:
                    json.dump(body, fh)
                r = subprocess.run(self.cli_argv(bf, of), capture_output=True, text=True,
                                   timeout=self.cfg.get("timeout", 60))
                if r.returncode != 0:
                    raise RuntimeError(f"aws invoke-model failed: {r.stderr.strip()[:300]}")
                with open(of, encoding="utf-8") as fh:
                    return json.load(fh)
        headers = {"Accept": "application/json",
                   "Authorization": "Bearer " + secret_from_env(self.cfg.get("token_env"), "bedrock api key")}
        return post_json(self.url(), body, headers, self.cfg.get("timeout", 60))

    def embed(self, texts):
        out = []
        for n, body in self.bodies(list(texts)):
            data = self._invoke(body)
            vecs = data["embeddings"] if "embeddings" in data else [data.get("embedding")]
            if isinstance(vecs, dict):                      # cohere v3 "embeddings": {"float": [...]}
                vecs = vecs.get("float", [])
            if len(vecs) != n or any(v is None for v in vecs):
                raise RuntimeError(f"expected {n} embeddings, got {len(vecs)}")
            out.extend([float(x) for x in v] for v in vecs)
        return out


def embed(texts, cfg):
    return Embedder(cfg).embed(texts)
