# FastAPI variant (OPTIONAL)

The same operational contract on FastAPI + uvicorn, for when a framework **has been approved**.

**Technology:** Python 3.9+, FastAPI, uvicorn (third-party, pinned)

## Why

Answers *"if we are allowed a framework later, what changes?"*: nothing outside the process. The
endpoints, JSON shapes and correlation header match `../service.py`, so probes, HEALTHCHECKs and
`contract-check` specs stay as they are. Until the approval lands, ship the stdlib service. ADR
"Use stdlib HTTP until a framework is approved" in `adr-log/seed/` records that decision.

## Usage

```bash
pip install --require-hashes -r requirements.txt    # add --hash lines from your approved mirror first
uvicorn app:app --host 0.0.0.0 --port 8080 --timeout-graceful-shutdown 10
python ../../service_skeleton.py conform --url http://127.0.0.1:8080
```

### Inputs

`SERVICE_NAME`, `SERVICE_VERSION`, `SERVICE_COMMIT`, `SERVICE_BUILD_TIME` environment variables.

## Output

HTTP on the uvicorn port; uvicorn's own access log (swap for log-kit's formatter for JSON lines).

## Notes

- **Not run or tested here**: the authoring environment has no third-party packages, by design.
- Gaps against the stdlib reference, deliberately left as a sketch: no fail-fast config object, no
  body size cap (put it on the reverse proxy or a middleware), JSON logs not wired, and validation
  errors come from pydantic so their wording differs.
- The pins are a coherent example set. Re-pin to what your approval covers and add hashes.
