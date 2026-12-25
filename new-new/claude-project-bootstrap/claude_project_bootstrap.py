#!/usr/bin/env python3
"""claude_project_bootstrap.py - one command for a governed Claude Code project.

Answers "can this folder be a Claude Code project I would put my name to, in one command?": it
writes CLAUDE.md, a deny-by-default .claude/settings.json wired to the guard-hook kit, four agents,
three skill stubs and (optionally) an .mcp.json fragment - and later tells you when the folder has
drifted from that profile.

Everything is a preview until --apply. Existing files are never clobbered:
  - .claude/settings.json and .mcp.json are DEEP-MERGED. Lists are unioned; a key that already has a
    different value keeps it and is reported as a conflict (and as drift by `check`).
  - CLAUDE.md, agents and skills are seeded once. An existing file is kept as it is.
  - The hook kit is copied from the claude-hooks module's kit/ folder (never modified) into .claude/hooks/kit/, seeding
    each <name>.json from <name>.example.json only when it does not exist - the same contract as
    install-kit.ps1. Or `--kit print` prints the install-kit.ps1 command instead.
Running it twice changes nothing the second time.

Usage:
    python claude_project_bootstrap.py init  --target <dir> [--profile locked|standard|analysis]
                                             [--config vars.json] [--kit copy|print|none]
                                             [--kit-source <kit dir>] [--mcp]
                                             [--provider bedrock|vertex|gateway] [--apply]
    python claude_project_bootstrap.py check --target <dir> [same options as init]
    python claude_project_bootstrap.py profiles

Inputs:
    --target      the project folder (must exist)
    --profile     locked (default) | standard | analysis - see profiles.json
    --config      JSON with the CLAUDE.md slots: project_name, purpose, data_rules (string or list),
                  definition_of_done (string or list), test_commands (string or list). Copy
                  claude-project-bootstrap.example.json. A missing slot renders as <TODO: slot>.
    --kit         copy (default) | print | none. `none` also leaves hooks out of settings.json.
    --kit-source  the guard-hook kit folder (default: kit/ of the claude-hooks module, found by registry name)
    --mcp         also merge templates/mcp.fragment.json into <target>/.mcp.json
    --provider    also merge <provider>/settings.fragment.json (env for Bedrock, Vertex or a gateway)

Outputs:
    init (preview)  a unified diff per text file and one line per kit file; nothing written
    init --apply    the same changes, written
    check           one line per drifted item; exit 1 if any

Exit codes: 0 clean / preview done / applied, 1 drift (check), 2 bad input or config (fail closed).
"""
from __future__ import annotations

import argparse
import copy
import difflib
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402
KIT_DIRS = ["common", "guards", "phase-gates", "sql-and-write-gates", "secrets-scan"]
KIT_DEST = Path(".claude") / "hooks" / "kit"
AGENTS = ["reviewer", "verifier", "researcher", "test-writer"]
SKILLS = ["run-tests", "release-notes", "incident-triage"]
PROVIDERS = ["bedrock", "vertex", "gateway"]
SLOTS = ["project_name", "purpose", "data_rules", "definition_of_done", "test_commands"]
VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.S)


def default_kit() -> Path:
    """The hook kit folder of the claude-hooks module, found through registry.json, or None."""
    folder = resolve("claude-hooks", start=HERE, optional=True, fallback="no kit copied; hooks not wired")
    return folder / "kit" if folder is not None else None


class BadInput(Exception):
    """Bad input or config: exit 2."""


# ---------------------------------------------------------------- helpers

def read_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BadInput(f"{what} not found: {path}")
    except (OSError, ValueError) as exc:
        raise BadInput(f"{what} is not valid JSON ({path}): {exc}")


