"""Pick the pattern-library entries that matter for some code, as a checklist to write tests from.

The pattern library (`patterns/` and `anti-patterns/`, one Markdown file per entry with a
YAML-ish front matter) records what tends to go wrong and what holds up. A test writer
needs the few entries that apply to the code in front of it, not all of them. This reads
the library without changing it and ranks entries against the target files in two tiers:

- cited: the entry names one of the target files, in a `sources:` line or a backticked
  path in its text. These are defects or designs someone already found in this code, so
  each is a regression test to pin.
- matched: the entry shares rare words with the target code (identifiers split on case
  and underscores, scored by inverse document frequency over the library). These are
  leads, not findings: read the entry and decide whether it applies.

An entry tagged `languages: [x]` is only offered when a target file is in language x.
Anti-patterns come first, because each one is a test that must fail on the bad version.

    python3 devtools/library_checklist.py PATH [PATH ...] [--library DIR] [--root DIR]
        [--top N] [--kind pattern|anti-pattern] [--json]

The library defaults to $PATTERN_LIBRARY, else ~/Documents/Projects/pattern library.
The root, which target paths are made relative to before matching citations, defaults
to the enclosing git work tree, else the working directory. Exit 0 with a checklist,
1 when the library cannot be read, 2 on bad arguments.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["Entry", "Hit", "load_library", "rank", "render_markdown", "main"]

DEFAULT_LIBRARY = Path.home() / "Documents" / "Projects" / "pattern library"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".mypy_cache"}
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 2_000

EXT_LANG = {
    ".py": "python", ".go": "go", ".ts": "typescript", ".tsx": "typescript", ".js": "javascript",
    ".mjs": "javascript", ".cjs": "javascript", ".sh": "bash", ".bash": "bash", ".ps1": "powershell",
    ".psm1": "powershell", ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp",
    ".cs": "csharp", ".rs": "rust", ".scala": "scala", ".dart": "dart", ".java": "java",
    ".kt": "kotlin", ".rb": "ruby", ".sql": "sql",
}
TEXT_EXTS = set(EXT_LANG) | {".md", ".json", ".yaml", ".yml", ".toml", ".html", ".css"}

# Words too common in code or in entries to say anything about which entry applies.
STOP = set("""
a an and are as at be but by can do does for from has have if in into is it its not of on or
so than that the then there these this to was were when where which while who will with without
you your we our they them their one two all any each every no yes only also just more most
def class self cls return import from none true false null nil undefined var let const function
func fn pub mut use mod impl struct enum type int str string bool list dict map set get put new
args kwargs arg val value values data item items key keys name names path file files line lines
test tests assert expect error errors err result results run main init print log len count
""".split())

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
_BACKTICK = re.compile(r"`([^`\n]{3,200})`")
_GENERATED = re.compile(r"<!-- BEGIN GENERATED -->.*?<!-- END GENERATED -->", re.S)


def words(text: str) -> list[str]:
    """Lower-case words of at least 3 letters, with identifiers split on case and underscores."""
    out = []
    for raw in _WORD.findall(text):
        for part in _CAMEL.findall(raw) or [raw]:
            w = part.lower()
            if len(w) >= 3 and not w.isdigit() and w not in STOP:
                out.append(w)
    return out


@dataclass
class Entry:
    id: str
    kind: str  # "pattern" or "anti-pattern"
    title: str
    summary: str
    path: Path
    languages: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    cited_paths: list[str] = field(default_factory=list)
    counter: str = ""
    terms: Counter = field(default_factory=Counter)


@dataclass
class Hit:
    entry: Entry
    tier: str  # "cited" or "matched"
    score: float
    because: list[str]


def _front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end < 0:
        return {}, text
    meta: dict = {}
    current = None
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        if line.startswith((" ", "\t")) and current is not None:
            item = line.strip()
            if item.startswith("- "):
                meta.setdefault(current, [])
                if isinstance(meta[current], list):
                    meta[current].append(item[2:].strip())
            continue
        key, _, rest = line.partition(":")
        current = key.strip()
        rest = rest.strip()
        if rest.startswith("[") and rest.endswith("]"):
            meta[current] = [v.strip().strip("'\"") for v in rest[1:-1].split(",") if v.strip()]
        elif rest:
            meta[current] = rest.strip("'\"")
        else:
            meta[current] = []
    return meta, text[end + 4:]


def _clean_path(p: str) -> str:
    p = p.strip().strip("`").strip()
    p = re.sub(r"\s*\((working tree|uncommitted)[^)]*\)$", "", p)
    p = re.sub(r":\d+(-\d+)?$", "", p)
    return p.strip()


def _looks_like_path(s: str) -> bool:
    s = s.strip()
    known_ext = Path(s).suffix.lower() in TEXT_EXTS
    if " " in s:  # a folder name may hold a space ("lineage graph/x.py"); a sentence never ends in .py
        return "/" in s and known_ext
    return "/" in s or known_ext


def _section(body: str, heading: str) -> str:
    m = re.search(rf"^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    return m.group(1).strip() if m else ""


def parse_entry(path: Path, kind: str) -> Entry | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    meta, body = _front_matter(text)
    body = _GENERATED.sub("", body)
    summary = ""
    m = re.search(r"^> (.+)$", body, re.M)
    if m:
        summary = m.group(1).strip()
    cited = []
    for src in meta.get("sources", []) if isinstance(meta.get("sources"), list) else []:
        _, _, where = src.partition("|")
        for part in where.split(","):
            p = _clean_path(part)
            if p and _looks_like_path(p):
                cited.append(p)
    for span in _BACKTICK.findall(body):
        p = _clean_path(span)
        if _looks_like_path(p) and not p.startswith(("http", "-")):
            cited.append(p)
    counter = _section(body, "Counter") or _section(body, "Copy this")
    first = next((ln.strip(" -*") for ln in counter.splitlines() if ln.strip(" -*")), "")
    title = str(meta.get("title", path.stem))
    tags = meta.get("tags", []) if isinstance(meta.get("tags"), list) else []
    terms = Counter(words(body))
    for w in words(title) + words(summary) + [t.lower() for t in tags]:
        terms[w] += 3  # title, summary and tags say what the entry is about
    return Entry(
        id=str(meta.get("id", path.stem)), kind=kind, title=title, summary=summary, path=path,
        languages=[l.lower() for l in meta.get("languages", [])] if isinstance(meta.get("languages"), list) else [],
        tags=tags, cited_paths=sorted(set(cited)), counter=first[:300], terms=terms,
    )


def load_library(library: Path) -> list[Entry]:
    entries = []
    for folder, kind in (("anti-patterns", "anti-pattern"), ("patterns", "pattern")):
        d = library / folder
        if not d.is_dir():
            raise FileNotFoundError(f"{d} is not a folder; is {library} the pattern library?")
        for p in sorted(d.glob("*.md")):
            if p.name.lower() == "readme.md":
                continue
            e = parse_entry(p, kind)
            if e:
                entries.append(e)
    return entries


def collect_targets(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for p in paths:
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for f in sorted(filenames):
                    fp = Path(dirpath) / f
                    if fp.suffix.lower() in TEXT_EXTS:
                        files.append(fp)
        if len(files) >= MAX_FILES:
            break
    return files[:MAX_FILES]


def _rel(p: Path, root: Path) -> str:
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _cites(cited: str, rel: str) -> bool:
    """A citation names a target file when one path is a whole-segment suffix of the other."""
    if cited == rel:
        return True
    a, b = cited.strip("/"), rel.strip("/")
    if "/" not in a or "/" not in b:
        return False  # a bare file name is too weak a match: every repo has a main.py
    return b.endswith("/" + a) or a.endswith("/" + b)


def rank(entries: list[Entry], targets: list[Path], root: Path, top: int = 25,
         kind: str | None = None) -> list[Hit]:
    rels = [_rel(t, root) for t in targets]
    langs = {EXT_LANG[t.suffix.lower()] for t in targets if t.suffix.lower() in EXT_LANG}
    code = Counter()
    for t in targets:
        try:
            if t.stat().st_size <= MAX_FILE_BYTES:
                code.update(words(t.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    df = Counter()
    for e in entries:
        df.update(set(e.terms))
    n = max(len(entries), 1)

    cited_hits, matched = [], []
    for e in entries:
        if kind and e.kind != kind:
            continue
        if e.languages and not (set(e.languages) & langs):
            continue
        named = sorted({r for r in rels for c in e.cited_paths if _cites(c, r)})
        if named:
            cited_hits.append(Hit(e, "cited", 1000.0 + len(named), [f"cites {r}" for r in named[:5]]))
            continue
        shared = [w for w in e.terms if w in code]
        if not shared:
            continue
        contrib = {w: math.log(n / df[w]) * (1 + math.log(e.terms[w])) * (1 + math.log(code[w])) for w in shared}
        score = sum(contrib.values()) / math.sqrt(sum(e.terms.values()))
        if e.languages:
            score *= 1.2
        best = sorted(contrib, key=lambda w: -contrib[w])[:6]
        matched.append(Hit(e, "matched", score, best))

    by_kind = lambda h: (h.entry.kind != "anti-pattern", -h.score, h.entry.id)
    cited_hits.sort(key=by_kind)
    matched.sort(key=lambda h: (-h.score, h.entry.id))
    matched = sorted(matched[:top], key=by_kind)
    return cited_hits + matched


def render_markdown(hits: list[Hit], library: Path) -> str:
    out = ["# Library checklist", ""]
    if not hits:
        return "# Library checklist\n\nNo entry cites or matches these files.\n"
    for tier, heading, note in (
        ("cited", "Cited for these files", "Each was found in this code before: pin it with a regression test."),
        ("matched", "Shares words with these files", "Leads only: read the entry and decide whether it applies."),
    ):
        group = [h for h in hits if h.tier == tier]
        if not group:
            continue
        out += [f"## {heading}", "", note, ""]
        for h in group:
            e = h.entry
            rel = e.path.relative_to(library).as_posix() if e.path.is_relative_to(library) else e.path.as_posix()
            out.append(f"- [ ] **{e.kind}** `{e.id}`: {e.title}")
            if e.summary:
                out.append(f"  - {e.summary}")
            if e.counter:
                label = "Counter" if e.kind == "anti-pattern" else "Copy this"
                out.append(f"  - {label}: {e.counter}")
            out.append(f"  - Why listed: {', '.join(h.because)}")
            out.append(f"  - Entry: `{rel}`")
        out.append("")
    return "\n".join(out)


def _git_root(start: Path) -> Path | None:
    try:
        r = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="+", type=Path, help="files or folders to write tests for")
    ap.add_argument("--library", type=Path,
                    default=Path(os.environ.get("PATTERN_LIBRARY", DEFAULT_LIBRARY)))
    ap.add_argument("--root", type=Path, help="root that cited paths are relative to")
    ap.add_argument("--top", type=int, default=25, help="how many word-matched entries to list (default 25)")
    ap.add_argument("--kind", choices=["pattern", "anti-pattern"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    missing = [str(p) for p in a.paths if not p.exists()]
    if missing:
        ap.error(f"no such path: {', '.join(missing)}")
    if a.top < 0:
        ap.error("--top must be 0 or more")
    try:
        entries = load_library(a.library)
    except (FileNotFoundError, OSError) as exc:
        print(f"library_checklist: {exc}", file=sys.stderr)
        return 1
    root = a.root or _git_root(a.paths[0].resolve() if a.paths[0].is_dir() else a.paths[0].resolve().parent) or Path.cwd()
    targets = collect_targets(a.paths)
    hits = rank(entries, targets, root, top=a.top, kind=a.kind)
    if a.json:
        print(json.dumps([{
            "id": h.entry.id, "kind": h.entry.kind, "tier": h.tier, "score": round(h.score, 3),
            "title": h.entry.title, "summary": h.entry.summary, "counter": h.entry.counter,
            "because": h.because, "entry": h.entry.path.as_posix(),
        } for h in hits], indent=1))
    else:
        print(render_markdown(hits, a.library))
    return 0


if __name__ == "__main__":
    sys.exit(main())
