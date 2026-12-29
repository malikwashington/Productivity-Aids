r"""Compare a report output with a reference extract and log every difference for classification.

Answers "does the new report return what the old one did?": row counts, keys only on one side, duplicate keys,
cell-by-cell value differences on matched keys, and per-column numeric sums. Every difference is a row in the
diffs CSV with a `classification` column to fill in (logic | timing | data) and a `note`. Pass the filled-in
file back with --classified and its tags carry over to the same differences on the next run.

The columns are kind, key, column, actual, reference, classification, note, key_format: the first seven in the
layout new-new/recon shares, key_format (2) last. The `key` column joins key parts with "|", writing \\, \| and \~
for a backslash, pipe or tilde inside a part and a bare ~ for an empty part, and shortens a key over 500 characters
to its first 400 plus "~sha256:" and a sha256. recon writes and reads the same format, so a tag made in either tool
carries to the other. When two reference columns are compared with one actual column, `column` names the
reference column too ("name (reference alias)"). A file from before key_format is matched on the plain "|" form
only. A tag is carried over only to as many differences with one identity as the earlier file tagged, and only while
both of its values are unchanged; if either value changes, the difference must be classified again. A classification
other than logic, timing or data is refused as bad input.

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
# The first seven are the layout recon shares; key_format is last so readers of those seven by position are unaffected.
FIELDS = ["kind", "key", "column", "actual", "reference", "classification", "note", "key_format"]
KEY_FORMAT = "2"        # key column: see join_key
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
    A None part (NULL, or an empty value where empty means NULL) is a bare "~", as in the rows lib's text rule, so a
    key of at most KEY_MAX characters is that rule's text for the same values. A longer key becomes its first 400
    characters (never cut inside an escape), the marker "~sha256:" and the sha256 of the full text. Every "~" inside a
    value is escaped, so a bare "~" is either a whole NULL part (followed by "|" or the end) or the marker, and a
    shortened key can never equal a literal one. The escape set, the NULL part, the marker and the 400/500 lengths
    are part of key format 2; changing any of them needs a new format number."""
    full = "|".join("~" if p is None else str(p).replace("\\", "\\\\").replace("|", "\\|").replace("~", "\\~")
                    for p in parts)
    if len(full) <= KEY_MAX:
        return full
    head = full[:400]
    if (len(head) - len(head.rstrip("\\"))) % 2:
        head = head[:-1]   # the cut fell between a backslash and the character it escapes
    return f"{head}~sha256:{hashlib.sha256(full.encode('utf-8')).hexdigest()}"


def legacy_key(kind: str, parts) -> str:
    """The key column as versions before key_format wrote it: plain "|" join, whole rows cut at 500."""
    text = "|".join("" if p is None else str(p) for p in parts)
    return text[:500] if kind.startswith("row_only") else text


def read_classified(path: Path) -> dict:
    """Tags from an earlier diffs CSV, keyed on the difference and both of its values, whatever the key format.
    recon uses this; compare() uses read_classified_split so a legacy key is never read as a format 2 key."""
    tags, legacy = read_classified_split(path)
    return {**legacy, **tags}


def read_classified_split(path: Path, rows_of: dict | None = None) -> tuple:
    """(format 2 tags, legacy tags) from an earlier diffs CSV, each keyed on the difference and both values.
    An identity held by more than one row of the file is taken only when every one of those rows carries the
    same classification: rows tagged differently, or tagged and untagged, leave it untaken, so it is never
    read as the tag of the one row that was meant (an older recon wrote two drill_capped rows of one identity).
    If rows_of is given it is filled with (format 2 or legacy, identity) -> how many rows of the file hold it."""
    if not path.is_file():
        raise InputError(f"--classified file not found: {path}")
    tags, legacy, bad = {}, {}, []
    labels_of = {}   # (format 2 or legacy, identity) -> the set of classifications its rows carry ("" = untagged)
    csv.field_size_limit(2 ** 27)   # a hand-edited note must not make the file unreadable
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not {"kind", "classification"} <= set(reader.fieldnames or []):
                raise InputError(f"{path} has no kind / classification columns; pass a diffs CSV written by this script")
            for line, r in enumerate(reader, start=2):
                label = (r.get("classification") or "").strip().lower()
                key = tuple(r.get(f) or "" for f in ("kind", "key", "column", "actual", "reference"))
                labels_of.setdefault((bool((r.get("key_format") or "").strip()), key), set()).add(label)
                if rows_of is not None:
                    ident_ = (bool((r.get("key_format") or "").strip()), key)
                    rows_of[ident_] = rows_of.get(ident_, 0) + 1
                if not label:
                    continue
                if label not in CLASSES:
                    bad.append(f"line {line}: '{r['classification']}'")
                    continue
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
    for (is_fmt2, key), labels in labels_of.items():
        if len(labels) > 1:
            (tags if is_fmt2 else legacy).pop(key, None)
    return tags, legacy


