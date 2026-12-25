"""Move or rename a registered module without leaving references behind.

Usage: python move_module.py <name> (--to DIR | --rename NEW) [--root DIR] [--apply]

Without --apply it prints the plan and changes nothing. With --apply:
  --to DIR      git mv the module folder to DIR/<folder name>
  --rename NEW  set `name` to NEW in the module's module.json and add the old
                name to its `aliases`
then it rebuilds registry.json, runs the path lint and lists every remaining
plain-text mention of the old path or name in *.md, *.json, *.yml, *.yaml,
*.py, *.sh and *.ps1. The procedure is standards/MOVING-AND-RENAMING-MODULES.md.

Exit codes: 0 clean, 1 the lint or the text search found something,
2 bad input (unknown module, name already taken, destination missing).
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import build_registry  # noqa: E402
import path_lint  # noqa: E402

TEXT_EXTENSIONS = (".md", ".json", ".yml", ".yaml", ".py", ".sh", ".ps1")
SKIP_DIRS = {".git", "out", "__pycache__", ".superpowers"}
SKIP_FILES = {"registry.json"}


class MoveError(ValueError):
    pass


def _pattern(term):
    return re.compile(r"(?<![\w./-])" + re.escape(term) + r"(?![\w-])")


def search_text(root, term, skip=()):
    """Return (relative path, line number, line) for every mention of `term`."""
    pattern = _pattern(term)
    skip = set(skip)
    hits = []
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            if filename in SKIP_FILES or not filename.endswith(TEXT_EXTENSIONS):
                continue
            full = Path(dirpath) / filename
            rel = full.relative_to(root).as_posix()
            if rel in skip:
                continue
            try:
                lines = full.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            for number, line in enumerate(lines, 1):
                if pattern.search(line):
                    hits.append((rel, number, line.strip()))
    return hits


def plan(root, name, to, rename):
    registry = build_registry.build(root)
    modules = registry["modules"]
    if name not in modules:
        raise MoveError("unknown module %r" % name)
    old_path = modules[name]["path"]
    if rename is not None:
        if rename in modules or rename in registry.get("aliases", {}):
            raise MoveError("%r is already a module name or alias" % rename)
        data = json.loads((Path(root) / old_path / "module.json").read_text(encoding="utf-8"))
        data["name"] = rename
        data["aliases"] = sorted(set(data.get("aliases", [])) | {name})
        build_registry.build(root, overrides={old_path: data}, quiet=True)  # raises before any write
        return {"kind": "rename", "data": data, "old_path": old_path, "new_path": old_path,
                "term": name, "skip": [old_path + "/module.json"]}
    dest = (Path(root) / to).resolve()
    if not dest.is_dir():
        raise MoveError("destination %s is not a folder" % to)
    try:
        dest_rel = dest.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        raise MoveError("destination %s is outside the repo" % to)
    new_path = "%s/%s" % (dest_rel, Path(old_path).name) if dest_rel != "." else Path(old_path).name
    if (Path(root) / new_path).exists():
        raise MoveError("%s already exists" % new_path)
    return {"kind": "move", "old_path": old_path, "new_path": new_path,
            "term": old_path, "skip": [new_path + "/module.json"]}


def apply_change(root, name, rename, p):
    root = Path(root)
    if p["kind"] == "move":
        subprocess.run(["git", "mv", p["old_path"], p["new_path"]], cwd=str(root), check=True)
        return
    manifest = root / p["old_path"] / "module.json"
    manifest.write_text(json.dumps(p["data"], indent=2) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Move or rename a registered module.")
    parser.add_argument("name")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--to", metavar="DIR", help="folder to move the module into")
    target.add_argument("--rename", metavar="NEW", help="new module name; the old one stays as an alias")
    parser.add_argument("--root", default=str(HERE.parents[1]))
    parser.add_argument("--apply", action="store_true", help="do it (default: preview)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    root = Path(args.root).resolve()
    try:
        p = plan(root, args.name, args.to, args.rename)
    except (MoveError, build_registry.RegistryError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if p["kind"] == "move":
        print("move %s: %s -> %s" % (args.name, p["old_path"], p["new_path"]))
    else:
        print("rename %s -> %s (old name kept as alias)" % (args.name, args.rename))
    if not args.apply:
        print("preview only; nothing changed. Re-run with --apply.")
        for rel, number, line in search_text(root, p["term"], p["skip"]):
            print("  would still mention: %s:%d: %s" % (rel, number, line))
        return 0
    done = "nothing was changed"
    try:
        apply_change(root, args.name, args.rename, p)
        if p["kind"] == "move":
            done = "git mv %s %s was done; undo: git mv %s %s" % (
                p["old_path"], p["new_path"], p["new_path"], p["old_path"])
        else:
            done = "%s/module.json was rewritten; undo: git checkout -- %s/module.json" % (
                p["old_path"], p["old_path"])
        changed = build_registry.write(root)
    except (subprocess.CalledProcessError, OSError, build_registry.RegistryError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        print("state: %s; registry.json was not regenerated" % done, file=sys.stderr)
        return 2
    print("registry.json %s" % ("updated" if changed else "unchanged"))
    status = 0
    findings = path_lint.lint(root, json.loads((root / "registry.json").read_text(encoding="utf-8")))
    for f in findings:
        print("lint: %s:%d: %s: %s" % (f.path, f.line, f.reason, f.text))
    if findings:
        status = 1
    hits = search_text(root, p["term"], p["skip"])
    for rel, number, line in hits:
        print("text: %s:%d: %s" % (rel, number, line))
    if hits:
        status = 1
    print("%d lint finding(s), %d text mention(s) of %r" % (len(findings), len(hits), p["term"]))
    return status


if __name__ == "__main__":
    sys.exit(main())
