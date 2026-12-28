# Redact

A single PII engine that both data pipelines and LLM prompts use. It can:

- detect PII
- redact it
- tokenize it
- put it back (rehydrate)

and it proves what it did with a manifest.

**Technology:** Python 3.9+ (standard library only). Depends on `column-actions`, `data-classes` and
`column-classify`, found by name through the registry.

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
| Copy a prod extract to a lower environment | `columns` | per column, the client policy's rule for `--destination` |
| Prove the detectors still work | `selftest` | precision and recall per detector |

`segregation-check` reads the `redaction_manifest.json` to prove that a prod→lower flow went
through redaction. The manifest records the destination, the policy version and hash, the profile
hash, the input and output sha256 values, the counts, and the source and target environments.

## Usage

```bash
# gate: exit 1 if anything is found; the report has labels, locations and counts, never values
python redact.py scan tests/fixtures/ --config redact.json --profile fixtures-gate --report scan.json

# LLM round trip: placeholders out, real values back in, vault stays on local disk
python redact.py redact --in prompt.txt --out prompt.safe.txt --vault .vault.json --manifest m.json
python redact.py rehydrate --in model_reply.txt --vault .vault.json --out reply.txt

# prod -> lower: each classified column gets its classes' dev_copy rule from the client policy
python redact.py columns --input extract.csv --out lower.csv --classes column_classes.csv \
                         --policy client-policy.json --destination dev_copy \
                         --config redact.json --profile pipeline --source-env prod --target-env dev

python redact.py selftest
```

Library:

```python
from redact import redact_text, redact_for, rehydrate, load_profile, load_policy

profile = load_profile("redact.json", "llm")
safe, vault = redact_text(prompt, profile)        # vault: {"map": {"<EMAIL_1>": "..."}, "expires_at": ...}
answer = rehydrate(call_model(safe), vault)        # the model never saw the real values

# by policy: each detected span gets its class's rule for the destination
safe, counts = redact_for(prompt, policy=load_policy("client-policy.json"), destination="llm")
```

`redact_for` looks up each span's class (table below) in the policy. `keep` leaves the span, `hmac`
writes its token and any other action writes `[<LABEL>]`. A class with no rule for the destination
fails closed: `[<LABEL>]`, also counted as `fail_closed:<class>`. Every class the profile's
detectors use is checked against the policy before the text is read; one the policy does not define
raises `PolicyError`.
`spans_for(text, policy=, destination=)` returns the same decisions as `(start, end, replacement)`
spans, in order, without the kept ones; `redact_for` is built on it.

### Inputs

| Flag | Meaning |
|---|---|
| `--config` / `--profile` | `redact.example.json` defines three profiles: `llm`, `pipeline` and `fixtures-gate`. Without `--config`, the built-in default is used: every detector, in placeholder mode. |
| `scan <paths>` | files or folders. `.csv`/`.tsv` are scanned per cell, `.json` per JSON path, `.jsonl` per line plus path, and everything else per line. Binary files are skipped. |
| `--policy` / `--destination` | `columns` only, both required. The client policy (`data-classes`) and one of its destinations: `dev_copy`, `release`, `message`, `llm`. |
| `--classes` | `column_classes.csv` written by `column-classify` under the same policy, read through column-classify's own reader. A file written under another policy exits 2 and names both hashes. |
| `--object` | `columns` only: the object the input extract is, to use only its rows of `--classes`. It needs `--classes` (exit 2 without), and an `--object` that matches no row exits 2, since a typo would leave every column unclassified. |
| `--vault` | the placeholder vault path. Your next `redact` call reuses it (while it is still valid), so `<EMAIL_1>` keeps its meaning across turns of a conversation. |

### Detectors

| Label | How | Class |
|---|---|---|
| `EMAIL` | address shape. `icon@2x.png`-style asset names are excluded. | `person_identifier` |
| `PHONE` | `+CC` international, NANP `(555) 010-0199` / `555-010-0142`, and trunk-0 national `020 7946 0018`. Must have 8–15 digits. | `person_identifier` |
| `CARD` | 13–19 digits, network prefix 2–6, Luhn-valid | `financial` |
| `IBAN` | ISO 7064 mod-97 check | `financial` |
| `IPV4` / `IPV6` | `ipaddress` validation. A time such as `12:30:45` is not an address. | `person_identifier` |
| `NATIONAL_ID` | a generic 3-2-4 digit shape with no all-zero group. Add country-specific shapes as `custom`. | `person_identifier` |
| `DOB` | a date within 30 characters after `dob`, `d.o.b.`, `date of birth`, `birth date`, `born (on)` or `birthday` | `person_identifier` |
| `URL_CREDENTIALS` | `scheme://user:password@...`. The whole URL is replaced. | `credential` |
| `PERSON` | full names from the `roster` file, one per line. Matching is whole-word and case-insensitive. | `person_identifier` |
| *custom* | `{"label": "EMPLOYEE_ID", "pattern": "...", "class": "person_identifier"}`. A custom detector without `class`, or reusing a built-in label, exits 2. | its `class` |

