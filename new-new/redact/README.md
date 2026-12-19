# Redact

A single PII engine that both data pipelines and LLM prompts use. It can:

- detect PII
- redact it
- tokenize it
- put it back (rehydrate)

and it proves what it did with a manifest.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"does this file, prompt or extract contain personal data, and if it has to leave, has
every instance been replaced in a way we can prove?"*

Teams usually end up with two half-tools: a regex in the ETL job and a different regex in the
chatbot. They drift apart, and neither one can show what it caught. This tool is one detector set
with one manifest format, serving two jobs:

| Job | Subcommand | Mode |
|---|---|---|
| Gate a fixture folder or a log before it is committed or shared | `scan` | labels and counts only. **The value is never printed.** |
| Send a prompt to a model without the customer's details in it | `redact` then `rehydrate` | `placeholder`: `<EMAIL_1>`, plus a local vault |
| Copy a prod extract to a lower environment | `columns` | per column: drop, hmac, generalize, mask, fake... |
| Prove the detectors still work | `selftest` | precision and recall per detector |

`segregation-check` reads the `redaction_manifest.json` to prove that a prod→lower flow went
through redaction. The manifest records the profile hash, the input and output sha256 values, the
counts, and the source and target environments.

## Usage

```bash
# gate: exit 1 if anything is found; the report has labels, locations and counts, never values
python redact.py scan tests/fixtures/ --config redact.json --profile fixtures-gate --report scan.json

# LLM round trip: placeholders out, real values back in, vault stays on local disk
python redact.py redact --in prompt.txt --out prompt.safe.txt --vault .vault.json --manifest m.json
python redact.py rehydrate --in model_reply.txt --vault .vault.json --out reply.txt

# prod -> lower: classified columns get the action for their class
python redact.py columns --input extract.csv --out lower.csv --classes column_classes.csv \
                         --config redact.json --profile pipeline --source-env prod --target-env dev

python redact.py selftest
```

Library:

```python
from redact import redact_text, rehydrate, load_profile

profile = load_profile("redact.json", "llm")
safe, vault = redact_text(prompt, profile)        # vault: {"map": {"<EMAIL_1>": "..."}, "expires_at": ...}
answer = rehydrate(call_model(safe), vault)        # the model never saw the real values
```

### Inputs

| Flag | Meaning |
|---|---|
| `--config` / `--profile` | `redact.example.json` defines three profiles: `llm`, `pipeline` and `fixtures-gate`. Without `--config`, the built-in default is used: every detector, in placeholder mode. |
| `scan <paths>` | files or folders. `.csv`/`.tsv` are scanned per cell, `.json` per JSON path, `.jsonl` per line plus path, and everything else per line. Binary files are skipped. |
| `--classes` | `column_classes.csv` from `new stuff/column-classify/`. Each class maps to an action through `class_actions`. |
| `--vault` | the placeholder vault path. Your next `redact` call reuses it (while it is still valid), so `<EMAIL_1>` keeps its meaning across turns of a conversation. |

### Detectors

| Label | How |
|---|---|
| `EMAIL` | address shape. `icon@2x.png`-style asset names are excluded. |
| `PHONE` | `+CC` international, NANP `(555) 010-0199` / `555-010-0142`, and trunk-0 national `020 7946 0018`. Must have 8–15 digits. |
| `CARD` | 13–19 digits, network prefix 2–6, Luhn-valid |
| `IBAN` | ISO 7064 mod-97 check |
| `IPV4` / `IPV6` | `ipaddress` validation. A time such as `12:30:45` is not an address. |
| `NATIONAL_ID` | a generic 3-2-4 digit shape with no all-zero group. Add country-specific shapes as `custom`. |
| `DOB` | a date within 30 characters after `dob`, `d.o.b.`, `date of birth`, `birth date`, `born (on)` or `birthday` |
| `URL_CREDENTIALS` | `scheme://user:password@...`. The whole URL is replaced. |
| `PERSON` | full names from the `roster` file, one per line. Matching is whole-word and case-insensitive. |
| *custom* | `{"label": "EMPLOYEE_ID", "pattern": "..."}` |

