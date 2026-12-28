"""vertex/adapter.py - Anthropic models on Google Cloud Vertex AI (rawPredict) for llm_client.

build_request(Request, cfg) -> (url, headers, body)    parse_response(json) -> Response

cfg keys used:
    project_id     required
    region         default "global" (host aiplatform.googleapis.com); else <region>-aiplatform.googleapis.com
    token_env      env var NAME holding an OAuth access token, or
    token_command  argv list run WITHOUT a shell, e.g. ["gcloud", "auth", "print-access-token"]
    model_map      optional {neutral-model: vertex-model-id}

Body is the Messages API body without `model`, plus anthropic_version "vertex-2023-10-16".
"""
import importlib.util
import os
import subprocess
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _anthropic():
    spec = importlib.util.spec_from_file_location("llm_adapter_anthropic_for_vertex",
                                                  str(_HERE.parent / "anthropic" / "adapter.py"))
    mod = importlib.util.module_from_spec(spec)
    mod.Response, mod.norm_usage, mod.LLMError = Response, norm_usage, LLMError  # noqa: F821
    mod.read_key, mod.ConfigError = read_key, ConfigError  # noqa: F821
    spec.loader.exec_module(mod)
    return mod


_A = _anthropic()


def bearer_token(cfg):
    env = cfg.get("token_env")
    if env and os.environ.get(env):
        return os.environ[env].strip()
    cmd = cfg.get("token_command")
    if cmd:
        if not isinstance(cmd, list):
            raise LLMError("vertex: token_command must be an argv list (no shell)")  # noqa: F821
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=True)
        except (OSError, subprocess.SubprocessError) as e:
            raise LLMError(f"vertex: token_command failed: {e.__class__.__name__}")  # noqa: F821
        tok = out.stdout.strip()
        if tok:
            return tok
    raise LLMError("vertex: no token (set cfg.token_env or cfg.token_command)")  # noqa: F821


def build_request(req, cfg):
    project = cfg.get("project_id")
    if not project:
        raise LLMError("vertex: cfg.project_id is required")  # noqa: F821
    region = cfg.get("region", "global")
    host = "aiplatform.googleapis.com" if region == "global" else f"{region}-aiplatform.googleapis.com"
    host = cfg.get("endpoint_host", host)
    model = (cfg.get("model_map") or {}).get(req.model, req.model)
    url = (f"https://{host}/v1/projects/{project}/locations/{region}"
           f"/publishers/anthropic/models/{model}:rawPredict")
    body = _A.body_for(req, include_model=False)
    body["anthropic_version"] = cfg.get("vertex_anthropic_version", "vertex-2023-10-16")
    headers = {"Authorization": f"Bearer {bearer_token(cfg)}", "content-type": "application/json"}
    return url, headers, body


def parse_response(js):
    r = _A.parse_response(js)
    r.provider = "vertex"
    return r
