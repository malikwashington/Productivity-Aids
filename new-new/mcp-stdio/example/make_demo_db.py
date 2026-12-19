#!/usr/bin/env python3
"""make_demo_db.py - build example/demo.sqlite (synthetic catalogue) for the example sql tools.

Usage: python example/make_demo_db.py [--out example/demo.sqlite]
Exit codes: 0 written.
"""
import argparse
import sqlite3
from pathlib import Path

ROWS = [
    (1, "widget small", "widgets", 2.50), (2, "widget large", "widgets", 4.75),
    (3, "gadget basic", "gadgets", 9.99), (4, "gadget pro", "gadgets", 19.99),
    (5, "sprocket", "parts", 0.35), (6, "flange", "parts", 1.10),
]


def build(out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    conn = sqlite3.connect(str(out))
    conn.execute("CREATE TABLE items (item_id INTEGER PRIMARY KEY, name TEXT, category TEXT, unit_price REAL)")
    conn.executemany("INSERT INTO items VALUES (?, ?, ?, ?)", ROWS)
    conn.commit()
    conn.close()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).with_name("demo.sqlite")))
    print(f"wrote {build(Path(ap.parse_args().out))}")
