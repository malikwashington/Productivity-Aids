#!/usr/bin/env python3
"""repo_bootstrap.py - render a repo's governance files (CODEOWNERS, PR/issue templates, SECURITY,
CONTRIBUTING, README, CHANGELOG, .editorconfig, .gitattributes, .gitignore) from templates/.

Answers "does this repo have the governance a reviewer expects on day one?": a new repository gets
every file in one command, at the path its platform expects (.github/, .gitlab/, .azuredevops/), with
{{var}} placeholders rendered strictly: a template that names a variable you did not supply is an
error, never an empty string. `check` then proves the files exist and nothing is left to fill in.

Usage:
    python repo_bootstrap.py list   [--config bootstrap.json] [--platform P]
    python repo_bootstrap.py render --config bootstrap.json --target <repo-dir> [--platform P]
                                    [--stack python --stack node] [--force] [--apply]
    python repo_bootstrap.py check  --config bootstrap.json --target <repo-dir> [--platform P]

Inputs:
    --config    bootstrap.json (see repo-bootstrap.example.json): platform, stacks, vars{}
    --platform  github | gitlab | azure-devops (overrides config)
    --stack     python | node | dotnet | java | terraform (repeatable; overrides config) -> .gitignore
    --force     overwrite files that already exist (default: existing files are skipped)
    --apply     actually write; without it render only previews (create / skip / overwrite)

Outputs:
    render: one line per file - create | overwrite | skip (exists) - and the files under --target
    check:  path:line for every missing file, leftover <placeholder> or unrendered {{var}}

Exit codes: 0 ok, 1 check found missing files or leftover placeholders, 2 bad config / unknown var.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
PLATFORMS = ("github", "gitlab", "azure-devops")
STACKS = ("python", "node", "dotnet", "java", "terraform")
VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
# a fill-me-in marker: <words like this>. Not HTML tags, comments, autolinks or emails.
PLACEHOLDER = re.compile(r"<([a-z][a-z0-9 ,._/|()-]*)>")
HTML_TAGS = {"br", "details", "summary", "sub", "sup", "kbd", "b", "i", "p", "code", "pre", "hr", "em", "strong",
             "ul", "ol", "li", "table", "tr", "td", "th", "thead", "tbody", "div", "span", "img", "a"}

# template -> destination per platform (None = the platform has no equivalent file).
# PR and issue templates keep their <prompts> on purpose (they are filled in per PR / issue), so
# `check` only verifies that they exist.
TEMPLATE_ONLY = {"common/pull_request_template.md", "common/bug_report.md", "common/feature_request.md"}
MANIFEST = [
    ("common/CODEOWNERS", {"github": ".github/CODEOWNERS", "gitlab": ".gitlab/CODEOWNERS", "azure-devops": None}),
    ("common/pull_request_template.md", {"github": ".github/pull_request_template.md",
                                         "gitlab": ".gitlab/merge_request_templates/Default.md",
                                         "azure-devops": ".azuredevops/pull_request_template.md"}),
    ("common/bug_report.md", {"github": ".github/ISSUE_TEMPLATE/bug_report.md",
                              "gitlab": ".gitlab/issue_templates/Bug.md", "azure-devops": None}),
    ("common/feature_request.md", {"github": ".github/ISSUE_TEMPLATE/feature_request.md",
                                   "gitlab": ".gitlab/issue_templates/Feature.md", "azure-devops": None}),
    ("github/ISSUE_TEMPLATE/config.yml", {"github": ".github/ISSUE_TEMPLATE/config.yml"}),
    ("common/editorconfig", {p: ".editorconfig" for p in PLATFORMS}),
    ("common/gitattributes", {p: ".gitattributes" for p in PLATFORMS}),
    ("common/SECURITY.md", {p: "SECURITY.md" for p in PLATFORMS}),
    ("common/CONTRIBUTING.md", {p: "CONTRIBUTING.md" for p in PLATFORMS}),
    ("common/README.md", {p: "README.md" for p in PLATFORMS}),
    ("common/CHANGELOG.md", {p: "CHANGELOG.md" for p in PLATFORMS}),
]
FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n\n?", re.S)


class ConfigError(Exception):
    pass


def load_config(path):
    if path is None:
        return {"vars": {}}
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config not found: {p}")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(f"{p}: invalid JSON ({e})")
    if not isinstance(cfg.get("vars", {}), dict):
        raise ConfigError("vars must be an object")
    return cfg


def resolve(cfg: dict, platform, stacks) -> tuple:
    platform = platform or cfg.get("platform")
    if platform not in PLATFORMS:
        raise ConfigError(f"platform must be one of {', '.join(PLATFORMS)} (got {platform!r})")
    stacks = stacks or cfg.get("stacks") or []
    bad = [s for s in stacks if s not in STACKS]
    if bad:
        raise ConfigError(f"unknown stack(s) {bad}; known: {', '.join(STACKS)}")
    return platform, list(dict.fromkeys(stacks))


def render_text(text: str, variables: dict, label: str) -> str:
    missing = sorted({m.group(1) for m in VAR.finditer(text)} - set(variables))
    if missing:
        raise ConfigError(f"{label}: unknown template variable(s) {', '.join(missing)} (add them to vars)")
    out = VAR.sub(lambda m: str(variables[m.group(1)]), text)
    if "{{" in out and VAR.search(out):
        raise ConfigError(f"{label}: a variable value itself contains a {{{{var}}}} (not rendered twice)")
    return out


def plan(cfg: dict, platform: str, stacks: list) -> list:
    """[(dest, rendered_text, check_placeholders)] for every file this platform/stack set gets."""
    variables = {"year": str(dt.date.today().year), "platform": platform, "stacks": ", ".join(stacks) or "none"}
    variables.update({k: str(v) for k, v in (cfg.get("vars") or {}).items()})
    out = []
    for tpl, dests in MANIFEST:
        dest = dests.get(platform)
        if not dest:
            continue
        src = TEMPLATES / tpl
        if not src.is_file():
            raise ConfigError(f"template missing: {src}")
        text = src.read_text(encoding="utf-8").replace("\r\n", "\n")
        if platform != "github" and tpl.startswith("common/") and tpl.endswith(("bug_report.md", "feature_request.md")):
            text = FRONT_MATTER.sub("", text)  # issue-form front matter is GitHub-only
        out.append((dest, render_text(text, variables, tpl), tpl not in TEMPLATE_ONLY))
    parts = [(TEMPLATES / "gitignore" / "base.gitignore").read_text(encoding="utf-8")]
    for s in stacks:
        parts.append((TEMPLATES / "gitignore" / f"{s}.gitignore").read_text(encoding="utf-8"))
    out.append((".gitignore", "\n".join(p.strip("\n") + "\n" for p in parts).replace("\r\n", "\n"), True))
    return out


def find_leftovers(text: str) -> list:
    """[(line, token)] for <placeholders> and {{vars}} still in a file."""
    found = []
    for i, line in enumerate(text.splitlines(), 1):
        for m in PLACEHOLDER.finditer(line):
            if m.group(1).split()[0] not in HTML_TAGS:
                found.append((i, m.group(0)))
        for m in VAR.finditer(line):
            found.append((i, m.group(0)))
    return found


def cmd_render(files: list, target: Path, force: bool, apply: bool) -> int:
    if not target.is_dir():
        raise ConfigError(f"target is not a directory: {target}")
    counts = {"create": 0, "overwrite": 0, "skip": 0}
    for dest, text, _ in files:
        p = target / dest
        if p.exists() and not force:
            action = "skip"
        else:
            action = "overwrite" if p.exists() else "create"
        counts[action] += 1
        note = "  (exists; --force to overwrite)" if action == "skip" else ""
        print(f"{action:<10} {dest}{note}")
        if apply and action != "skip":
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(text.encode("utf-8"))
    verb = "wrote" if apply else "would write"
    print(f"repo-bootstrap: {verb} {counts['create'] + counts['overwrite']} file(s), skipped {counts['skip']}"
          + ("" if apply else "  (preview; re-run with --apply)"))
    return 0


def cmd_check(files: list, target: Path) -> int:
    problems = 0
    for dest, _, scan in files:
        p = target / dest
        if not p.is_file():
            print(f"{dest}  missing")
            problems += 1
            continue
        if not scan:
            continue
        for line, token in find_leftovers(p.read_text(encoding="utf-8", errors="replace")):
            print(f"{dest}:{line}  placeholder {token}")
            problems += 1
    if problems:
        print(f"repo-bootstrap: {problems} problem(s); fill in the placeholders and re-run check")
        return 1
    print(f"repo-bootstrap: {len(files)} governance file(s) present, no placeholders left")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Render repo governance files from templates/.")
    ap.add_argument("command", choices=["list", "render", "check"])
    ap.add_argument("--config")
    ap.add_argument("--target")
    ap.add_argument("--platform", choices=PLATFORMS)
    ap.add_argument("--stack", action="append", default=[])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        platform, stacks = resolve(cfg, args.platform, args.stack)
        if args.command == "list":
            for tpl, dests in MANIFEST:
                if dests.get(platform):
                    print(f"{dests[platform]:<48} <- templates/{tpl}")
            print(f"{'.gitignore':<48} <- templates/gitignore/base + {', '.join(stacks) or '(no stacks)'}")
            return 0
        if not args.target:
            raise ConfigError(f"{args.command} needs --target")
        files = plan(cfg, platform, stacks)
        target = Path(args.target)
        if args.command == "render":
            return cmd_render(files, target, args.force, args.apply)
        return cmd_check(files, target)
    except ConfigError as e:
        print(f"repo-bootstrap: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
