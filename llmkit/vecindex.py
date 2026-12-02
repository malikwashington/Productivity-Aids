"""A flat float16 vector index in one append-only file, resumable after a crash.

Embedding a corpus is the slow, paid step, so a build that dies at item 90,000 should
not start again from zero. The file is written batch by batch and fsynced after each;
`build` scans what is there, cuts off a torn last batch, checks that the items already
written are the ones it is being given, and embeds only the rest.

    header   one JSON line: format, source fingerprint, embedder name, dims
    batch    <u32 rows> + JSON line [[item_id, group], ...] + rows*dims float16 (LE)
    end      <u32 0> + <u64 total items>

The header binds the vectors to the data they came from and the model that made them.
`open_index` refuses a file whose fingerprint or embedder differs from what the caller
expects (IndexMismatch, with a `reason`), because scores from a stale index or a
different model look just as plausible as right ones. It also refuses a file without
the end marker, which is either a build in progress or one that died.

`group` is any short label used to scope a search (a document, a tenant, a source);
`nearest(..., groups=[...])` skips whole batches that hold none of them.

Scores are dot products. Embedders in `llmkit.embed` return unit vectors, so they are
cosine similarities. A full scan per query: fine to a few million rows, not beyond.

Needs numpy, imported on first use. POSIX only (fcntl).
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import struct
import time
from itertools import islice

from . import fsio

__all__ = ["FORMAT", "IndexMismatch", "Index", "build", "open_index", "nearest"]

FORMAT = "llmkit-vecindex/1"

_ROWS = struct.Struct("<I")
_TOTAL = struct.Struct("<Q")
_MAX_HEADER = 1 << 16
_END = object()


def _numpy():
    try:
        import numpy
    except ImportError as exc:
        raise ImportError("llmkit.vecindex needs numpy: pip install numpy "
                          "(or pip install -r requirements.txt)") from exc
    return numpy


class IndexMismatch(Exception):
    """The index file cannot be used as asked. `reason` is one of:
    not_an_index, incomplete, source_changed, embedder_changed, dims_changed,
    items_changed."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


def _canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _header(source_fingerprint: str, embedder_name: str, dims: int) -> bytes:
    return _canonical({"format": FORMAT, "source": source_fingerprint,
                       "embedder": embedder_name, "dims": dims}) + b"\n"


def _parse_header(line: bytes) -> dict | None:
    if not line.endswith(b"\n"):
        return None
    try:
        meta = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if (not isinstance(meta, dict) or meta.get("format") != FORMAT
            or set(meta) != {"format", "source", "embedder", "dims"}
            or not isinstance(meta["source"], str) or not isinstance(meta["embedder"], str)
            or type(meta["dims"]) is not int or meta["dims"] < 1):
        return None
    return meta


def _scan(fh, dims: int):
    """Walk the batches after the header. Returns (batches, complete, good_end):
    batches is [(identities, payload_offset)], complete says the end marker is intact
    and last, good_end is the offset just past the last whole batch."""
    size = os.fstat(fh.fileno()).st_size
    batches, done = [], 0
    while True:
        start = fh.tell()
        raw = fh.read(_ROWS.size)
        if len(raw) != _ROWS.size:
            return batches, False, start
        rows, = _ROWS.unpack(raw)
        if rows == 0:
            complete = (fh.read(_TOTAL.size) == _TOTAL.pack(done) and fh.tell() == size)
            return batches, complete, start
        line = fh.readline()
        payload = fh.tell()
        if not line.endswith(b"\n") or payload + rows * dims * 2 > size:
            return batches, False, start
        try:
            identities = [tuple(pair) for pair in json.loads(line)]
        except (ValueError, TypeError, RecursionError):
            return batches, False, start
        if len(identities) != rows or any(len(pair) != 2 for pair in identities):
            return batches, False, start
        batches.append((identities, payload))
        fh.seek(payload + rows * dims * 2)
        done += rows


def _checkpoint(fh, header: bytes, dims: int):
    """Recorded (item_id, group) pairs and whether the file is finished. Rewrites the
    file when it is empty, a torn header, or an index bound to something else; refuses
    to touch a file that is not an index at all."""
    fh.seek(0)
    line = fh.readline(_MAX_HEADER)
    if line == header:
        batches, complete, good_end = _scan(fh, dims)
        if not complete:
            fh.seek(good_end)
            fh.truncate()
        return [pair for identities, _ in batches for pair in identities], complete
    # Only an index (or the torn start of this one) is ours to overwrite. Anything else
    # is probably a mis-aimed path, and truncating it would destroy someone's file.
    if not header.startswith(line) and _parse_header(line) is None:
        raise IndexMismatch("not_an_index", f"refusing to overwrite {fh.name}")
    fh.seek(0)
    fh.truncate()
    fh.write(header)
    fh.flush()
    os.fsync(fh.fileno())
    return [], False


