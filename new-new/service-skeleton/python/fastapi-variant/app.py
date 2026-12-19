"""app.py - OPTIONAL FastAPI sketch of the service-skeleton contract. Not run or tested here.

Answers "when a framework is approved, what does the same contract look like on it?". The stdlib
service (../service.py) is the tested reference; this keeps the identical endpoints and JSON shapes
so smoke probes, HEALTHCHECKs and contract-check specs do not change when you switch.

Run:  uvicorn app:app --host 0.0.0.0 --port 8080 --timeout-graceful-shutdown 10
"""
import os
import time
import uuid
import re
from typing import Callable, Dict, List

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

CID_OK = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
TP = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")
VERSION = {k: os.environ.get("SERVICE_" + k.upper(), d) for k, d in
           (("name", "example-service"), ("version", "0.0.0"), ("commit", "unknown"), ("build_time", "unknown"))}
CHECKS: Dict[str, Callable[[], bool]] = {"config_loaded": lambda: True}
STATE = {"draining": False}
ITEMS: Dict[int, dict] = {}

app = FastAPI(title=VERSION["name"], version=VERSION["version"])


class ItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")      # unknown field -> 422 (map to 400 below)
    name: str = Field(min_length=1, max_length=100)
    quantity: int = Field(default=0, ge=0)
    tags: List[str] = Field(default_factory=list, max_length=20)


@app.middleware("http")
async def correlation(request: Request, call_next):
    cid = request.headers.get("x-correlation-id", "").strip()
    if not CID_OK.match(cid):
        m = TP.match(request.headers.get("traceparent", "").strip().lower())
        cid = m.group(1) if m else uuid.uuid4().hex
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = cid
    return response


@app.exception_handler(RequestValidationError)
async def as_400(request: Request, exc: RequestValidationError):
    return JSONResponse({"error": "invalid item", "errors": [str(e) for e in exc.errors()]}, status_code=400)


@app.on_event("shutdown")
async def drain():
    STATE["draining"] = True


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/readyz")
def readyz():
    results = []
    if STATE["draining"]:
        results.append({"name": "shutdown", "ok": False, "ms": 0.0, "detail": "draining"})
    for name, fn in CHECKS.items():
        t0 = time.perf_counter()
        try:
            ok, detail = bool(fn()), ""
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        results.append({"name": name, "ok": ok, "ms": round((time.perf_counter() - t0) * 1000, 2), "detail": detail})
    ok = all(r["ok"] for r in results)
    return JSONResponse({"status": "ready" if ok else "not_ready", "checks": results}, status_code=200 if ok else 503)


@app.get("/version")
def version():
    return VERSION


@app.get("/api/v1/items")
def list_items():
    return {"items": [ITEMS[k] for k in sorted(ITEMS)]}


@app.get("/api/v1/items/{item_id}")
def get_item(item_id: int):
    if item_id not in ITEMS:
        return JSONResponse({"error": "item not found"}, status_code=404)
    return ITEMS[item_id]


@app.post("/api/v1/items", status_code=201)
def post_item(item: ItemIn):
    new_id = max(ITEMS, default=0) + 1
    ITEMS[new_id] = {"id": new_id, **item.model_dump()}
    return ITEMS[new_id]
