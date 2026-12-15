#!/usr/bin/env python3
"""read-tabular.py - full-scan reader for xlsx/csv that refuses to silently under-read.

WHY: some xlsx exports declare a bogus used-range (`<dimension ref="A1">`). Streaming /
read_only readers trust it and return one cell, so a 1,800-row export looks "empty".
This tool:
  1. never trusts the declared xlsx dimension - it full-scans every cell;
  2. HARD-FAILS (exit 3) when a file is substantial on disk but parses to ~0 data rows;
  3. emits clean CSV on stdout, so it doubles as an xlsx -> csv converter.

USAGE:
  read-tabular.py <file.xlsx|file.csv|file.tsv> [--sheet NAME] [--min-bytes N] [--summary-only]
  stdout: header + all non-empty rows as CSV (suppressed with --summary-only)
  stderr: summary (rows x cols, header, under-read warning)
  EXIT: 0 ok | 2 usage/parse/dependency error | 3 suspected under-read
"""
import sys, os, csv, argparse

MIN_DATA_ROWS = 2          # < this many data rows on a substantial file == suspected under-read
DEFAULT_MIN_BYTES = 51200  # 50 KB: below this a file may legitimately be empty/tiny

def err(*a): print(*a, file=sys.stderr)

def hard_fail(path, size, rows, declared=None):
    err("")
    err("  ✖ HARD-FAIL (read-tabular): SUSPECTED UNDER-READ, NOT AN EMPTY SOURCE")
    err(f"      file          : {path}")
    err(f"      on disk       : {size:,} bytes  (substantial)")
    err(f"      data rows read: {rows}  (< {MIN_DATA_ROWS} - this is the under-read signature)")
    if declared:
        err(f"      declared xlsx dimension: {declared}  (a streaming reader would trust this and stop)")
    err("      MEANING: the file has real content on disk but parsed to ~empty. Do not treat")
    err("               it as an empty source.")
    err("      ACTION : re-export the source as CSV (sidesteps the xlsx dimension bug), or")
    err("               re-parse with a full cell scan, then re-run. If the file is legitimately")
    err("               tiny, raise --min-bytes.")
    err("")
    sys.exit(3)

def read_xlsx(path, sheet):
    try:
        import openpyxl  # noqa
    except ImportError:
        err("  ✖ read-tabular: openpyxl not installed. Install it (`uv pip install openpyxl` / `pip install openpyxl`).")
        sys.exit(2)
    import warnings; warnings.filterwarnings("ignore")
    from openpyxl import load_workbook
    # The dimension as STORED in the file — what a streaming/read_only reader would trust (and
    # under-read on). It MUST be read via a read_only pass: a full load re-computes ws.dimensions
    # from the cells it actually parsed, so the stored (possibly bogus) value is invisible there.
    declared = None
    try:
        wb_ro = load_workbook(path, read_only=True)
        ws_ro = wb_ro[sheet] if sheet else wb_ro.active
        declared = ws_ro.calculate_dimension()
        wb_ro.close()
    except Exception:
        pass  # no stored dimension / bad sheet — the full scan below is the authority either way
    # FULL load (NOT read_only): forces a real scan of every populated cell, ignoring the declared
    # <dimension>. This is the whole point — read_only/streaming would trust the bogus dimension.
    wb = load_workbook(path, data_only=True, read_only=False)
    try:
        ws = wb[sheet] if sheet else wb.active
    except KeyError:
        err(f"  ✖ read-tabular: sheet '{sheet}' not found in {os.path.basename(path)}. Sheets: {', '.join(wb.sheetnames)}")
        sys.exit(2)
    rows = [tuple("" if c is None else c for c in r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    return rows, declared

def read_csv(path, delim=","):
    # Long free-text fields (ticket notes etc.) exceed csv's default 131072-char limit, and
    # "re-export as CSV" is this tool's own advice, so lift the limit (platform-safe fallback).
    try:
        csv.field_size_limit(sys.maxsize)
    except OverflowError:
        csv.field_size_limit(2**31 - 1)
    # A UTF-16/32 export (Excel "Unicode Text", some ticketing exports) would survive the latin-1
    # fallback below as NUL-riddled garbage and exit 0 — a silent mis-read, the exact class this
    # tool exists to kill. Sniff the BOM and refuse loudly instead.
    with open(path, "rb") as f:
        head = f.read(4)
    if head[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff") or head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        err(f"  ✖ read-tabular: {os.path.basename(path)} is UTF-16/UTF-32 encoded (BOM detected).")
        err("      Reading it as utf-8/latin-1 would silently mangle every cell. Re-export/convert")
        err("      it as UTF-8 CSV (e.g. `iconv -f UTF-16 -t UTF-8 in.csv > out.csv`), then re-run.")
        sys.exit(2)
    # cp1252, not latin-1: a Windows export's curly quotes, dashes and euro sign are bytes
    # 0x80-0x9F, which latin-1 "decodes" into invisible C1 control characters with exit 0.
    # latin-1 accepts every byte, so it can never be the fallback that says "this is wrong".
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, newline="", encoding=enc) as f:
                rows = [tuple(r) for r in csv.reader(f, delimiter=delim)]
        except UnicodeDecodeError:
            continue
        if enc != "utf-8-sig":
            err(f"      encoding       : not UTF-8; read as {enc}")
        return rows, None
    err("  ✖ read-tabular: could not decode CSV as utf-8 or cp1252. Convert it to UTF-8 and re-run."); sys.exit(2)

def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("file")
    ap.add_argument("--sheet", default=None)
    ap.add_argument("--min-bytes", type=int, default=DEFAULT_MIN_BYTES)
    ap.add_argument("--summary-only", action="store_true")
    args = ap.parse_args()

    path = args.file
    if not os.path.isfile(path):
        err(f"  ✖ read-tabular: file not found: {path}"); sys.exit(2)
    size = os.path.getsize(path)
    ext = os.path.splitext(path)[1].lower()

    if ext in (".xlsx", ".xlsm"):
        rows, declared = read_xlsx(path, args.sheet)
    elif ext in (".csv", ".tsv"):
        if args.sheet:
            err(f"  read-tabular: note — --sheet is ignored for {ext} (single-table format)")
        rows, declared = read_csv(path, delim="\t" if ext == ".tsv" else ",")
    else:
        err(f"  ✖ read-tabular: unsupported extension '{ext}' (want .xlsx/.xlsm/.csv/.tsv)"); sys.exit(2)

    # drop fully-empty rows; first non-empty row is the header
    nonempty = [r for r in rows if any(str(c).strip() for c in r)]
    header = nonempty[0] if nonempty else ()
    data = nonempty[1:]
    ncols = max((len(r) for r in nonempty), default=0)

    err(f"  read-tabular: {os.path.basename(path)}  ({size:,} bytes)")
    err(f"      non-empty rows : {len(nonempty)}  (header + {len(data)} data rows) x {ncols} cols")
    err(f"      header         : {[str(c) for c in header][:14]}")
    if declared and declared.replace('$', '') in ('A1', 'A1:A1'):
        err(f"      ⚠ declared dimension {declared}: a streaming/read_only reader WOULD under-read this; full-scan recovered {len(data)} rows.")

    # THE GATE: substantial file but ~no data rows == under-read/empty → hard-fail
    if size >= args.min_bytes and len(data) < MIN_DATA_ROWS:
        hard_fail(path, size, len(data), declared)

    if not args.summary_only:
        w = csv.writer(sys.stdout, lineterminator="\n")
        for r in nonempty:
            w.writerow([str(c) for c in r])
    sys.exit(0)

if __name__ == "__main__":
    main()
