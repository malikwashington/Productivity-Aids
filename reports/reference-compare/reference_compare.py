r"""Compare a report output with a reference extract and log every difference for classification.

Answers "does the new report return what the old one did?": row counts, keys only on one side, duplicate keys,
cell-by-cell value differences on matched keys, and per-column numeric sums. Every difference is a row in the
diffs CSV with a `classification` column to fill in (logic | timing | data) and a `note`. Pass the filled-in
file back with --classified and its tags carry over to the same differences on the next run. The `key` column joins key parts with "|", writing \\ and \| for a backslash
or pipe inside a part and shortening a key over 500 characters to its first 400 plus a sha256; `key_format` (2) marks
that. A file from before key_format is matched on the plain "|" form only, and only when one difference has it. A tag carries
over only while both values of its difference are unchanged; if either value changes, the difference must be
classified again. A classification other than logic, timing or data is refused as bad input.

Usage:
    python reference_compare.py --actual new.csv --reference old.xlsx --keys order_id[,line_no] [options]

Options:
    --actual / --reference  .csv or .xlsx (first sheet, or --actual-sheet / --reference-sheet)
    --keys                  comma-separated key columns (actual-side names). Without keys the files are compared
                            as multisets of whole rows.
    --map REF=ACTUAL        reference header -> actual column, repeatable (headers otherwise match
                            case-insensitively, ignoring spaces and underscores)
    --ignore                comma-separated columns to leave out (e.g. load timestamps)
    --tolerance             numeric tolerance for cell and column-sum comparison (default 0)
    --out                   diffs CSV (default: reference_compare_diffs.csv)
    --classified            an earlier diffs CSV with classification / note filled in
    --max-diffs             cap on value-difference rows written (default 100000)

Values are normalised before comparing: trimmed, empty = NULL, numbers to 6 decimals (a comma is read as a
thousands separator only in groups of three, and a number with a leading zero such as 007 stays text),
Excel dates and ISO date-time strings to ISO with a midnight time dropped. Other date spellings
(e.g. 05/01/2024) are compared as text.

Exit code: 0 when there are no differences or every difference is classified, 1 when unclassified differences
remain, 2 on bad input (missing or empty file, unknown sheet, unreadable file, bad --map / --keys, a --classified
file with an unknown classification). Requires openpyxl only for .xlsx files.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

CLASSES = ("logic", "timing", "data")
NUM_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d*)?$")
LEADING_ZERO_RE = re.compile(r"^[+-]?0\d")   # 007, 0123: an ID or code, not a number
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(\.\d+)?$")
FIELDS = ["kind", "key", "key_format", "column", "actual", "reference", "classification", "note"]
KEY_FORMAT = "2"        # key column: parts joined with "|", "\\", "|" and "~" escaped, long keys shortened to a hash
KEY_MAX = 500


class InputError(Exception):
    """Bad input: main() reports it and exits 2, so that 1 keeps meaning "unclassified differences"."""


def is_number(s: str) -> bool:
    return bool(s) and bool(NUM_RE.match(s)) and not LEADING_ZERO_RE.match(s)


def norm_header(h: str) -> str:
    return re.sub(r"[\s_]+", "", (h or "").strip().lower())


def norm(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time() else v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    s = str(v).strip()
    if s.lower() in ("", "null", "none", "nan"):
        return ""
    t = s.replace(",", "") if THOUSANDS_RE.match(s) else s
    if is_number(t):
        try:
            d = Decimal(t).quantize(Decimal("0.000001"))
            return format(d.normalize(), "f") if d != 0 else "0"
        except InvalidOperation:
            return s
    m = DATE_RE.match(s)
    if m:
        return m.group(1) if m.group(2) == "00:00:00" and not (m.group(3) or "").strip(".0") else s
    return s


def as_num(s: str):
    try:
        return Decimal(s) if is_number(s) else None
    except InvalidOperation:
        return None


def read_table(path: Path, sheet: str | None) -> tuple[list[str], list[list]]:
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError:
            raise InputError(f"{path} is an Excel file: install openpyxl (python -m pip install openpyxl)")
        try:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        except Exception as e:  # noqa: BLE001 - corrupt or not really a workbook
            raise InputError(f"cannot read {path}: {e}")
        try:
            if sheet and sheet not in wb.sheetnames:
                raise InputError(f"no sheet '{sheet}' in {path}; sheets: {', '.join(wb.sheetnames)}")
            ws = wb[sheet] if sheet else wb.worksheets[0]
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    else:
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
        except (UnicodeDecodeError, csv.Error) as e:
            raise InputError(f"cannot read {path} as UTF-8 CSV: {e}")
    rows = [r for r in rows if any(c not in (None, "") for c in r)]
    if not rows:
        raise InputError(f"{path} is empty")
    header = ["" if h is None else str(h).strip() for h in rows[0]]
    return header, [[norm(c) for c in r] + [""] * (len(header) - len(r)) for r in rows[1:]]


def align(a_head, r_head, mapping: dict, ignore: set):
    """Pairs (actual index, reference index, column name) plus unmatched headers on each side."""
    a_idx = {norm_header(h): i for i, h in enumerate(a_head)}
    pairs, r_only, used = [], [], set()
    for j, h in enumerate(r_head):
        target = mapping.get(h, h)
        i = a_idx.get(norm_header(target))
        if i is None:
            r_only.append(h)
            continue
        if norm_header(a_head[i]) in ignore:
            continue
        pairs.append((i, j, a_head[i]))
        used.add(i)
    a_only = [h for i, h in enumerate(a_head) if i not in used and norm_header(h) not in ignore]
    return pairs, a_only, r_only


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--actual", type=Path, required=True)
    ap.add_argument("--reference", type=Path, required=True)
    ap.add_argument("--actual-sheet")
    ap.add_argument("--reference-sheet")
    ap.add_argument("--keys", default="")
    ap.add_argument("--map", action="append", default=[])
    ap.add_argument("--ignore", default="")
    ap.add_argument("--tolerance", type=Decimal, default=Decimal(0))
    ap.add_argument("--out", type=Path, default=Path("reference_compare_diffs.csv"))
    ap.add_argument("--classified", type=Path)
    ap.add_argument("--max-diffs", type=int, default=100_000)
    a = ap.parse_args(argv)
    try:
        return compare(a)
    except InputError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2


def join_key(parts) -> str:
    """Key column text: parts joined with "|", escaping "\\", "|" and "~" inside a part so distinct keys never collide.
    A key over KEY_MAX characters becomes its first 400 characters (never cut inside an escape), the marker
    "~sha256:" and the sha256 of the full text. Every "~" in a literal key is escaped, so the marker is the only bare
    "~" and a shortened key can never equal a literal one. The escape set, the marker and the 400/500 lengths are
    part of key format 2; changing any of them needs a new format number."""
    full = "|".join(str(p).replace("\\", "\\\\").replace("|", "\\|").replace("~", "\\~") for p in parts)
    if len(full) <= KEY_MAX:
        return full
    head = full[:400]
    if (len(head) - len(head.rstrip("\\"))) % 2:
        head = head[:-1]   # the cut fell between a backslash and the character it escapes
    return f"{head}~sha256:{hashlib.sha256(full.encode('utf-8')).hexdigest()}"


def legacy_key(d: dict) -> str:
    """The key column as versions before key_format wrote it: plain "|" join, whole rows cut at 500."""
    text = "|".join(d["_parts"])
    return text[:500] if d["kind"].startswith("row_only") else text


def read_classified(path: Path) -> dict:
    """Tags from an earlier diffs CSV, keyed on the difference and both of its values, whatever the key format.
    recon uses this; compare() uses read_classified_split so a legacy key is never read as a format 2 key."""
    tags, legacy = read_classified_split(path)
    return {**legacy, **tags}


def read_classified_split(path: Path) -> tuple:
    """(format 2 tags, legacy tags) from an earlier diffs CSV, each keyed on the difference and both values."""
    if not path.is_file():
        raise InputError(f"--classified file not found: {path}")
    tags, legacy, bad = {}, {}, []
    csv.field_size_limit(2 ** 27)   # a hand-edited note must not make the file unreadable
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not {"kind", "classification"} <= set(reader.fieldnames or []):
                raise InputError(f"{path} has no kind / classification columns; pass a diffs CSV written by this script")
            for line, r in enumerate(reader, start=2):
                label = (r.get("classification") or "").strip().lower()
                if not label:
                    continue
                if label not in CLASSES:
                    bad.append(f"line {line}: '{r['classification']}'")
                    continue
                key = tuple(r.get(f) or "" for f in ("kind", "key", "column", "actual", "reference"))
                fmt = (r.get("key_format") or "").strip()
                if fmt not in ("", KEY_FORMAT):
                    raise InputError(f"{path} line {line}: unknown key_format '{fmt}'; re-run to write a fresh diffs CSV")
                (tags if fmt else legacy)[key] = (label, r.get("note") or "")
    except (UnicodeDecodeError, csv.Error) as e:
        raise InputError(f"cannot read {path} as UTF-8 CSV: {e}")
    if bad:
        raise InputError(f"unknown classification in {path} ({'; '.join(bad[:10])}"
                         + (f"; {len(bad) - 10} more" if len(bad) > 10 else "")
                         + f"); use {' | '.join(CLASSES)}")
    return tags, legacy


def compare(a) -> int:
    mapping = {}
    for m in a.map:
        if "=" not in m:
            print(f"[ERROR] --map needs REF=ACTUAL, got '{m}'", file=sys.stderr)
            return 2
        ref, act = m.split("=", 1)
        mapping[ref.strip()] = act.strip()
    ignore = {norm_header(c) for c in a.ignore.split(",") if c.strip()}

    a_head, a_rows = read_table(a.actual, a.actual_sheet)
    r_head, r_rows = read_table(a.reference, a.reference_sheet)
    pairs, a_only, r_only = align(a_head, r_head, mapping, ignore)
    if not pairs:
        print("[ERROR] no columns in common; use --map REF=ACTUAL", file=sys.stderr)
        return 2
    by_name = {norm_header(n): (i, j, n) for i, j, n in pairs}
    keys = [k.strip() for k in a.keys.split(",") if k.strip()]
    missing = [k for k in keys if norm_header(k) not in by_name]
    if missing:
        print(f"[ERROR] key column(s) not in both files: {', '.join(missing)}", file=sys.stderr)
        return 2
    kp = [by_name[norm_header(k)] for k in keys]
    vp = [p for p in pairs if p not in kp]

    diffs: list[dict] = []
    for h in a_only:
        diffs.append({"kind": "column_only_in_actual", "column": h})
    for h in r_only:
        diffs.append({"kind": "column_only_in_reference", "column": h})
    if len(a_rows) != len(r_rows):
        diffs.append({"kind": "row_count", "actual": len(a_rows), "reference": len(r_rows)})

    if keys:
        def index(rows, side):
            out, dup = {}, Counter()
            for r in rows:
                k = tuple(r[i if side == "a" else j] for i, j, _ in kp)
                if k in out:
                    dup[k] += 1
                out.setdefault(k, r)
            return out, dup
        a_map, a_dup = index(a_rows, "a")
        r_map, r_dup = index(r_rows, "r")
        for side, dup in (("actual", a_dup), ("reference", r_dup)):
            for k, n in dup.items():
                diffs.append({"kind": f"duplicate_key_in_{side}", "_parts": k, side: n + 1})
        for k in a_map.keys() - r_map.keys():
            diffs.append({"kind": "key_only_in_actual", "_parts": k})
        for k in r_map.keys() - a_map.keys():
            diffs.append({"kind": "key_only_in_reference", "_parts": k})
        for k in sorted(a_map.keys() & r_map.keys()):
            ar, rr = a_map[k], r_map[k]
            for i, j, name in vp:
                av, rv = ar[i], rr[j]
                if av == rv:
                    continue
                an, rn = as_num(av), as_num(rv)
                if an is not None and rn is not None and abs(an - rn) <= a.tolerance:
                    continue
                diffs.append({"kind": "value", "_parts": k, "column": name, "actual": av, "reference": rv})
    else:
        sig = lambda r, side: tuple(r[i if side == "a" else j] for i, j, _ in pairs)  # noqa: E731
        ac, rc = Counter(sig(r, "a") for r in a_rows), Counter(sig(r, "r") for r in r_rows)
        for row, n in (ac - rc).items():
            diffs.append({"kind": "row_only_in_actual", "_parts": row, "actual": n})
        for row, n in (rc - ac).items():
            diffs.append({"kind": "row_only_in_reference", "_parts": row, "reference": n})

    sums = []
    for i, j, name in vp:
        avals = [as_num(r[i]) for r in a_rows]
        rvals = [as_num(r[j]) for r in r_rows]
        filled = [v for v in avals + rvals if v is not None]
        nonempty = [r[i] for r in a_rows if r[i]] + [r[j] for r in r_rows if r[j]]
        if not filled or len(filled) < len(nonempty):
            continue   # not a numeric column
        sa, sr = sum(v for v in avals if v is not None), sum(v for v in rvals if v is not None)
        sums.append((name, sa, sr))
        if abs(sa - sr) > a.tolerance:
            diffs.append({"kind": "column_sum", "column": name, "actual": sa, "reference": sr})

    tags, legacy = read_classified_split(a.classified) if a.classified else ({}, {})
    for d in diffs:
        d["_legacy"] = legacy_key(d) if "_parts" in d else ""
        d["key"] = join_key(d.pop("_parts")) if "_parts" in d else ""
        d["key_format"] = KEY_FORMAT
    # A legacy tag (no key_format) matches only the plain "|" form, and only when one current difference has it.
    shared = Counter(tuple(str(d.get(f, "")) if f != "key" else d["_legacy"]
                           for f in ("kind", "key", "column", "actual", "reference")) for d in diffs)
    used = set()
    for d in diffs:
        k = tuple(str(d.get(f, "")) for f in ("kind", "key", "column", "actual", "reference"))
        lk = (k[0], d["_legacy"], *k[2:])
        if k in tags:
            d["classification"], d["note"] = tags[k]
            used.add(("2", k))
        elif lk in legacy and shared[lk] == 1:
            d["classification"], d["note"] = legacy[lk]
            used.add(("1", lk))
        else:
            d["classification"], d["note"] = "", ""
    if len(used) < len(tags) + len(legacy):
        print(f"[INFO] {len(tags) + len(legacy) - len(used):,} earlier classification(s) not carried over: the difference is gone "
              "or one of its values changed", file=sys.stderr)

    # The verdict is computed over every difference; only the CSV is limited.
    kinds = Counter(d["kind"] for d in diffs)
    by_class = Counter(d["classification"] or "unclassified" for d in diffs)
    n_val = kinds.get("value", 0)
    written, n_written_val = [], 0
    for d in diffs:
        if d["kind"] == "value":
            if n_written_val >= a.max_diffs:
                continue
            n_written_val += 1
        written.append(d)
    if n_val > a.max_diffs:
        print(f"[WARN] {n_val:,} value differences; wrote the first {a.max_diffs:,} (--max-diffs); "
              f"the verdict counts all {n_val:,}", file=sys.stderr)

    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(written)

    print(f"Rows: actual {len(a_rows):,}, reference {len(r_rows):,}"
          + ("" if len(a_rows) == len(r_rows) else "  <-- differ"))
    print(f"Columns compared: {len(pairs)}" + (f" on key {', '.join(keys)}" if keys else " (whole rows, no key)")
          + (f"; only in actual: {', '.join(a_only)}" if a_only else "") + (f"; only in reference: {', '.join(r_only)}" if r_only else ""))
    for name, sa, sr in sums:
        print(f"  sum {name}: actual {sa}, reference {sr}" + ("" if abs(sa - sr) <= a.tolerance else "  <-- differ"))
    if not diffs:
        print("RESULT: match (no differences)")
        return 0
    print("Differences: " + ", ".join(f"{k} {v:,}" for k, v in kinds.most_common()))
    print("Classification: " + ", ".join(f"{k} {v:,}" for k, v in by_class.most_common()))
    print(f"Diffs written to {a.out}; fill in classification ({' | '.join(CLASSES)}) and note, then re-run with --classified")
    unclassified = by_class.get("unclassified", 0)
    print("RESULT: " + (f"{unclassified:,} unclassified differences" if unclassified else "all differences classified"))
    return 1 if unclassified else 0


if __name__ == "__main__":
    sys.exit(main())
