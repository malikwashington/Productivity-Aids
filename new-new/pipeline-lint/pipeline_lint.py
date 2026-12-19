#!/usr/bin/env python3
"""pipeline_lint.py - stdlib security / hygiene lint for CI pipeline files.

Answers "can this pipeline be hijacked, or run forever, or deploy without a gate?" before it merges:
unpinned actions and images, over-broad tokens, script injection from event data, pull_request_target
with a PR-head checkout, missing timeouts and environments, credentials left in the checkout - across
GitHub Actions, Azure Pipelines, GitLab CI and Jenkins.

It uses a line + indentation scanner, NOT a YAML parser (no third-party library). That is enough for
block-style pipeline YAML as people actually write it; flow-style mappings, anchors/aliases and
multi-document files are not modelled (see README).

Rules live in vendor folders (github-actions/rules.py, azure-devops/rules.py, gitlab/rules.py,
jenkins/rules.py); this core finds files, picks a rule set, applies suppressions, prints findings.

Usage:
    python pipeline_lint.py <file-or-dir> [...] [--config pipeline-lint.json] [--format text|json]
                            [--kind github-actions|azure-devops|gitlab|jenkins] [--list-rules]

Inputs:
    paths     files or folders (folders are walked; files are matched by name, then by content)
    --config  allowlist config (see pipeline-lint.example.json): allowed_owners, disable [rule ids],
              ignore [{path glob, rule, reason}], deploy_job_pattern
    --kind    force one rule set for every file given
    Inline:   "# pipeline-lint: ignore GHA006 <reason>" (or "// ..." in Jenkinsfiles) on the line or
              the line above suppresses that rule there.

Outputs:
    text:  path:line rule-id message      json: [{"path", "line", "rule", "kind", "message"}]

Exit codes: 0 clean, 1 findings, 2 bad input (missing path, bad config, unknown kind).
"""
from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KINDS = ("github-actions", "azure-devops", "gitlab", "jenkins")
DEFAULT_CONFIG = {"allowed_owners": ["actions"], "disable": [], "ignore": [],
                  "deploy_job_pattern": r"(?i)deploy|release|publish|promote"}
