# API Pull

Pull every page of a paginated JSON API into JSONL, resumably, and prove it with a manifest.

**Technology:** Python 3.9+ (standard library only: `urllib`, `ssl`, `json`)

## Why

Answers *"did we get every record from that API, exactly once, and can we prove it?"*

Every new source starts as "just call the API". After that come the 429s, the token that expires halfway
through, the run that dies on page 340 of 600, the TLS-inspecting proxy, and the question from audit about
which records were loaded and when. This tool handles all of those without asking anyone to approve a new
package:

- **Four pagination styles**: page number, offset/limit, cursor (taken from the response body), and the
  RFC 8288 `Link: <...>; rel="next"` header.
- **Auth from env var names**. The config holds the *name* of the variable, never its value. Supports a
  header (`Authorization: Bearer ...`, or any header and scheme) or a query parameter.
- **Retries**: on 429/5xx/network errors. It uses `Retry-After` when the server sends it (seconds or an
  HTTP date). Otherwise it uses exponential backoff with jitter, capped at `retry.max_sleep_s`. A 4xx other
  than 429 fails immediately, because retrying a 403 only makes noise.
- **Checkpoint after every page**. `--resume` continues from the next page. Records written after the last
  checkpoint (a crash mid-page) are truncated first, so a resume never duplicates.
- **Manifest**: pages, records, sha256 of `data.jsonl`, started/finished, `complete`, `stop_reason`.
- **Redacted request log**: secret-looking query params and the secret values themselves become `***`.
  Credentials embedded in a URL are dropped.
- **Fixture record/replay**: `--record` saves live responses (without secrets); `--fixtures` replays
  them without network access, for tests, demos and air-gapped review.

## Usage

```bash
export SOURCE_API_TOKEN=...            # the config names this variable; it never holds the value

# smoke test: one page only (checkpoint kept)
python api_pull.py pull --config api.json --out landing/items --max-pages 1

# carry on from where it stopped
python api_pull.py pull --config api.json --out landing/items --resume

# behind a TLS-inspecting proxy
python api_pull.py pull --config api.json --out landing/items --ca-bundle /etc/ssl/corp-ca.pem

# capture fixtures once, then replay offline forever
python api_pull.py pull --config api.json --out /tmp/x --record fixtures/
python api_pull.py pull --config api.json --out /tmp/y --fixtures fixtures/

# re-verify a landed file against its manifest (exit 1 on mismatch)
python api_pull.py manifest --out landing/items
```

Try it with no network access: `python api_pull.py pull --config api-pull.example.json --out out --fixtures fixtures`.

### Inputs

| Key / flag | Meaning |
|---|---|
| `base_url` | endpoint, `http(s)://` |
| `params` | fixed query params |
| `headers` | fixed headers. A secret-looking header name with a literal value is rejected (exit 2). |
| `auth` | `{"env": NAME, "header": "Authorization", "scheme": "Bearer"}` or `{"env": NAME, "query_param": "api_key"}`. A list of these is also accepted; `"optional": true` skips one when its variable is unset. |
| `pagination.style` | `page` \| `offset` \| `cursor` \| `link` \| `none` |
| `pagination.*` | `page_param`, `size_param`, `page_size`, `start_page`, `total_pages_path`, `offset_param`, `limit_param`, `cursor_param`, `cursor_path` (dotted, e.g. `meta.next_cursor`) |
| `records_path` | dotted path to the record list in the body (empty means the body is the list) |
| `retry` | `max_attempts` (5), `backoff_base_s` (1.0), `max_sleep_s` (60) |
| `timeout_s`, `ca_bundle` | socket timeout; PEM bundle (also `--ca-bundle`) |
| `--max-pages N` | stop after N pages in this run |
| `--resume` | continue from `checkpoint.json` |
| `--fixtures DIR` / `--record DIR` | replay without network / save live responses |

## Output

In `--out`:

| File | Contents |
|---|---|
| `data.jsonl` | one record per line, keys sorted, so identical input gives identical bytes |
| `manifest.json` | `pages`, `records`, `sha256`, `started_at`, `finished_at`, `complete`, `stop_reason` (`exhausted` or `max_pages`), `mode` |
| `checkpoint.json` | next request state; present only while a pull is incomplete |
| `requests.log` | `time status redacted-url attempt=N [wait=Xs retry-after]` |

Exit codes: 0 complete or stopped at `--max-pages`, 1 request failed after retries or manifest mismatch,
2 bad config.

## Notes

- Paging stops when a page is empty, when a page is shorter than `page_size`, when `total_pages_path` is
  reached, when there is no next cursor, or when there is no `rel="next"` link. If the API pads its last page,
  set `total_pages_path`.
- Offset pagination over a table that changes during the pull can skip or repeat rows. Prefer cursor
  pagination, or filter on a fixed `updated_since` window and dedupe downstream by key.
- A fixture file name is a hash of the path plus the non-secret query params. Recorded fixtures keep only
  the `Link` header and never the auth header.
- The tests start a local `http.server` on `127.0.0.1`. They cover all four pagination styles, a 429 with
  `Retry-After: 0`, a 403 that is not retried, max-pages plus resume after a simulated crash, log
  redaction, and record/replay.
- Not handled: OAuth token refresh flows. Mint the token outside this tool (via the approved CLI) and
  export it to the named variable.
