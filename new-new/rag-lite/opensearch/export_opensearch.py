#!/usr/bin/env python3
"""export_opensearch.py - export a rag-lite index as an OpenSearch k-NN mapping plus bulk NDJSON.

Answers "how do I load a reviewed rag-lite index into a managed search cluster unchanged?"
Document _id is the rag-lite chunk id, so a citation means the same passage in both places.

Usage:
    python opensearch/export_opensearch.py --index rag.sqlite --out-dir out [--os-index rag-chunks]

Outputs (nothing is sent anywhere):
    mapping.json   index body: knn enabled, knn_vector (hnsw, cosinesimil) when vectors exist
    bulk.ndjson    {"index": {...}} / document line pairs, newline-terminated
    Load it yourself, e.g.:
        curl -XPUT  "https://<opensearch-endpoint>/rag-chunks" -H "Content-Type: application/json" --data-binary @mapping.json
        curl -XPOST "https://<opensearch-endpoint>/_bulk" -H "Content-Type: application/x-ndjson" --data-binary @bulk.ndjson

Exit codes: 0 written, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import rag_lite  # noqa: E402

INDEX_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,254}$")


def mapping(dim) -> dict:
    props = {"chunk_id": {"type": "keyword"}, "sha256": {"type": "keyword"}, "source": {"type": "keyword"},
             "heading": {"type": "text"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"},
             "meta": {"type": "object", "dynamic": True}, "content": {"type": "text"}}
    body = {"settings": {"index": {"knn": bool(dim)}}, "mappings": {"properties": props}}
    if dim:
        props["embedding"] = {"type": "knn_vector", "dimension": int(dim),
                              "method": {"name": "hnsw", "space_type": "cosinesimil", "engine": "lucene"}}
    return body


def export(index, out_dir, os_index="rag-chunks") -> dict:
    if not INDEX_NAME.match(os_index):
        raise rag_lite.ConfigError("OpenSearch index name must be lower-case [a-z0-9_-]")
    con = rag_lite.open_index(index)
    try:
        dim = rag_lite.get_meta(con, "embed_dim", "")
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "mapping.json").write_text(json.dumps(mapping(dim), indent=2) + "\n", encoding="utf-8")
        n = 0
        with open(out / "bulk.ndjson", "w", encoding="utf-8", newline="\n") as fh:
            for r in rag_lite.iter_export_rows(con):
                doc = {"chunk_id": r["chunk_id"], "sha256": r["sha256"], "source": r["source"], "heading": r["heading"],
                       "start_line": r["start_line"], "end_line": r["end_line"], "meta": r["meta"], "content": r["text"]}
                if dim and r["embedding"]:
                    doc["embedding"] = [round(x, 7) for x in r["embedding"]]
                fh.write(json.dumps({"index": {"_index": os_index, "_id": r["chunk_id"]}}) + "\n")
                fh.write(json.dumps(doc, sort_keys=True) + "\n")
                n += 1
        return {"docs": n, "dim": int(dim) if dim else None, "os_index": os_index, "out_dir": str(out)}
    finally:
        con.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="export a rag-lite index for OpenSearch (not executed)")
    ap.add_argument("--index", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--os-index", default="rag-chunks")
    a = ap.parse_args(argv)
    try:
        res = export(a.index, a.out_dir, a.os_index)
    except rag_lite.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
