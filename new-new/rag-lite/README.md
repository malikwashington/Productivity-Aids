# RAG Lite

A single-database-file SQLite retrieval index with stable chunk-hash citations, a citation-checked `answer`, and
retrieval evals.

**Technology:** Python 3.9+ (standard library plus the kit's `llmkit` lib, found by name, for the offline embedder and RRF; SQLite FTS5 used when the build has it)

## Why

Answers *"which passages of our own documents support this answer, and did the model cite only
those?"*

Retrieval-augmented answers usually fail in two quiet ways. The first is that a citation points at
"chunk 17", and chunk 17 is a different passage after the next re-index. The second is that the
model cites something it was never shown, or cites nothing at all, and nobody checks. This tool
closes both gaps:

- **Stable ids.** A chunk id is the first 16 hex characters of `sha256(normalised content)`, where
  normalising means NFC plus whitespace collapsed. Re-indexing, moving a file or reflowing a
  paragraph keeps the id. Changing a word changes it. An unchanged section keeps its id when a
  sibling section is edited.
- **One file.** Chunks, BM25 postings, the optional FTS5 table and the optional vectors all live in
  one SQLite file. You can hash it, attach it to a change record, and `verify` it later.
- **Citations are checked, not trusted.** `answer` exits 1 when the model cites nothing, or cites an
  id that was not in the retrieved set.
- **Retrieval is measured.** `eval-retrieval` scores labelled queries with recall@k and MRR, and
  fails a threshold in CI. Labels that point at ids no longer in the index are reported as stale,
  because a stale label hides regressions.

Nothing needs a vector database or a model to work. The built-in `hashing` embedder is
deterministic, fully offline feature hashing. Real embedding models plug in through vendor folders.

## Usage

```bash
# build / refresh (unchanged files are skipped by sha256; --prune drops files no longer present)
python rag_lite.py index --index rag.sqlite --path docs --config rag-lite.json

# retrieve: auto = hybrid (BM25 + vectors, reciprocal-rank fusion) when vectors exist, else lexical
python rag_lite.py query --index rag.sqlite --q "how long are raw extracts kept" -k 5
python rag_lite.py query --index rag.sqlite --q "export approval" --filter domain=policy --filter "source=policies/*"
python rag_lite.py query --index rag.sqlite --q "..." --mode lexical --engine bm25 --json

# answer through an injected client; exit 1 if uncited or cites an id that was not retrieved
python rag_lite.py answer --index rag.sqlite --q "who approves a restricted export" --client-config client.json

# integrity (hashes, postings, df, refs, FTS rows, vectors) + staleness against the source folder
python rag_lite.py verify --index rag.sqlite --path docs --config rag-lite.json

# retrieval quality gate for CI
python rag_lite.py eval-retrieval --index rag.sqlite --labels labels.jsonl -k 5 --min-recall 0.8 --min-mrr 0.5
```

Try it on the bundled sample: `--path example/docs --config rag-lite.example.json`, then
`eval-retrieval --labels example/labels.jsonl -k 3`. The label ids are stable, which is the point.

### Inputs

| Flag / file | Meaning |
|---|---|
| `--path` | file or folder to index (repeatable). Sources are recorded relative to the folder given. |
| `--config` | copy `rag-lite.example.json`. It sets `chunking` sizes, `include`/`exclude` globs, `tags` (glob to metadata, used by `--filter`) and `embedder`. |
| `--mode` (index) | `auto` (by extension) \| `markdown` \| `text` \| `csv` \| `code` |
| `--mode` (query) | `auto` \| `lexical` \| `vector` \| `hybrid` |
| `--engine` | `auto` (FTS5 if present) \| `bm25` (pure Python over stored postings) \| `fts5` |
| `--filter key=value` | metadata filter (repeatable, AND); the value is an fnmatch glob. Keys: `source`, `mode`, `ext`, `heading`, `row`, plus your tags. |
| `--client-config` | passed unchanged to the sibling `../llm-client` `Client.from_config`. Alternatively, `{"python": "file.py:factory"}` returns any object with `.call(Request)`. See `client.example.json`. |
| `--labels` | JSONL or JSON list of `{"id"?, "query", "relevant": [chunk ids], "filters"?}` |

**Chunking modes**

| Mode | Splits on | Notes |
|---|---|---|
| markdown | headings (`#`..`######`), then paragraphs | Each chunk starts with its heading path (`Doc > Section`). A `#` inside a code fence is not a heading. Paragraph packing is capped at `max_chars` with an `overlap_chars` tail. |
| text | paragraphs | same packing and overlap; an oversized paragraph is split by words |
| csv | rows | each row becomes `header: value` lines; `csv_rows_per_chunk` groups rows; `row` metadata |
| code | top-level `def`/`class`/`function`/`CREATE`... | windows of `code_max_lines` with `code_overlap_lines`; small neighbours are merged |

**Embedders** (`embedder` in the config, recorded in the index so `query` uses the same one)

| Config | Where | Transport |
|---|---|---|
| `{"type": "hashing", "dim": 256}` | built in | none (offline) |
| `{"vendor": "ollama", ...}` | `ollama/embed_adapter.py` | `POST /api/embed` on loopback |
| `{"vendor": "openai-compatible", ...}` | `openai-compatible/` | `POST {base_url}/embeddings`; gateways, vLLM, LiteLLM |
| `{"vendor": "azure-openai", ...}` | `azure-openai/` | deployment `/embeddings?api-version=`; `api-key` or Entra bearer from env |
| `{"vendor": "vertex", ...}` | `vertex/` | publisher model `:predict`; token from `gcloud auth print-access-token` via env |
| `{"vendor": "bedrock", ...}` | `bedrock/` | `invoke-model` over urllib with an API-key bearer, or `"transport": "cli"` via `aws bedrock-runtime invoke-model` |

Each adapter exposes `Embedder(cfg).embed(texts) -> list[list[float]]` and `embed(texts, cfg)`.
Secrets come from env var **names** in the config. Plain `http://` is refused except to loopback.

**Exporters** (these write files only and never connect to anything)

```bash
python pgvector/export_pgvector.py     --index rag.sqlite --out-dir out/pg --table rag_chunks
python opensearch/export_opensearch.py --index rag.sqlite --out-dir out/os --os-index rag-chunks
```

`pgvector/` writes `schema.sql` (the extension, a table with `vector(dim)`, an HNSW cosine index and
a GIN index on `meta`), plus `chunks.tsv` in COPY text format and `load.sql` with its `\copy` line.
`opensearch/` writes `mapping.json` (`knn_vector` with hnsw and cosinesimil) and `bulk.ndjson`. In
both, the document id is the rag-lite chunk id, so a citation stays valid after the move.

## Output

- `index` prints `{"files_indexed", "files_unchanged", "files_removed", "chunks_added", "chunks_removed", "vectors_written"}`.
- `query` prints the rank, `[chunk-id]`, score, `source:start-end`, the heading path and a snippet.
  With `--json` you also get `lexical_rank`, `vector_rank`, `also_in` (other files with identical
  content) and the full text.
- `answer` prints the answer and its citations, then `FAIL: no citations` or `FAIL: cited ids that
  were not retrieved: [...]`. With `--json` you get the question, answer, retrieved ids, citations,
  unknown citations and `ok`.
- `verify` prints `OK` / `FAIL` lines for the SQLite `integrity_check` and for each of these:
  - every chunk id matches its content hash;
  - token counts and postings match the text;
  - document frequencies;
  - `n_chunks`;
  - dangling refs, orphan chunks and file chunk counts;
  - FTS rows;
  - vector dimension and unit norm;
  - with `--path`, files changed or deleted since they were indexed.
- `eval-retrieval` prints per-query recall and reciprocal rank, then `recall@k` and `mrr`, plus any
  `STALE LABELS`.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | clean |
| 1 | an uncited or bad citation, an integrity failure, a metric below its threshold, or stale labels |
| 2 | bad input or config, a missing index, or an adapter or client failure (fail closed) |

**Index schema** (one SQLite file):

| Table | Holds |
|---|---|
| `meta` | settings |
| `files` | source, sha256, chunk count |
| `chunks` | id, sha256, text, token count |
| `refs` | where each chunk appears: source, ordinal, heading, lines, metadata JSON |
| `postings` | term, chunk, tf |
| `terms` | df |
| `fts` | FTS5 virtual table |
| `vectors` | little-endian float32 blobs, unit-normalised |

## Notes

- **BM25** uses k1 = 1.2, b = 0.75 and idf = ln(1 + (N - df + 0.5)/(df + 0.5)). The tokenizer
  lowercases `\w+`, drops a short stopword list, and also emits the parts of `snake_case` words.
  FTS5 uses its own tokenizer and BM25, so the two engines can order close results differently.
  Pin `--engine bm25` when you need identical results across SQLite builds.
- **Hybrid fusion and the hashing embedder come from `llmkit`**, a required module found through
  the registry (`llmkit.retrieval.rrf_scores`, `llmkit.embed.HashingEmbedder`). Fusion changed
  with the move: a chunk repeated within one list counts once, at its best rank, and ties break by
  rank in the first list, then the second, not by chunk id. The embedder's vectors are unchanged.
- **Vectors** are brute-force cosine in pure Python. That is fine up to about 100k chunks at
  interactive speed. Past that, export to `pgvector/` or `opensearch/`.
- **Changing an embedder** (any change to the `embedder` block) re-embeds every chunk. Changing
  chunking settings re-chunks every file. Mixed vector dimensions are refused.
- **Duplicate content** across files is stored once. Its other locations are listed in `also_in`,
  and a filter passes if any location matches.
- The answer prompt tells the model to treat passages as data, not instructions. That reduces
  prompt injection from documents but does not prevent it. Pair it with a screening and
  red-team pack for untrusted corpora.
- Without `../llm-client`, use the `python` factory form of `--client-config`. A missing sibling
  is a clear exit 2, never a crash.
- **Not executed here:**
  - the five vendor adapters were tested only against a local 127.0.0.1 stub that mimics each
    API's request and response shape, never against the real services;
  - the Bedrock `cli` transport was not run;
  - the pgvector and OpenSearch output was not loaded into a real database or cluster.
