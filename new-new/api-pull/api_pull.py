#!/usr/bin/env python3
"""api_pull.py - pull every page of a paginated JSON API into JSONL, resumably, with a manifest.

Answers "did we get every record from that API, exactly once, and can we prove it?": the pull walks
the API's pagination (page number, offset, cursor or Link header), writes each record as one JSONL
line, checkpoints after every page so a killed run resumes where it stopped, and finishes with a
manifest (pages, records, sha256 of the output, started/finished, complete flag).

Usage:
    python api_pull.py pull --config api.json --out <dir> [--max-pages N] [--resume]
                            [--fixtures <dir>] [--record <dir>] [--ca-bundle <pem>]
    python api_pull.py manifest --out <dir>          # re-verify data.jsonl against its manifest

Inputs:
    --config      JSON (see api-pull.example.json): base_url, params, headers, auth (env var NAMES
                  only), pagination {style: page|offset|cursor|link, ...}, records_path, retry.
    --out         output folder: data.jsonl, checkpoint.json, manifest.json, requests.log
    --max-pages   stop after N pages this run (checkpoint kept; --resume continues)
    --resume      continue from checkpoint.json instead of starting over
    --fixtures    replay mode: answer every request from <dir>/<sha>.json; no network at all
    --record      save every live response into <dir> so it can be replayed offline later
    --ca-bundle   PEM bundle for a corporate TLS-inspecting proxy (or config "ca_bundle")

Outputs:
    data.jsonl     one JSON record per line, appended page by page
    checkpoint.json  next request state + counts, rewritten after each page
    manifest.json  pages, records, sha256, started_at, finished_at, complete, stop_reason
    requests.log   one line per request: time, status, redacted URL, attempt, wait

Exit codes: 0 pull complete (or stopped at --max-pages), 1 request failed after retries or manifest
mismatch, 2 bad config/input. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import hashlib
import json
import os
import random
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SECRET_KEYS = re.compile(r"(token|key|secret|password|passwd|auth|signature|sig|credential)", re.I)
LINK_NEXT = re.compile(r'<([^>]+)>\s*;[^,]*rel="?next"?', re.I)
RETRY_STATUS = {429, 500, 502, 503, 504}


class ConfigError(Exception):
    pass


class PullError(Exception):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_config(path: str) -> dict:
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read config {path}: {e}")
    if not str(cfg.get("base_url", "")).startswith(("http://", "https://")):
        raise ConfigError("base_url must start with http:// or https://")
    style = cfg.setdefault("pagination", {}).setdefault("style", "page")
    if style not in ("page", "offset", "cursor", "link", "none"):
        raise ConfigError(f"unknown pagination style: {style}")
    if style == "cursor" and not cfg["pagination"].get("cursor_path"):
        raise ConfigError("cursor pagination needs pagination.cursor_path")
    for k, v in cfg.get("headers", {}).items():
        if SECRET_KEYS.search(k) and not str(v).startswith("<"):
            raise ConfigError(f"header {k} looks like a secret; put it under auth with an env var name")
    return cfg


def dig(obj, path: str):
    """Dotted path lookup: 'data.items' -> obj['data']['items']. Empty path -> obj."""
    if not path:
        return obj
    for part in path.split("."):
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


def redact_url(url: str, extra: set) -> str:
    parts = urllib.parse.urlsplit(url)
    q = [(k, "***" if (SECRET_KEYS.search(k) or k in extra) else v)
         for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)]
    netloc = parts.netloc.split("@")[-1]
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, urllib.parse.urlencode(q), ""))


def auth_headers(cfg: dict, env=None) -> tuple:
    """Return (headers, query_params, secret_values). Values come from env vars named in config."""
    env = os.environ if env is None else env
    headers, params, secrets = {}, {}, []
    for a in cfg.get("auth", []) if isinstance(cfg.get("auth"), list) else [cfg["auth"]] if cfg.get("auth") else []:
        name = a.get("env")
        if not name:
            raise ConfigError("auth entry needs 'env' (the NAME of an environment variable)")
        val = env.get(name)
        if val is None:
            if a.get("optional"):
                continue
            raise ConfigError(f"environment variable {name} is not set")
        secrets.append(val)
        if a.get("query_param"):
            params[a["query_param"]] = val
        else:
            scheme = a.get("scheme", "Bearer")
            headers[a.get("header", "Authorization")] = f"{scheme} {val}".strip() if scheme else val
    return headers, params, secrets


def fixture_key(url: str) -> str:
    """Fixture file name for a URL: sha256 of the URL with secret params removed, so a fixture
    recorded with a real token replays without one."""
    parts = urllib.parse.urlsplit(url)
    q = sorted((k, v) for k, v in urllib.parse.parse_qsl(parts.query) if not SECRET_KEYS.search(k))
    canon = f"{parts.path}?{urllib.parse.urlencode(q)}"
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


def retry_after_seconds(value) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
        return max(0.0, (when - dt.datetime.now(dt.timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


class Client:
    def __init__(self, cfg, log, fixtures=None, record=None, ca_bundle=None, sleep=time.sleep, rng=None):
        self.cfg, self.log, self.fixtures, self.record, self.sleep = cfg, log, fixtures, record, sleep
        r = cfg.get("retry", {})
        self.max_attempts = int(r.get("max_attempts", 5))
        self.base = float(r.get("backoff_base_s", 1.0))
        self.max_sleep = float(r.get("max_sleep_s", 60.0))
        self.timeout = float(cfg.get("timeout_s", 30))
        self.rng = rng or random.Random()
        ca = ca_bundle or cfg.get("ca_bundle")
        self.ctx = ssl.create_default_context(cafile=ca) if ca else ssl.create_default_context()
        self.headers, self.auth_params, self.secrets = auth_headers(cfg) if not fixtures else ({}, {}, [])
        self.redact_names = set(self.auth_params)

    def _scrub(self, text: str) -> str:
        for s in self.secrets:
            if s:
                text = text.replace(s, "***")
        return text

    def _once(self, url):
        if self.fixtures:
            p = Path(self.fixtures) / f"{fixture_key(url)}.json"
            if not p.exists():
                raise PullError(f"no fixture for {redact_url(url, self.redact_names)} (expected {p.name})")
            f = json.loads(p.read_text(encoding="utf-8"))
            return f["status"], {k.lower(): v for k, v in f.get("headers", {}).items()}, json.dumps(f["body"]).encode()
        req = urllib.request.Request(url, headers={"Accept": "application/json", **self.cfg.get("headers", {}),
                                                   **self.headers})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ctx) as resp:
                status, hdrs, body = resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as e:
            status, hdrs, body = e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
            e.close()
        if self.record and status == 200:
            Path(self.record).mkdir(parents=True, exist_ok=True)
            keep = {k: v for k, v in hdrs.items() if k == "link"}
            (Path(self.record) / f"{fixture_key(url)}.json").write_text(json.dumps(
                {"url": redact_url(url, self.redact_names), "status": status, "headers": keep,
                 "body": json.loads(body)}, indent=1), encoding="utf-8")
        return status, hdrs, body

    def get(self, url):
        for attempt in range(1, self.max_attempts + 1):
            err, wait = None, None
            try:
                status, hdrs, body = self._once(url)
            except (urllib.error.URLError, OSError, ValueError) as e:
                status, hdrs, body, err = 0, {}, b"", self._scrub(str(e))
            if status == 200:
                self.log(f"{now()} 200 {redact_url(url, self.redact_names)} attempt={attempt}")
                try:
                    return json.loads(body), hdrs
                except ValueError as e:
                    raise PullError(f"response is not JSON: {e}")
            if status and status not in RETRY_STATUS:
                self.log(f"{now()} {status} {redact_url(url, self.redact_names)} attempt={attempt} fatal")
                raise PullError(f"HTTP {status} for {redact_url(url, self.redact_names)}")
            ra = retry_after_seconds(hdrs.get("retry-after"))
            wait = ra if ra is not None else self.base * (2 ** (attempt - 1)) + self.rng.uniform(0, self.base)
            wait = min(wait, self.max_sleep)
            self.log(f"{now()} {status or 'ERR'} {redact_url(url, self.redact_names)} attempt={attempt} "
                     f"wait={wait:.2f}s{' retry-after' if ra is not None else ''}{' ' + err if err else ''}")
            if attempt < self.max_attempts:
                self.sleep(wait)
        raise PullError(f"gave up after {self.max_attempts} attempts: {redact_url(url, self.redact_names)}")


def build_url(cfg, state, auth_params):
    if state.get("next_url"):
        url = state["next_url"]
        if auth_params:
            sep = "&" if "?" in url else "?"
            url += sep + urllib.parse.urlencode(auth_params)
        return url
    p = cfg["pagination"]
    params = dict(cfg.get("params", {}))
    style = p["style"]
    size = p.get("page_size")
    if style == "page":
        params[p.get("page_param", "page")] = state["page"]
        if size:
            params[p.get("size_param", "per_page")] = size
    elif style == "offset":
        params[p.get("offset_param", "offset")] = state["offset"]
        params[p.get("limit_param", "limit")] = size or 100
    elif style == "cursor" and state.get("cursor"):
        params[p.get("cursor_param", "cursor")] = state["cursor"]
    elif style in ("cursor", "link") and size:
        params[p.get("size_param", "limit")] = size
    params.update(auth_params)
    return cfg["base_url"] + ("?" + urllib.parse.urlencode(params) if params else "")


def advance(cfg, state, body, hdrs, n):
    """Return the next state, or None when the last page has been read."""
    p = cfg["pagination"]
    style, size = p["style"], p.get("page_size")
    if style == "none" or n == 0:
        return None
    if style == "page":
        total = dig(body, p.get("total_pages_path", "")) if p.get("total_pages_path") else None
        if (size and n < size) or (total is not None and state["page"] >= int(total)):
            return None
        return {**state, "page": state["page"] + 1}
    if style == "offset":
        if n < (size or 100):
            return None
        return {**state, "offset": state["offset"] + n}
    if style == "cursor":
        cur = dig(body, p["cursor_path"])
        return {**state, "cursor": cur} if cur else None
    m = LINK_NEXT.search(hdrs.get("link", ""))
    if not m:
        return None
    nxt = urllib.parse.urljoin(cfg["base_url"], m.group(1))
    q = [(k, v) for k, v in urllib.parse.parse_qsl(urllib.parse.urlsplit(nxt).query) if not SECRET_KEYS.search(k)]
    nxt = urllib.parse.urlunsplit(urllib.parse.urlsplit(nxt)._replace(query=urllib.parse.urlencode(q)))
    return {**state, "next_url": nxt}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    if path.exists():
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def pull(cfg, out: Path, max_pages=None, resume=False, fixtures=None, record=None, ca_bundle=None,
         sleep=time.sleep, rng=None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    data, ckpt, man = out / "data.jsonl", out / "checkpoint.json", out / "manifest.json"
    logf = (out / "requests.log").open("a", encoding="utf-8")
    log = lambda line: (logf.write(line + "\n"), logf.flush())
    try:
        if resume and ckpt.exists():
            cp = json.loads(ckpt.read_text(encoding="utf-8"))
            state, pages, records, started = cp["state"], cp["pages"], cp["records"], cp["started_at"]
            # Truncate any records written after the last checkpoint (a crash mid-page) so a resume
            # never duplicates a page.
            if not data.exists():
                raise PullError("checkpoint exists but data.jsonl is missing; start without --resume")
            with data.open("rb+") as f:
                f.truncate(cp["bytes"])
        else:
            p = cfg["pagination"]
            state = {"page": int(p.get("start_page", 1)), "offset": 0, "cursor": None, "next_url": None}
            pages = records = 0
            started = now()
            data.write_bytes(b"")
        client = Client(cfg, log, fixtures, record, ca_bundle, sleep, rng)
        run_pages, reason = 0, "exhausted"
        while state is not None:
            if max_pages is not None and run_pages >= max_pages:
                reason = "max_pages"
                break
            body, hdrs = client.get(build_url(cfg, state, client.auth_params))
            recs = dig(body, cfg.get("records_path", "")) if isinstance(body, dict) else body
            if not isinstance(recs, list):
                raise PullError(f"records_path {cfg.get('records_path')!r} did not resolve to a list")
            with data.open("a", encoding="utf-8", newline="\n") as f:
                for r in recs:
                    f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
            pages, records, run_pages = pages + 1, records + len(recs), run_pages + 1
            state = advance(cfg, state, body, hdrs, len(recs))
            write_json(ckpt, {"state": state, "pages": pages, "records": records, "started_at": started,
                              "bytes": data.stat().st_size})
        complete = state is None
        m = {"source": redact_url(cfg["base_url"], set()), "pages": pages, "records": records,
             "sha256": sha256_file(data), "started_at": started, "finished_at": now(), "complete": complete,
             "stop_reason": reason, "mode": "fixtures" if fixtures else "live"}
        write_json(man, m)
        if complete and ckpt.exists():
            ckpt.unlink()
        return m
    finally:
        logf.close()


def verify_manifest(out: Path) -> list:
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    problems = []
    if sha256_file(out / "data.jsonl") != m["sha256"]:
        problems.append("sha256 mismatch")
    with (out / "data.jsonl").open(encoding="utf-8") as f:
        n = sum(1 for line in f if line.strip())
    if n != m["records"]:
        problems.append(f"record count {n} != manifest {m['records']}")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pull")
    p.add_argument("--config", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--max-pages", type=int)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--fixtures")
    p.add_argument("--record")
    p.add_argument("--ca-bundle")
    m = sub.add_parser("manifest")
    m.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "manifest":
            probs = verify_manifest(Path(a.out))
            print("ok" if not probs else "\n".join(probs))
            return 1 if probs else 0
        cfg = load_config(a.config)
        res = pull(cfg, Path(a.out), a.max_pages, a.resume, a.fixtures, a.record, a.ca_bundle)
        print(json.dumps(res, indent=2))
        return 0
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    except (PullError, OSError, KeyError, ValueError) as e:
        print(f"pull failed: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