def dump_json(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def render(text: str, values: dict, source: str) -> str:
    """Strict {{var}} rendering: an unknown variable is an error, never an empty string."""
    unknown = sorted({m.group(1) for m in VAR.finditer(text)} - set(values))
    if unknown:
        raise BadInput(f"{source}: unknown template variable(s): {', '.join(unknown)}")
    return VAR.sub(lambda m: values[m.group(1)], text)


def slot_text(value, bullet: bool) -> str:
    if isinstance(value, list):
        return "\n".join((f"- {v}" if bullet else str(v)) for v in value)
    return str(value)


def deep_merge(base, overlay, path="", conflicts=None, existing_wins=True):
    """Merge overlay into a copy of base.

    dicts recurse, lists union (base order first, new items appended), scalars: when both sides have
    a different value the existing (base) value wins and the clash is recorded in `conflicts`.
    With existing_wins=False the overlay wins (used to stack profile layers).
    """
    if conflicts is None:
        conflicts = []
    if isinstance(base, dict) and isinstance(overlay, dict):
        out = dict(base)
        for key, val in overlay.items():
            sub = f"{path}.{key}" if path else key
            if key in out:
                out[key] = deep_merge(out[key], val, sub, conflicts, existing_wins)
            else:
                out[key] = copy.deepcopy(val)
        return out
    if isinstance(base, list) and isinstance(overlay, list):
        out = list(base)
        for item in overlay:
            if item not in out:
                out.append(copy.deepcopy(item))
        return out
    if base == overlay:
        return base
    if existing_wins:
        conflicts.append((path, base, overlay))
        return base
    return copy.deepcopy(overlay)


def has_placeholder(obj) -> bool:
    return "<" in json.dumps(obj) and bool(re.search(r"<[A-Za-z][^<>]*>", json.dumps(obj)))


# ---------------------------------------------------------------- profile + hooks

def load_profile(name: str) -> dict:
    profiles = read_json(HERE / "profiles.json", "profiles.json")
    if name.startswith("_") or name not in profiles:
        raise BadInput(f"unknown profile {name!r}; choose one of: "
                       + ", ".join(k for k in profiles if not k.startswith("_")))
    merged = deep_merge(profiles.get("_base", {}), profiles[name], existing_wins=False)
    merged["name"] = name
    return merged


def kit_hooks(kit_source: Optional[Path]) -> tuple:
    """Hook wiring from the kit's settings.example.json, minus entries still holding <placeholders>."""
    if kit_source is None:
        return None, "claude-hooks kit not found; hooks not wired (use --kit-source)"
    example = kit_source / "settings.example.json"
    if not example.exists():
        return None, f"kit settings.example.json not found at {example}; hooks not wired"
    data = read_json(example, "kit settings.example.json").get("hooks", {})
    hooks, dropped = {}, 0
    for event, entries in data.items():
        kept = []
        for entry in entries:
            if has_placeholder(entry):
                dropped += 1
                continue
            kept.append(entry)
        if kept:
            hooks[event] = kept
    note = f"{dropped} kit hook entr{'y' if dropped == 1 else 'ies'} with <placeholders> left out" if dropped else ""
    return hooks, note


def wanted_settings(profile: dict, args, notes: list) -> dict:
    settings = copy.deepcopy(profile.get("settings", {}))
    if profile.get("hooks") and args.kit != "none":
        hooks, note = kit_hooks(args.kit_source)
        if note:
            notes.append(note)
        if hooks:
            settings["hooks"] = hooks
    if args.provider:
        frag = read_json(HERE / args.provider / "settings.fragment.json", f"{args.provider} fragment")
        settings = deep_merge(settings, frag, existing_wins=False)
        if has_placeholder(frag):
            notes.append(f"{args.provider} fragment still has <placeholders>: edit .claude/settings.json")
    return settings


# ---------------------------------------------------------------- planning

class Action:
    """One file the bootstrap wants to exist. kind: create | update | unchanged | kept | conflict."""

    def __init__(self, rel, kind, old=None, new=None, note="", binary=False, drift=None):
        self.rel, self.kind, self.old, self.new = rel, kind, old, new
        self.note, self.binary = note, binary
        self.drift = (kind in ("create", "update", "conflict")) if drift is None else drift

    @property
    def writes(self):
        return self.kind in ("create", "update") or (self.kind == "conflict" and self.new is not None)


def slot_values(args, profile_name: str, target: Path, notes: list) -> dict:
    cfg = read_json(args.config, "--config") if args.config else {}
    if not isinstance(cfg, dict):
        raise BadInput("--config must hold a JSON object")
    values = {"profile": profile_name}
    for slot in SLOTS:
        val = cfg.get(slot)
        if slot == "project_name" and not val:
            val = target.name
        if val in (None, "", []):
            notes.append(f"slot {slot!r} not set; rendered as <TODO: {slot}>")
            val = f"<TODO: {slot}>"
        values[slot] = slot_text(val, bullet=slot in ("data_rules", "definition_of_done"))
    return values


def plan_json(target: Path, rel: str, wanted: dict) -> Action:
    path = target / rel
    if path.exists():
        old_text = path.read_text(encoding="utf-8")
        try:
            existing = json.loads(old_text) if old_text.strip() else {}
        except ValueError as exc:
            raise BadInput(f"{rel} exists but is not valid JSON ({exc}); fix it first, nothing written")
        if not isinstance(existing, dict):
            raise BadInput(f"{rel} must hold a JSON object")
        conflicts = []
        merged = deep_merge(existing, wanted, conflicts=conflicts)
        note = "; ".join(f"{p}: kept {json.dumps(e)} (profile wants {json.dumps(w)})"
                         for p, e, w in conflicts)
        if merged == existing:
            return Action(rel, "conflict" if conflicts else "unchanged", note=note)
        return Action(rel, "conflict" if conflicts else "update", old_text, dump_json(merged), note=note)
    return Action(rel, "create", None, dump_json(wanted))


def plan_seed(target: Path, rel: str, text: str, frontmatter_keys=()) -> Action:
    path = target / rel
    if not path.exists():
        return Action(rel, "create", None, text)
    old = path.read_text(encoding="utf-8")
    if old == text:
        return Action(rel, "unchanged")
    if frontmatter_keys:
        m = FRONTMATTER.match(old)
        keys = set()
        if m:
            keys = {line.split(":", 1)[0].strip() for line in m.group(1).splitlines() if ":" in line}
        missing = [k for k in frontmatter_keys if k not in keys]
        if missing:
            return Action(rel, "kept", note=f"kept, but frontmatter lacks {', '.join(missing)}", drift=True)
    return Action(rel, "kept", note="exists and differs from the template; kept as is")


def plan_kit(target: Path, kit_source: Optional[Path], notes: list) -> list:
    actions = []
    if kit_source is None or not kit_source.is_dir():
        notes.append(f"kit source not found at {kit_source}; nothing copied (use --kit-source)")
        return [Action(str(KIT_DEST).replace("\\", "/"), "kept", note="kit source missing", drift=False)]
    for d in KIT_DIRS:
        src_dir = kit_source / d
        if not src_dir.is_dir():
            notes.append(f"kit folder {d}/ missing from source; skipped")
            continue
        for src in sorted(p for p in src_dir.rglob("*") if p.is_file()):
            if "__pycache__" in src.parts:
                continue
            if src.suffix == ".json" and (src.parent / (src.stem + ".example.json")).exists():
                continue  # a filled-in local config in the source kit is never copied
            rel_in_kit = src.relative_to(kit_source)
            rel = (KIT_DEST / rel_in_kit).as_posix()
            data = src.read_bytes()
            dest = target / rel
            if not dest.exists():
                actions.append(Action(rel, "create", None, data, binary=True))
            elif dest.read_bytes() != data:
                actions.append(Action(rel, "update", dest.read_bytes(), data, binary=True,
                                      note="kit file differs from source"))
            else:
                actions.append(Action(rel, "unchanged", binary=True))
            if src.name.endswith(".example.json"):
                seed_rel = (KIT_DEST / rel_in_kit.parent / src.name.replace(".example.json", ".json")).as_posix()
                if not (target / seed_rel).exists():
                    actions.append(Action(seed_rel, "create", None, data, binary=True,
                                          note="seeded from .example.json; fill in <placeholders>"))
                else:
                    actions.append(Action(seed_rel, "unchanged", binary=True, note="seeded config, never overwritten"))
    return actions


def build_plan(args) -> tuple:
    target = Path(args.target).resolve()
    if not target.is_dir():
        raise BadInput(f"--target is not a folder: {target}")
    if args.provider and args.provider not in PROVIDERS:
        raise BadInput(f"--provider must be one of {PROVIDERS}")
    notes = []
    profile = load_profile(args.profile)
    values = slot_values(args, profile["name"], target, notes)
    actions = []

    tmpl = (TEMPLATES / "CLAUDE.md.tmpl").read_text(encoding="utf-8")
    actions.append(plan_seed(target, "CLAUDE.md", render(tmpl, values, "CLAUDE.md.tmpl")))
    actions.append(plan_json(target, ".claude/settings.json", wanted_settings(profile, args, notes)))
    for name in AGENTS:
        src = TEMPLATES / "agents" / f"{name}.md"
        actions.append(plan_seed(target, f".claude/agents/{name}.md",
                                 render(src.read_text(encoding="utf-8"), values, src.name),
                                 frontmatter_keys=("name", "description", "tools")))
    for name in SKILLS:
        src = TEMPLATES / "skills" / name / "SKILL.md"
        actions.append(plan_seed(target, f".claude/skills/{name}/SKILL.md",
                                 render(src.read_text(encoding="utf-8"), values, f"{name}/SKILL.md"),
                                 frontmatter_keys=("name", "description")))
    if args.mcp:
        actions.append(plan_json(target, ".mcp.json", read_json(TEMPLATES / "mcp.fragment.json", "mcp fragment")))
        notes.append(".mcp.json fragment holds <placeholders>; replace them before use")

    if args.kit == "copy":
        actions.extend(plan_kit(target, args.kit_source, notes))
    elif args.kit == "print":
        if args.kit_source is None:
            notes.append("claude-hooks kit not found; no install command to print (use --kit-source)")
            return target, actions, notes
        installer = args.kit_source / "install-kit.ps1"
        notes.append("install the hook kit with:\n  powershell -NoProfile -ExecutionPolicy Bypass -File "
                     f"\"{installer}\" -ProjectDir \"{target}\"")
        if not (target / KIT_DEST / "guards").is_dir():
            actions.append(Action(KIT_DEST.as_posix(), "kept", drift=True,
                                  note="hooks are wired in settings.json but the kit is not installed yet"))
    return target, actions, notes


# ---------------------------------------------------------------- output

def diff_text(action: Action) -> str:
    old = (action.old or "").splitlines(keepends=True)
    new = (action.new or "").splitlines(keepends=True)
    a = "/dev/null" if action.old is None else f"a/{action.rel}"
    lines = list(difflib.unified_diff(old, new, a, f"b/{action.rel}"))
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def print_preview(actions, notes, out=None):
    out = out or sys.stdout
    for act in actions:
        if act.binary:
            if act.kind in ("create", "update"):
                out.write(f"{'+' if act.kind == 'create' else '~'} kit  {act.rel}"
                          + (f"  ({act.note})" if act.note else "") + "\n")
            continue
        if act.writes:
            out.write(diff_text(act))
        if act.kind in ("kept", "conflict") and act.note:
            out.write(f"! {act.rel}: {act.note}\n")
    summary = {}
    for act in actions:
        summary[act.kind] = summary.get(act.kind, 0) + 1
    out.write("summary: " + ", ".join(f"{k} {v}" for k, v in sorted(summary.items())) + "\n")
    for note in notes:
        out.write(f"note: {note}\n")


def apply_actions(target: Path, actions) -> int:
    written = 0
    for act in actions:
        if not act.writes:
            continue
        path = target / act.rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if act.binary:
            path.write_bytes(act.new)
        else:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(act.new)
        written += 1
    return written


# ---------------------------------------------------------------- commands

def cmd_init(args) -> int:
    target, actions, notes = build_plan(args)
    print_preview(actions, notes)
    if not args.apply:
        print("dry run: nothing written. Re-run with --apply to write.")
        return 0
    n = apply_actions(target, actions)
    print(f"applied: {n} file(s) written to {target}")
    return 0


def cmd_check(args) -> int:
    target, actions, notes = build_plan(args)
    drift = [a for a in actions if a.drift]
    for act in drift:
        label = {"create": "MISSING", "update": "DRIFTED", "conflict": "CONFLICT", "kept": "DRIFTED"}[act.kind]
        print(f"{label:9} {act.rel}" + (f"  {act.note}" if act.note else ""))
    for note in notes:
        print(f"note: {note}")
    if drift:
        print(f"drift: {len(drift)} item(s) differ from profile {args.profile!r}")
        return 1
    print(f"clean: {target} matches profile {args.profile!r}")
    return 0


def cmd_profiles(_args) -> int:
    profiles = read_json(HERE / "profiles.json", "profiles.json")
    for name, prof in profiles.items():
        if not name.startswith("_"):
            print(f"{name:9} {prof.get('description', '')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Bootstrap a governed Claude Code project.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "check"):
        p = sub.add_parser(name)
        p.add_argument("--target", required=True)
        p.add_argument("--profile", default="locked")
        p.add_argument("--config", type=Path)
        p.add_argument("--kit", choices=["copy", "print", "none"], default="copy")
        p.add_argument("--kit-source", type=Path, default=None)
        p.add_argument("--mcp", action="store_true")
        p.add_argument("--provider", choices=PROVIDERS)
        if name == "init":
            p.add_argument("--apply", action="store_true")
    sub.add_parser("profiles")
    return parser


def main(argv=None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        if getattr(args, "kit", "none") != "none" and args.kit_source is None:
            args.kit_source = default_kit()
        return {"init": cmd_init, "check": cmd_check, "profiles": cmd_profiles}[args.command](args)
    except BadInput as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