def _identity(item, position):
    try:
        item_id, group, text = item
    except (TypeError, ValueError):
        raise ValueError(f"item {position} is not an (item_id, group, text) triple") from None
    if not isinstance(item_id, str):
        raise ValueError(f"item {position}: item_id must be a str, not {type(item_id).__name__}")
    if not (group is None or isinstance(group, str)
            or (isinstance(group, int) and not isinstance(group, bool))):
        raise ValueError(f"item {position}: group must be a str, int or None")
    return (item_id, group), text


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(items, out_path: str, embedder, source_fingerprint: str, batch: int = 256,
          progress=None) -> dict:
    """Embed `items` into the index at `out_path`, resuming a partial file if present.

    `items` is an iterable of (item_id, group, text): item_id a str, group a str, int
    or None. On resume the first N items are not re-embedded, so the caller must pass
    the same items in the same order; the ids and groups already in the file are
    compared against them and any difference raises IndexMismatch("items_changed")
    without writing. A file bound to another fingerprint, embedder or dims is
    rebuilt from scratch. A finished file is only verified.

    `source_fingerprint` is the caller's hash of whatever the items were read from.
    `progress(done, total)` is called after each batch; total is None when `items` has
    no len(). Holds an exclusive flock on the file and raises fsio.SingleWriterBusy if
    another build has it.

    Returns {"items", "groups", "resumed_from", "embedded", "dims", "embedder",
    "source_fingerprint", "bytes", "index_sha256", "seconds"}."""
    np = _numpy()
    started = time.monotonic()
    if not isinstance(batch, int) or isinstance(batch, bool) or batch < 1:
        raise ValueError(f"batch must be a positive int, not {batch!r}")
    if not isinstance(source_fingerprint, str) or not source_fingerprint:
        raise ValueError("source_fingerprint must be a non-empty str")
    dims, name = int(embedder.dims), str(embedder.name)
    header = _header(source_fingerprint, name, dims)
    total = len(items) if hasattr(items, "__len__") else None

    fsio.assert_write_allowed(out_path)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    # Append mode: every write lands at the end, which after a truncate is exactly
    # where the next batch belongs.
    with open(out_path, "a+b") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise fsio.SingleWriterBusy(f"another build holds {out_path}") from exc
        recorded, finished = _checkpoint(fh, header, dims)
        groups = {group for _, group in recorded}

        stream = iter(items)
        for position, expected in enumerate(recorded):
            item = next(stream, _END)
            if item is _END:
                raise IndexMismatch("items_changed", f"the file holds {len(recorded)} "
                                    f"items but only {position} were passed")
            got, _ = _identity(item, position)
            if got != expected:
                raise IndexMismatch("items_changed", f"item {position} is {got!r} but "
                                    f"the file has {expected!r}; pass the same items "
                                    "in the same order, or delete the index")
        done = len(recorded)
        if finished:
            if next(stream, _END) is not _END:
                raise IndexMismatch("items_changed", f"the finished index holds {done} "
                                    "items but more were passed; delete it to rebuild")
        else:
            while True:
                chunk = list(islice(stream, batch))
                if not chunk:
                    break
                pairs, texts = [], []
                for offset, item in enumerate(chunk):
                    pair, text = _identity(item, done + offset)
                    pairs.append(pair)
                    texts.append(text)
                vectors = embedder.embed(texts, "passage")
                if (not isinstance(vectors, np.ndarray) or vectors.dtype != np.float32
                        or vectors.shape != (len(chunk), dims)):
                    raise ValueError(f"{name}.embed returned {type(vectors).__name__} "
                                     f"not float32 of shape ({len(chunk)}, {dims})")
                payload = vectors.astype("<f2")
                if not np.isfinite(payload).all():
                    raise ValueError(f"{name}.embed returned values that are not finite "
                                     "in float16 (|x| > 65504, NaN or inf)")
                fh.write(_ROWS.pack(len(chunk)) + _canonical([list(p) for p in pairs])
                         + b"\n" + payload.tobytes())
                fh.flush()
                os.fsync(fh.fileno())
                done += len(chunk)
                groups.update(group for _, group in pairs)
                if progress is not None:
                    progress(done, total)
            fh.write(_ROWS.pack(0) + _TOTAL.pack(done))
            fh.flush()
            os.fsync(fh.fileno())
        size = os.fstat(fh.fileno()).st_size
        sha = _sha256(out_path)

    return {"items": done, "groups": len(groups), "resumed_from": len(recorded),
            "embedded": done - len(recorded), "dims": dims, "embedder": name,
            "source_fingerprint": source_fingerprint, "bytes": size,
            "index_sha256": sha, "seconds": round(time.monotonic() - started, 3)}


