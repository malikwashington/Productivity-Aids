# raw layer

Files exactly as delivered, append-only, never edited. Every feed has a contract in `contracts/`
(`schema_contract.py verify` before anything reads it). Tables: `raw_<feed>`. Synthetic examples come
from `tests/fixtures/synth-spec.json`; real data never lives in this repository.