Where matches overlap, the earliest one wins, then the longest. `allow` takes regexes that are
full-matched against a candidate. Use it for known-fake data such as `@example.com`, `555-01xx`,
`4111…` and the documentation IP ranges, so that a fixtures gate passes on fixtures that are
obviously fake.

### Modes and column actions

| Mode | `a.person@example.com` becomes | Reversible |
|---|---|---|
| `placeholder` | `<EMAIL_1>` (stable within a document and its vault) | yes, but only with the local vault, and only until its TTL expires |
| `token` | `EMAIL_3f9a0c1d2b4e` (HMAC-SHA256, `key_env`) | no. The same value gives the same token, so joins survive. |
| `mask` | `********************` (column-actions' `mask`: every character, same length) | no |

Column actions are column-actions' vocabulary (see `libs/column-actions/README.md`): `keep`, `drop`,
`null`, `redact`, `mask`, `hmac`, `preserve`, `generalize` and `fake`. `date_shift` is refused
(exit 2). `{"action": "redact", "scope": "detected"}` runs the text detectors inside a free-text
cell, in the profile's mode, which must be `mask` or `token`. It replaces only what the detectors
find: anything they miss (a name, an address, an identifier with no detector) passes through unchanged.
Where a free-text column must not leak, use `drop`, `null` or a full `redact` instead.

How an action is chosen for each column, for `--destination`:

1. A column's recorded override for the destination (column-classify's
   `columns.<object>.<column>.overrides`) wins.
2. Otherwise the strictest rule among its classes in the policy wins.
3. `--object <name>` keeps only that object's rows of `--classes` (object equal to it, or ending
   `.<name>`). Without it, a column name that appears under several objects must resolve to the same
   action (and params) under each; if not, the run exits 2 naming the objects.
4. A class with no rule for the destination is a **gap**: it counts as `drop`, and the run exits 1
   and writes nothing. A class the policy does not define exits 2.
5. A column no pattern classified, or with no row in `--classes`, gets the policy's optional
   `unclassified` rule for the destination (data-classes README), and is kept without one.

The old profile keys `class_actions`, `columns` and `default_action` exit 2, naming where each moved.

## Output

- **scan** prints `FOUND <LABEL> x<count> <file> <location>` and writes the optional
  `--report` JSON (`by_label`, `findings`). It exits 1 on any finding.
- **redact** writes the redacted text (to `--out`, or stdout) and the vault, and prints the counts
  per label on stderr.
- **columns** writes the output CSV and `redaction_manifest.json`.
- **manifest** (`redact --manifest` and `columns`), written by column-actions' manifest writer,
  records:
  - `kind: redaction-manifest`
  - `destination` and `policy` (version and sha256); both null for `redact`, which takes no policy
  - the profile name, its sha256 and its detectors
  - the mode
  - `key_fingerprint`, which is an HMAC of a constant and does not reveal the key
  - the inputs and outputs, each with its sha256
  - counts per label or per `column:action`
  - `flow.source_env` and `flow.target_env`
  - for `columns`: each column's action and where it came from (`sources`: `class:<name>`,
    `override:<by>` or `unclassified`), and `classified`, the classes of each classified row keyed
    `<object>.<column>`
- **selftest** prints a table per detector (tp, fp, fn, precision and recall). It exits 1 if any
  detector falls below `--min-precision` or `--min-recall` (default 0.95).

Exit codes:

- 0: clean.
- 1: something was found (`scan`), a class has no rule for the destination (`columns`), or a detector is below
  threshold (`selftest`).
- 2: one of these:
  - bad input or config
  - token or hmac requested but the `key_env` variable is not set
  - an expired or invalid vault
  - placeholder mode without `--vault`
  - `columns`: a classes file written under another policy, a class the policy does not define, or
    an action redact cannot apply (`date_shift`)

## Notes

- **The vault holds the raw values.** It is a local JSON file, created with mode 0600 where the OS
  supports that. It has `expires_at` and is never sent anywhere. Add `*.vault.json` to
  `.gitignore`. Once the vault expires, `rehydrate` refuses to use it. That is deliberate: a
  long-lived vault is just a second copy of the PII.
- Placeholders for `EMAIL` and `PERSON` are case-insensitive. `A.Person@…` and `a.person@…` share
  `<EMAIL_1>`, and rehydrating gives back the spelling seen first.
- Tokens come from `column_actions.tokenizer`. With the same key, the same email produces the same
  `EMAIL_…` token as the other tools that tokenize, so a token made in one joins to a token made in
  another.
- **A regex detector is a floor, not a ceiling.** It finds structured identifiers reliably and
  names only from a roster. It will miss a name that is not on the roster, an address written as
  prose, and identifiers that only context reveals. For LLM prompts, combine it with a minimal
  prompt: send the model only the fields it needs.
- Scan findings carry locations and counts so you can fix the file, but never the value. A gate
  report that quotes the PII it found has itself become a leak.
- `selftest` runs against a small built-in corpus. Before relying on a detector for a new data
  shape, add that shape to `SELFTEST`.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `column-actions`, `data-classes` and `column-classify` by name.
