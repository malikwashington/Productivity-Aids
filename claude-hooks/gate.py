#!/usr/bin/env python3
"""Claude Code Stop hook: block ending a turn while a required QA step is pending.

Scans per-item JSON records (globs relative to the session's cwd) for a status that
means "built but not yet checked". If any match, the stop is blocked once with the
command to run, so the check cannot be silently skipped.

Fails open, unlike guard.py: a Stop hook that blocked on its own errors would trap the
user in a turn they cannot end. Any parse, config or scan error allows the stop with a
note on stderr. It also honours `stop_hook_active`: after one block in a continuation
chain it allows the next stop and only warns, so it can never loop.

Config is gate.config.json next to this file, or the path in $GATE_CONFIG.
"""
import glob
import json
import os
import sys


def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}))
    sys.exit(0)


def allow():
    sys.exit(0)


def warn(msg):
    print("[gate] " + msg, file=sys.stderr)


def load_config():
    path = os.environ.get("GATE_CONFIG") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "gate.config.json")
    if not os.path.exists(path):
        return None, "no config at %s" % path
    try:
        with open(path) as f:
            data = json.load(f)
    except Exception as e:
        return None, "parse error: %s" % e
    if not isinstance(data, dict):
        return None, "config is not a JSON object"
    return data, None


def scan(cfg, base):
    """[{gate, id, remediation}] for every record whose status is pending."""
    pending = []
    for g in (cfg.get("gates") or []):
        if not isinstance(g, dict):
            continue
        pattern = os.path.join(base, g.get("records_glob", "records/*.json"))
        field = g.get("status_field", "status")
        statuses = set(g.get("pending_statuses", []) or [])
        for f in glob.glob(pattern, recursive=True):
            try:
                with open(f) as fh:
                    rec = json.load(fh)
            except Exception:
                continue
            if isinstance(rec, dict) and rec.get(field) in statuses:
                pending.append({"gate": g.get("name", "QA gate"),
                                "id": os.path.basename(f),
                                "remediation": g.get("remediation", "(run the QA step)")})
    return pending


def reason_text(pending):
    by_rem = {}
    for p in pending:
        by_rem.setdefault(p["remediation"], []).append(p)
    lines = ["%d item(s) were built but not checked. Run the check before finishing."
             % len(pending)]
    for rem, items in by_rem.items():
        shown = ", ".join(i["id"] for i in items[:5])
        more = "" if len(items) <= 5 else " (+%d more)" % (len(items) - 5)
        lines.append("  %s: %s%s" % (items[0]["gate"], shown, more))
        lines.append("  -> run: %s" % rem)
    lines.append("This reminder fires once per turn.")
    return "\n".join(lines)


def main():
    try:
        event = json.loads(sys.stdin.read())
        if not isinstance(event, dict):
            raise ValueError("event is not an object")
    except Exception:
        warn("could not parse the Stop event; allowing (fail-open).")
        allow()

    cfg, err = load_config()
    if err:
        warn("config unusable (%s); allowing (fail-open)." % err)
        allow()

    try:
        pending = scan(cfg, event.get("cwd") or os.getcwd())
    except Exception as e:
        warn("scan error (%s); allowing (fail-open)." % e)
        allow()

    if not pending:
        allow()
    if event.get("stop_hook_active"):
        warn("%d item(s) still pending after a reminder; allowing to avoid a loop."
             % len(pending))
        allow()
    block(reason_text(pending))


if __name__ == "__main__":
    main()