TAG_KEY = ("kind", "key", "column", "actual", "reference")


def carry_tags(diffs: list, classified) -> None:
    """Write each difference's key in format 2 and carry over the tags of an earlier diffs CSV (path or None).

    A difference names its key as `_parts`, a tuple of key values, or has no key. A format 2 tag matches on the
    difference and both values. A legacy tag (no key_format) matches on the key as the calling tool wrote it
    before key_format: `_legacy` when the difference carries one (recon sets it), else this tool's plain "|" form.
    A file's origin cannot be known, so each tool reads legacy rows in its own old format. Either kind of tag is
    carried over only when the current differences with that identity are no more than the earlier file's
    rows of it (every one of which carries the same tag): one classification never approves a difference that the
    earlier file did not hold. A legacy tag on a value or column_sum difference matches on the plain column name
    (`_legacy_column`), as before a second reference column was told apart by "(reference ...)".
    recon calls this too, so both tools read and write one format."""
    rows_of: dict = {}
    tags, legacy = read_classified_split(Path(classified), rows_of) if classified else ({}, {})
    plain_keys, plain_cols = [], []
    for d in diffs:
        plain_cols.append(d.pop("_legacy_column", None) or str(d.get("column", "")))
        parts = d.pop("_parts", None)
        old = d.pop("_legacy", None)
        if old is None:
            old = legacy_key(str(d.get("kind", "")), parts) if parts is not None else ""
        plain_keys.append(old)
        d["key"] = join_key(parts) if parts is not None else ""
        d["key_format"] = KEY_FORMAT

    def ident(d, key, column=None):
        rest = [str(d.get(f, "")) for f in TAG_KEY[2:]]
        if column is not None:
            rest[0] = column
        return (str(d.get("kind", "")), key, *rest)
    current = Counter(ident(d, d["key"]) for d in diffs)
    plain = Counter(ident(d, lk, pc) for d, lk, pc in zip(diffs, plain_keys, plain_cols))
    used, shared = set(), set()
    for d, plain_key, plain_col in zip(diffs, plain_keys, plain_cols):
        k, lk = ident(d, d["key"]), ident(d, plain_key, plain_col)
        tag = None
        if k in tags:
            if current[k] <= rows_of.get((True, k), 1):
                tag = tags[k]
                used.add(("2", k))
            else:
                shared.add(("2", k))
        elif lk in legacy:
            if plain[lk] <= rows_of.get((False, lk), 1):
                tag = legacy[lk]
                used.add(("1", lk))
            else:
                shared.add(("1", lk))
        if tag:
            d["classification"], d["note"] = tag
        else:
            d["classification"] = ""
            d.setdefault("note", "")
    if shared:
        print(f"[INFO] {len(shared):,} earlier classification(s) not carried over: each matches more than one current "
              "difference, so none of them takes it", file=sys.stderr)
    gone = len(tags) + len(legacy) - len(used) - len(shared)
    if gone:
        print(f"[INFO] {gone:,} earlier classification(s) not carried over: the difference is gone "
              "or one of its values changed", file=sys.stderr)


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
    # Two reference columns compared with one actual column (a --map onto a column that also matches by name) are
    # two differences: name each by its reference column too, so one classification cannot approve both.
    on_actual, ref_names = Counter(i for i, _, _ in vp), Counter(r_head)
    # A label must not equal a real column name, or a tag for that column would approve this one.
    taken = {name for _, _, name in vp}
    label = {}
    for i, j, name in vp:
        if on_actual[i] == 1:
            label[i, j] = name
            continue
        text = f"{name} (reference {r_head[j]})" if ref_names[r_head[j]] == 1 else f"{name} (reference column {j + 1})"
        while text in taken:
            text += f" [{j + 1}]"
        taken.add(text)
        label[i, j] = text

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
                diffs.append({"kind": "value", "_parts": k, "column": label[i, j], "_legacy_column": name,
                              "actual": av, "reference": rv})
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
        sums.append((label[i, j], sa, sr))
        if abs(sa - sr) > a.tolerance:
            diffs.append({"kind": "column_sum", "column": label[i, j], "_legacy_column": name,
                          "actual": sa, "reference": sr})

    for d in diffs:
        if "_parts" in d:
            d["_parts"] = tuple(p if p != "" else None for p in d["_parts"])   # an empty value is NULL here
    carry_tags(diffs, a.classified)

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