Where matches overlap, the earliest one wins, then the longest. `allow` takes regexes that are
full-matched against a candidate. Use it for known-fake data such as `@example.com`, `555-01xx`,
`4111…` and the documentation IP ranges, so that a fixtures gate passes on fixtures that are
obviously fake.

### Modes and column actions

| Mode | `a.person@example.com` becomes | Reversible |
|---|---|---|
| `placeholder` | `<EMAIL_1>` (stable within a document and its vault) | yes, but only with the local vault, and only until its TTL expires |
| `token` | `EMAIL_3f9a0c1d2b4e` (HMAC-SHA256, `key_env`) | no. The same value gives the same token, so joins survive. |
| `mask` | `a***@***`; a card becomes `**** **** **** 1111` | no |

Column actions are:

- `keep`
- `drop`
- `mask`
- `hmac`
- `null`
- `generalize`, with `how` set to one of:
  - `year`: a date becomes its year
  - `month`
  - `zip3`: the first 3 digits
  - `prefix` with `n`
- `fake`, with `kind` set to one of:
  - `email`: `user.<hex>@example.com`
  - `phone`: `555-01xx`
  - `name`: from a list of placeholder names
  - `digits`: format-preserving
  - `text`
- `redact`: runs the text detectors inside a free-text cell. Its `mode` is `mask` or `token`.

`fake` output is deterministic per key.

How an action is chosen for each column:

1. An explicit `columns` entry wins.
2. Otherwise the column's classes are looked up in `class_actions`. When a column has several
   classes, the strictest action applies, in this order: `drop`, then `null`, then `hmac`, and so
   on.
3. A column that is classified but has no action is a **gap**. The run exits 1 and writes nothing.

## Output

- **scan** prints `FOUND <LABEL> x<count> <file> <location>` and writes the optional
  `--report` JSON (`by_label`, `findings`). It exits 1 on any finding.
- **redact** writes the redacted text (to `--out`, or stdout) and the vault, and prints the counts
  per label on stderr.
- **columns** writes the output CSV and `redaction_manifest.json`.
- **manifest** (`redact --manifest` and `columns`) records:
  - `kind: redaction-manifest`
  - the profile name, its sha256 and its detectors
  - the mode
  - `key_fingerprint`, which is an HMAC of a constant and does not reveal the key
  - the inputs and outputs, each with its sha256
  - counts per label or per `column:action`
  - `flow.source_env` and `flow.target_env`
- **selftest** prints a table per detector (tp, fp, fn, precision and recall). It exits 1 if any
  detector falls below `--min-precision` or `--min-recall` (default 0.95).

Exit codes:

- 0: clean.
- 1: something was found (`scan`), a column has no action (`columns`), or a detector is below
  threshold (`selftest`).
- 2: one of these:
  - bad input or config
  - token or hmac requested but the `key_env` variable is not set
  - an expired or invalid vault
  - placeholder mode without `--vault`

## Notes

- **The vault holds the raw values.** It is a local JSON file, created with mode 0600 where the OS
  supports that. It has `expires_at` and is never sent anywhere. Add `*.vault.json` to
  `.gitignore`. Once the vault expires, `rehydrate` refuses to use it. That is deliberate: a
  long-lived vault is just a second copy of the PII.
- Placeholders for `EMAIL` and `PERSON` are case-insensitive. `A.Person@…` and `a.person@…` share
  `<EMAIL_1>`, and rehydrating gives back the spelling seen first.
- `_tokenizer.py` is byte-identical to the copies in `sanitize`, `mask-clone` and `safe-extract`.
  With the same key, the same email produces the same `EMAIL_…` token in all four tools, so a
  token made in one joins to a token made in another.
- **A regex detector is a floor, not a ceiling.** It finds structured identifiers reliably and
  names only from a roster. It will miss a name that is not on the roster, an address written as
  prose, and identifiers that only context reveals. For LLM prompts, combine it with a minimal
  prompt: send the model only the fields it needs.
- Scan findings carry locations and counts so you can fix the file, but never the value. A gate
  report that quotes the PII it found has itself become a leak.
- `selftest` runs against a small built-in corpus. Before relying on a detector for a new data
  shape, add that shape to `SELFTEST`.