SUPPRESS = re.compile(r"(?:#|//)\s*pipeline-lint:\s*ignore\s+([A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".terraform"}


class ConfigError(Exception):
    pass


class Ctx:
    """Line/indent view of one file, shared by every rule set.

    indent(i)   column of the first non-space character
    content(i)  the line without indentation and without a trailing " # comment"
    key(i)      mapping key on line i ("- uses: x" -> "uses"), or None
    value(i)    the text after "key:" on line i
    block_end(i) index one past the last line that belongs to line i's block
    children(i) {key: index} for the direct child keys of line i
    """

    def __init__(self, path: str, text: str):
        self.path = path
        self.text = text.replace("\r\n", "\n")
        self.lines = self.text.split("\n")
        self._content = [self._strip_comment(ln).strip() for ln in self.lines]

    @staticmethod
    def _strip_comment(line: str) -> str:
        out, quote = [], None
        for i, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
            elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
                break
            out.append(ch)
        return "".join(out)

    def __len__(self):
        return len(self.lines)

    def indent(self, i: int) -> int:
        ln = self.lines[i]
        return len(ln) - len(ln.lstrip(" "))

    def content(self, i: int) -> str:
        return self._content[i]

    def significant(self, i: int) -> bool:
        return bool(self._content[i])

    def key(self, i: int):
        m = re.match(r"^(?:-\s+)?([\w.$/{}()\[\]'\"-]+?)\s*:(?:\s|$)", self._content[i])
        return m.group(1).strip("'\"") if m else None

    def value(self, i: int) -> str:
        m = re.match(r"^(?:-\s+)?[^:]+:\s*(.*)$", self._content[i])
        return m.group(1).strip().strip("'\"") if m else ""

    def item_indent(self, i: int) -> int:
        """Indent of the mapping keys on line i (for "- key:" that is past the dash)."""
        c = self.lines[i]
        m = re.match(r"^(\s*)-\s+", c)
        return len(m.group(0)) if m else self.indent(i)

    def block_end(self, i: int) -> int:
        base = self.indent(i)
        # "key:" followed by an indentless sequence ("steps:\n- run: x") owns those "- " lines too
        owns_dash = not self.content(i).startswith("-") and self.value(i) == "" and self.key(i) is not None
        j = i + 1
        while j < len(self.lines):
            if self.significant(j) and self.indent(j) <= base:
                if not (owns_dash and self.indent(j) == base and self.content(j).startswith("-")):
                    break
            j += 1
        return j

    def children(self, i: int) -> dict:
        end = self.block_end(i)
        kids, ci = {}, None
        if self.content(i).startswith("- "):
            ci = self.item_indent(i)  # a list item's keys line up after its dash
            if self.key(i):
                kids[self.key(i)] = i
        for j in range(i + 1, end):
            if not self.significant(j):
                continue
            if ci is None:
                ci = self.indent(j)
            if self.indent(j) == ci and not self.content(j).startswith("-"):
                k = self.key(j)
                if k is not None:
                    kids.setdefault(k, j)
        return kids

    def top(self) -> dict:
        return {self.key(i): i for i in range(len(self)) if self.significant(i) and self.indent(i) == 0
                and self.key(i) is not None}

    def items(self, i: int) -> list:
        """Indexes of the "- " list items directly under line i."""
        end, out, ind = self.block_end(i), [], None
        for j in range(i + 1, end):
            if self.significant(j) and self.content(j).startswith("-"):
                if ind is None:
                    ind = self.indent(j)
                if self.indent(j) == ind:
                    out.append(j)
        return out


def load_rules() -> dict:
    mods = {}
    for kind in KINDS:
        path = HERE / kind / "rules.py"
        if not path.is_file():
            print(f"pipeline-lint: {kind}/rules.py missing; that rule set is skipped", file=sys.stderr)
            continue
        spec = importlib.util.spec_from_file_location(f"pipeline_lint_{kind.replace('-', '_')}", str(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mods[kind] = mod
    return mods


def load_config(path) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if path:
        p = Path(path)
        if not p.is_file():
            raise ConfigError(f"config not found: {p}")
        try:
            user = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ConfigError(f"{p}: invalid JSON ({e})")
        cfg.update(user)
    for ig in cfg.get("ignore", []):
        if not isinstance(ig, dict) or "rule" not in ig:
            raise ConfigError("each ignore entry needs a rule (and optionally path, reason)")
    try:
        re.compile(cfg["deploy_job_pattern"])
    except re.error as e:
        raise ConfigError(f"deploy_job_pattern: {e}")
    return cfg


def classify(path: str, text: str, rules: dict):
    name = os.path.basename(path).lower()
    norm = path.replace("\\", "/").lower()
    if "/.github/workflows/" in "/" + norm and name.endswith((".yml", ".yaml")):
        return "github-actions"
    if name.startswith("azure-pipelines") and name.endswith((".yml", ".yaml")):
        return "azure-devops"
    if name.endswith(".gitlab-ci.yml"):
        return "gitlab"
    if name.startswith("jenkinsfile") or name.endswith((".jenkinsfile", ".groovy")):
        return "jenkins"
    if name.endswith((".yml", ".yaml")):
        for kind in ("github-actions", "azure-devops", "gitlab"):
            mod = rules.get(kind)
            if mod and mod.detect(path, text):
                return kind
    return None


def iter_files(targets: list):
    for t in targets:
        p = Path(t)
        if p.is_file():
            yield p, True
        elif p.is_dir():
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for fn in sorted(filenames):
                    yield Path(dirpath) / fn, False
        else:
            raise ConfigError(f"no such file or directory: {t}")


def suppressed(ctx: Ctx, line: int, rule: str) -> bool:
    for idx in (line - 1, line - 2):
        if 0 <= idx < len(ctx.lines):
            m = SUPPRESS.search(ctx.lines[idx])
            if m and rule in re.split(r"\s*,\s*", m.group(1)):
                return True
    return False


def lint(targets: list, cfg: dict, rules: dict, kind=None) -> list:
    findings = []
    for path, explicit in iter_files(targets):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise ConfigError(f"cannot read {path}: {e}")
        k = kind or classify(str(path), text, rules)
        if k is None:
            if explicit and not kind:
                print(f"pipeline-lint: {path}: not recognised as a pipeline file (use --kind)", file=sys.stderr)
            continue
        if k not in rules:
            continue
        ctx = Ctx(str(path), text)
        shown = str(path).replace("\\", "/")
        for line, rule, msg in rules[k].check(ctx, cfg):
            if rule in cfg.get("disable", []) or suppressed(ctx, line, rule):
                continue
            if any(ig["rule"] == rule and fnmatch.fnmatch(shown, ig.get("path", "*")) for ig in cfg.get("ignore", [])):
                continue
            findings.append({"path": shown, "line": line, "rule": rule, "kind": k, "message": msg})
    findings.sort(key=lambda f: (f["path"], f["line"], f["rule"]))
    return findings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Lint CI pipeline files (GitHub Actions, Azure, GitLab, Jenkins).")
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--config")
    ap.add_argument("--format", choices=["text", "json"], default="text")
    ap.add_argument("--kind", choices=KINDS)
    ap.add_argument("--list-rules", action="store_true")
    args = ap.parse_args(argv)
    rules = load_rules()
    if args.list_rules:
        for kind, mod in rules.items():
            for rid, desc in mod.RULES.items():
                print(f"{rid:<8} {kind:<15} {desc}")
        return 0
    if not args.paths:
        ap.print_usage(sys.stderr)
        return 2
    try:
        cfg = load_config(args.config)
        findings = lint(args.paths, cfg, rules, args.kind)
    except ConfigError as e:
        print(f"pipeline-lint: {e}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(findings, indent=2))
    else:
        for f in findings:
            print(f"{f['path']}:{f['line']} {f['rule']} {f['message']}")
        print(f"pipeline-lint: {len(findings)} finding(s)", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
