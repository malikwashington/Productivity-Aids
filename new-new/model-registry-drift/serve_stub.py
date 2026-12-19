#!/usr/bin/env python3
"""serve_stub.py - DEMO ONLY. A tiny /predict endpoint over a pickle-free, pure-Python model.

Answers "can I show the register -> verify -> serve loop end to end in five minutes, on a laptop,
with nothing installed?". It is not a production server: single-threaded http.server, no auth, no
TLS, binds to 127.0.0.1 by default. Use it to demo the contract and to smoke-test callers.

The model is a JSON file (never a pickle, so loading it cannot execute code):

    {"type": "linear", "link": "logistic" | "identity",
     "features": ["f1", "f2"], "weights": [0.5, -1.2], "bias": 0.1}

On start it prints the model file's sha256, so it can be fed to
`model_registry.py verify --deployed-hash`. GET /health returns that hash too.

Usage:
    python serve_stub.py --model example/model.json [--host 127.0.0.1] [--port 8099]
    curl -s -X POST localhost:8099/predict -d '{"features": {"f1": 1, "f2": 0}}'

Inputs:  --model JSON model file as above.
Outputs: POST /predict {"features": {...}} or {"rows": [{...}, ...]} ->
         {"predictions": [...], "model_sha256": "...", "demo": true}; GET /health.
Exit codes: 0 clean shutdown, 2 bad model file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MAX_BODY = 1 << 20


class LinearModel:
    """The pure-Python model interface: predict(row: dict) -> float."""

    def __init__(self, spec: dict):
        if spec.get("type") != "linear":
            raise ValueError("only type 'linear' is supported by the demo")
        self.features = list(spec["features"])
        self.weights = [float(w) for w in spec["weights"]]
        if len(self.features) != len(self.weights):
            raise ValueError("features and weights differ in length")
        self.bias = float(spec.get("bias", 0.0))
        self.link = spec.get("link", "identity")
        if self.link not in ("identity", "logistic"):
            raise ValueError("link must be identity or logistic")

    def predict(self, row: dict) -> float:
        missing = [f for f in self.features if f not in row]
        if missing:
            raise KeyError(f"missing features: {', '.join(missing)}")
        z = self.bias + sum(w * float(row[f]) for f, w in zip(self.features, self.weights))
        return 1.0 / (1.0 + math.exp(-z)) if self.link == "logistic" else z


def load_model(path: str):
    raw = Path(path).read_bytes()
    return LinearModel(json.loads(raw.decode("utf-8"))), hashlib.sha256(raw).hexdigest()


def make_handler(model: LinearModel, sha: str):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # keep stdout clean; log to stderr
            sys.stderr.write("serve_stub: " + fmt % args + "\n")

        def do_GET(self):
            if self.path == "/health":
                return self._send(200, {"status": "ok", "model_sha256": sha, "demo": True})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/predict":
                return self._send(404, {"error": "not found"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send(400, {"error": "bad Content-Length"})
            if n > MAX_BODY:
                return self._send(413, {"error": "body too large"})
            try:
                payload = json.loads(self.rfile.read(n) or b"{}")
                rows = payload["rows"] if "rows" in payload else [payload["features"]]
                preds = [model.predict(r) for r in rows]
            except (ValueError, KeyError, TypeError) as exc:
                return self._send(400, {"error": str(exc)})
            self._send(200, {"predictions": preds, "model_sha256": sha, "demo": True})
    return Handler


def make_server(model_path: str, host: str = "127.0.0.1", port: int = 8099) -> HTTPServer:
    model, sha = load_model(model_path)
    srv = HTTPServer((host, port), make_handler(model, sha))
    srv.model_sha256 = sha
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="DEMO ONLY /predict stub")
    ap.add_argument("--model", required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8099)
    args = ap.parse_args(argv)
    try:
        srv = make_server(args.model, args.host, args.port)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: bad model: {exc}", file=sys.stderr)
        return 2
    print(f"DEMO ONLY - serving {args.model} sha256 {srv.model_sha256} on http://{args.host}:{srv.server_port}",
          file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
