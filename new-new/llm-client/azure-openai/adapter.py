"""azure-openai/adapter.py - Azure OpenAI chat completions with deployment-name routing, for llm_client.

build_request(Request, cfg) -> (url, headers, body)    parse_response(json) -> Response

cfg keys used:
    endpoint         required, e.g. https://<resource>.openai.azure.com
    deployments      {neutral-model: deployment-name}; else cfg.deployment; else the model name
    api_version      default 2024-10-21
    api_key_env      env var NAME for the `api-key` header, OR
    token_env        env var NAME holding an Entra ID bearer token (Authorization: Bearer ...)
    max_tokens_field default "max_tokens" (newer deployments may want "max_completion_tokens")

The body is the chat-completions body without `model` (the deployment selects the model).
Translation is shared with ../openai-compatible/adapter.py.
"""
import importlib.util
import os
import urllib.parse
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _oai():
    spec = importlib.util.spec_from_file_location("llm_adapter_oai_for_azure",
                                                  str(_HERE.parent / "openai-compatible" / "adapter.py"))
    mod = importlib.util.module_from_spec(spec)
    mod.Response, mod.norm_usage, mod.LLMError = Response, norm_usage, LLMError  # noqa: F821
    mod.read_key, mod.ConfigError = read_key, ConfigError  # noqa: F821
    spec.loader.exec_module(mod)
    return mod


_O = _oai()


def deployment_for(model, cfg):
    return (cfg.get("deployments") or {}).get(model) or cfg.get("deployment") or model


def build_request(req, cfg):
    endpoint = cfg.get("endpoint")
    if not endpoint:
        raise LLMError("azure-openai: cfg.endpoint is required")  # noqa: F821
    dep = urllib.parse.quote(deployment_for(req.model, cfg), safe="")
    ver = urllib.parse.quote(cfg.get("api_version", "2024-10-21"), safe="")
    url = f"{endpoint.rstrip('/')}/openai/deployments/{dep}/chat/completions?api-version={ver}"
    headers = {"content-type": "application/json"}
    if cfg.get("api_key_env") and os.environ.get(cfg["api_key_env"]):
        headers["api-key"] = read_key(cfg["api_key_env"], "azure-openai")  # noqa: F821 (injected)
    elif cfg.get("token_env") and os.environ.get(cfg["token_env"]):
        headers["Authorization"] = f"Bearer {read_key(cfg['token_env'], 'azure-openai')}"  # noqa: F821
    else:
        raise LLMError("azure-openai: set cfg.api_key_env or cfg.token_env to a populated env var")  # noqa: F821
    return url, headers, _O.build_body(req, cfg, include_model=False)


def parse_response(js):
    return _O.parse_response(js, provider="azure-openai")
