"""bedrock/adapter.py - Anthropic models on Amazon Bedrock (InvokeModel) for llm_client.

build_request(Request, cfg) -> (url, headers, body)   sign(url, headers, payload, cfg) -> headers
parse_response(json) -> Response                      sigv4(...) -> headers (stdlib hmac, no SDK)

cfg keys used:
    region            required, e.g. us-east-1
    model_map         optional {neutral-model: bedrock-model-id}; else "anthropic.<model>" is assumed
    endpoint          optional override (VPC endpoint), default https://bedrock-runtime.<region>.amazonaws.com
    aws_access_key_env / aws_secret_key_env / aws_session_token_env
                      env var NAMES (default AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN)

Body is the Messages API body without `model`, plus anthropic_version "bedrock-2023-05-31".
The response body has the same shape as the first-party API, so parsing is shared.
"""
import datetime as _dt
import hashlib
import hmac
import importlib.util
import os
import urllib.parse
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _anthropic():
    spec = importlib.util.spec_from_file_location("llm_adapter_anthropic_for_bedrock",
                                                  str(_HERE.parent / "anthropic" / "adapter.py"))
    mod = importlib.util.module_from_spec(spec)
    mod.Response, mod.norm_usage, mod.LLMError = Response, norm_usage, LLMError  # noqa: F821
    mod.read_key, mod.ConfigError = read_key, ConfigError  # noqa: F821
    spec.loader.exec_module(mod)
    return mod


_A = _anthropic()


def model_id(model, cfg):
    m = (cfg.get("model_map") or {}).get(model, model)
    if not m.startswith(("anthropic.", "global.", "us.", "eu.", "apac.", "arn:")):
        m = "anthropic." + m
    return m


def build_request(req, cfg):
    region = cfg.get("region")
    if not region:
        raise LLMError("bedrock: cfg.region is required")  # noqa: F821
    base = cfg.get("endpoint") or f"https://bedrock-runtime.{region}.amazonaws.com"
    url = f"{base.rstrip('/')}/model/{urllib.parse.quote(model_id(req.model, cfg), safe='')}/invoke"
    body = _A.body_for(req, include_model=False)
    body["anthropic_version"] = cfg.get("bedrock_anthropic_version", "bedrock-2023-05-31")
    return url, {"content-type": "application/json", "accept": "application/json"}, body


def sign(url, headers, payload, cfg):
    ak = os.environ.get(cfg.get("aws_access_key_env", "AWS_ACCESS_KEY_ID"))
    sk = os.environ.get(cfg.get("aws_secret_key_env", "AWS_SECRET_ACCESS_KEY"))
    tok = os.environ.get(cfg.get("aws_session_token_env", "AWS_SESSION_TOKEN"))
    if not ak or not sk:
        raise LLMError("bedrock: AWS access key / secret env vars are not set")  # noqa: F821
    return sigv4("POST", url, headers, payload, cfg["region"], "bedrock", ak, sk, tok)


def _hmac(key, msg):
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret_key, datestamp, region, service):
    k = _hmac(("AWS4" + secret_key).encode("utf-8"), datestamp)
    k = _hmac(k, region)
    k = _hmac(k, service)
    return _hmac(k, "aws4_request")


def sigv4(method, url, headers, payload, region, service, access_key, secret_key,
          session_token=None, amz_date=None):
    """AWS Signature Version 4. Returns a copy of headers plus x-amz-date, Authorization (and token).
    `amz_date` (YYYYMMDDTHHMMSSZ) is injectable so the signature is testable."""
    u = urllib.parse.urlsplit(url)
    amz_date = amz_date or _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    datestamp = amz_date[:8]
    payload = payload if isinstance(payload, (bytes, bytearray)) else (payload or "").encode("utf-8")
    payload_hash = hashlib.sha256(payload).hexdigest()
    h = {k.lower(): " ".join(str(v).strip().split()) for k, v in headers.items()}
    h["host"] = u.netloc
    h["x-amz-date"] = amz_date
    if session_token:
        h["x-amz-security-token"] = session_token
    signed = sorted(h)
    canonical_headers = "".join(f"{k}:{h[k]}\n" for k in signed)
    signed_headers = ";".join(signed)
    canonical_uri = urllib.parse.quote(u.path or "/", safe="/~")
    q = sorted(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
    canonical_query = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}"
                               for k, v in q)
    creq = "\n".join([method.upper(), canonical_uri, canonical_query, canonical_headers,
                      signed_headers, payload_hash])
    scope = f"{datestamp}/{region}/{service}/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                     hashlib.sha256(creq.encode("utf-8")).hexdigest()])
    sig = hmac.new(signing_key(secret_key, datestamp, region, service), sts.encode("utf-8"),
                   hashlib.sha256).hexdigest()
    out = dict(headers)
    out["x-amz-date"] = amz_date
    if session_token:
        out["x-amz-security-token"] = session_token
    out["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                            f"SignedHeaders={signed_headers}, Signature={sig}")
    return out


def parse_response(js):
    r = _A.parse_response(js)
    r.provider = "bedrock"
    return r