class Index:
    """An open, finished index. Use as a context manager or call close().

    Attributes: path, embedder (name), dims, source_fingerprint, count, sha256."""

    def __init__(self, path, fh, meta, batches, sha256):
        self.path = path
        self._fh = fh
        self._batches = batches
        self.embedder = meta["embedder"]
        self.dims = meta["dims"]
        self.source_fingerprint = meta["source"]
        self.count = sum(len(identities) for identities, _ in batches)
        self.sha256 = sha256

    def close(self) -> None:
        self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def open_index(path: str, source_fingerprint: str | None = None,
               embedder=None) -> Index:
    """Open a finished index, refusing it with IndexMismatch when it does not match.

    `embedder` may be an embedder (name and dims are both checked) or a name string.
    Pass the fingerprint of the data you are about to resolve results against: an
    index built from an older copy returns ids that may now mean something else."""
    fh = open(path, "rb")
    try:
        meta = _parse_header(fh.readline(_MAX_HEADER))
        if meta is None:
            raise IndexMismatch("not_an_index", path)
        batches, complete, _ = _scan(fh, meta["dims"])
        if not complete:
            raise IndexMismatch("incomplete", f"{path} has no end marker: a build is "
                                "running or died; run build again to finish it")
        if source_fingerprint is not None and source_fingerprint != meta["source"]:
            raise IndexMismatch("source_changed", f"index built from {meta['source']}, "
                                f"expected {source_fingerprint}")
        if embedder is not None:
            name = embedder if isinstance(embedder, str) else embedder.name
            if name != meta["embedder"]:
                raise IndexMismatch("embedder_changed", f"index built with "
                                    f"{meta['embedder']}, expected {name}")
            if not isinstance(embedder, str) and int(embedder.dims) != meta["dims"]:
                raise IndexMismatch("dims_changed", f"index has {meta['dims']} dims, "
                                    f"embedder has {embedder.dims}")
        return Index(path, fh, meta, batches, _sha256(path))
    except BaseException:
        fh.close()
        raise


def nearest(index: Index, vector, groups=None, n: int = 100) -> list:
    """The `n` best (item_id, score) pairs, highest score first; equal scores are
    ordered by item_id so a result list is reproducible. `groups` limits the search to
    items whose group is in it; an empty collection matches nothing."""
    np = _numpy()
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise ValueError(f"n must be a non-negative int, not {n!r}")
    vector = np.asarray(vector)
    if vector.shape != (index.dims,):
        raise ValueError(f"vector has shape {vector.shape}, index needs ({index.dims},)")
    vector = vector.astype(np.float32, copy=False)
    if not np.isfinite(vector).all():
        raise ValueError("vector has NaN or inf; scores would not be ordered")
    scope = None if groups is None else set(groups)
    if n == 0 or (scope is not None and not scope):
        return []

    fd = index._fh.fileno()
    pairs = []
    for identities, offset in index._batches:
        if scope is not None and not any(group in scope for _, group in identities):
            continue
        size = len(identities) * index.dims * 2
        # pread leaves the shared file position alone, so threads can search at once.
        stored = np.frombuffer(os.pread(fd, size, offset), dtype="<f2")
        stored = stored.reshape(len(identities), index.dims).astype(np.float32)
        # Elementwise sum rather than a matmul: BLAS may reduce differently by batch
        # shape, and an index built with another batch size should score identically.
        scores = np.sum(stored * vector, axis=1)
        pairs.extend((item_id, float(score))
                     for (item_id, group), score in zip(identities, scores)
                     if scope is None or group in scope)
    pairs.sort(key=lambda pair: (-pair[1], pair[0]))
    return pairs[:n]
