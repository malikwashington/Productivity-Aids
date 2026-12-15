#!/usr/bin/env python3
"""Claude Code PreToolUse guard: secrets, send/submit actions, confined agents,
browser clicks and protected data.

Reads the hook event on stdin and prints allow / ask / deny. Allowing is silent (exit 0,
no output), so the normal permission flow is untouched.

  * A hardcoded floor always runs, with no config and no third-party imports, so a
    missing or broken config never removes the basics. Config only adds.
  * Config unreadable: the floor still runs, everything else is allowed, and stderr
    says so. A bad config must not brick the session.
  * Config readable but evaluating it raises: that call is denied.
  * Unparseable event: denied, because we cannot tell what it is.
  * Stdlib only and JSON config, because the hook runs under whatever bare `python3`
    the shell finds.

Config is guard.config.json next to this file, or the path in $GUARD_CONFIG.
"""
import fnmatch
import json
import os
import re
import sys
import time

# A tool is a send if `send` (or `resend`) is a segment of its name (send_email, send_chat_message,
# send_draft), if it posts a chat message (post_message, chat.postMessage), or if its action, the part
# after the last "__", is exactly reply or forward. Segments, not substrings: SendMessage, the agent
# tool, and reply_comment are not sends here.
FLOOR_SEND_NAME = re.compile(r"(?:^|_|re)send(?:_|$)|(?:^|_)post_?message(?:_|$)")
FLOOR_SEND_ACTIONS = ("reply", "forward")
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")

# A browser-automation tool whose input carries submit-shaped content (click by the text
# "Submit", a form .submit()/requestSubmit(), typing "submit") is denied outright. A blind
# coordinate click has no label to inspect; config's browser_guard asks on those.
FLOOR_BROWSER_MARKER = "claude-in-chrome"
FLOOR_BROWSER_SUBMIT = re.compile(r"\bsubmit\b|requestSubmit", re.I)


def _resp(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason}}))
    sys.exit(0)


def deny(reason):
    _resp("deny", reason)


def allow():
    sys.exit(0)


def warn(msg):
    print("[guard] " + msg, file=sys.stderr)


def floor_check(tool, inp):
    low = tool.lower()
    if FLOOR_SEND_NAME.search(low) or low.rsplit("__", 1)[-1] in FLOOR_SEND_ACTIONS:
        return "[floor] '%s' looks like a send action; a human sends." % tool
    if FLOOR_BROWSER_MARKER in low:
        if FLOOR_BROWSER_SUBMIT.search(json.dumps(inp, ensure_ascii=False)):
            return ("[floor] browser action references a submit control ('%s'); "
                    "a human submits." % tool)
    return None


def load_config():
    path = os.environ.get("GUARD_CONFIG") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "guard.config.json")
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


def _confined_check(cfg, tool, agent_type):
    """Cap a named subagent at its listed tools.

    `agent_type` is supplied by the harness for subagent calls (the agent's `name:`) and
    is empty on the main thread, so this cannot confine a plain `claude -p` session; run
    those with `--tools ""` instead. Keep the agent's own `tools:` frontmatter in step:
    the two layers are redundant on purpose, so a deleted or edited agent file does not
    widen the agent."""
    caps = cfg.get("confined_agents")
    if not isinstance(caps, dict) or not agent_type:
        return None
    allowed = caps.get(agent_type)
    if allowed is None:
        return None
    if tool not in allowed:
        return ("[confined_agents] '%s' may use only %s; '%s' denied."
                % (agent_type, sorted(allowed), tool))
    return None


def _browser_snoozed(brz):
    """True while a person has deliberately silenced the browser_guard ask.

    Ordinary browser work is hundreds of clicks, and a guard that asks on every one gets
    clicked through. Touching the snooze file silences it for `snooze_minutes`, measured
    from the file's mtime, so it comes back on by itself; touch again to extend, delete
    to re-arm now. The submit floor is unaffected."""
    mins = brz.get("snooze_minutes", 0)
    name = brz.get("snooze_file", ".browser-guard-off")
    if isinstance(mins, bool) or not isinstance(mins, (int, float)) or mins <= 0:
        return False
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    try:
        age = (time.time() - os.path.getmtime(path)) / 60.0
    except OSError:
        return False
    if age >= mins:
        return False
    warn("browser_guard snoozed via %s, %d min left; the submit floor is still on."
         % (name, int(mins - age)))
    return True


def _bare_pat_re(pat):
    r"""Match a non-glob pattern at identifier boundaries, not as a raw substring.

    As a substring, `.env` matches `os.environ`. A symmetric `\b...\b` fails the other
    way: `.env` starts with a non-word character, so in `cat .env` the leading `\b`
    never holds and the real file slips through. The left side is therefore a
    lookbehind for "not after a word character or a dot"."""
    return re.compile(r"(?<![\w.])" + re.escape(pat) + r"(?![\w])")


def _path_hits(path, patterns):
    if not path:
        return None
    base = os.path.basename(path)
    for pat in patterns:
        if fnmatch.fnmatch(base, pat) or fnmatch.fnmatch(path, pat):
            return pat
        if "*" not in pat and _bare_pat_re(pat).search(path):
            return pat
    return None


def _bash_refs(cmd, patterns):
    if not cmd:
        return None
    # Glob patterns are matched against each path-like token, so `cat key.pem` and
    # `base64 gcp-service-account.json` are caught.
    tokens = [t for t in re.split(r"[\s'\"=:;|&()<>,]+", cmd) if t]
    for pat in patterns:
        if any(ch in pat for ch in "*?["):
            for tok in tokens:
                if fnmatch.fnmatch(tok, pat) or fnmatch.fnmatch(os.path.basename(tok), pat):
                    return pat
        elif pat and _bare_pat_re(pat).search(cmd):
            return pat
    return None


def evaluate(cfg, tool, inp, agent_type=""):
    """First hit wins: confined (deny) -> secret (deny) -> send (deny) ->
    browser snooze file (deny) -> browser (ask) -> data (ask)."""
    hit = _confined_check(cfg, tool, agent_type)
    if hit:
        return ("deny", hit)

    sec = cfg.get("secret_guard")
    if isinstance(sec, dict):
        pats = sec.get("protected_paths", []) or []
        dec = sec.get("decision", "deny")
        if tool in FILE_TOOLS or tool == "Read":
            # Reading a credential puts it in the transcript, which is a leak by itself.
            hit = _path_hits(inp.get("file_path", "") or inp.get("notebook_path", ""), pats)
            if hit:
                return (dec, "[secret_guard] %s touches a protected secret matching '%s'."
                        % (tool, hit))
        if tool == "Grep":
            # Grep prints matching lines, so a search of a secret file reads it.
            hit = _path_hits(inp.get("path", ""), pats) or _path_hits(inp.get("glob", ""), pats)
            if hit:
                return (dec, "[secret_guard] Grep searches a protected secret matching '%s'."
                        % hit)
        if tool == "Bash":
            hit = _bash_refs(inp.get("command", ""), pats)
            if hit:
                return (dec, "[secret_guard] Bash command references a protected secret "
                             "matching '%s'." % hit)

    snd = cfg.get("send_guard")
    if isinstance(snd, dict):
        dec = snd.get("decision", "deny")
        is_draft = snd.get("allow_drafts", True) and "create_draft" in tool
        if not is_draft and tool in (snd.get("blocked_tools", []) or []):
            return (dec, "[send_guard] '%s' sends on your behalf; a human sends." % tool)
        if tool == "Bash":
            cmd = inp.get("command", "") or ""
            for p in (snd.get("blocked_bash_patterns", []) or []):
                if re.search(p, cmd, re.I):
                    return (dec, "[send_guard] Bash command matches blocked pattern '%s'." % p)

    brz = cfg.get("browser_guard")
    if isinstance(brz, dict):
        # The snooze is for the person. An agent that could touch the file could silence the ask
        # it is subject to.
        name = brz.get("snooze_file", ".browser-guard-off")
        target = inp.get("file_path", "") or inp.get("notebook_path", "")
        if name and ((tool in FILE_TOOLS and os.path.basename(target) == name) or
                     (tool == "Bash" and _bare_pat_re(name).search(inp.get("command", "") or ""))):
            return ("deny", "[browser_guard] only a person may snooze the browser guard; "
                            "they touch %s from their own terminal." % name)
    if isinstance(brz, dict) and not _browser_snoozed(brz):
        for t in (brz.get("interaction_tools", []) or []):
            if t and t in tool:
                return (brz.get("decision", "ask"),
                        "[browser_guard] '%s' can click or change the page; confirm it is "
                        "not a submission." % tool)

    dat = cfg.get("data_guard")
    if isinstance(dat, dict) and tool in FILE_TOOLS:
        hit = _path_hits(inp.get("file_path", "") or inp.get("notebook_path", ""),
                         dat.get("protected_paths", []) or [])
        if hit:
            return (dat.get("decision", "ask"),
                    "[data_guard] editing human-authored data '%s'; confirm this is "
                    "intended." % hit)
    return None


def main():
    try:
        event = json.loads(sys.stdin.read())
        if not isinstance(event, dict):
            raise ValueError("event is not an object")
    except Exception:
        deny("[guard] could not parse the hook event (fail-closed).")
    tool = event.get("tool_name", "") or ""
    agent_type = event.get("agent_type", "") or ""
    inp = event.get("tool_input", {})
    if not isinstance(inp, dict):
        inp = {}

    hit = floor_check(tool, inp)
    if hit:
        deny(hit)

    cfg, err = load_config()
    if err:
        warn("config unusable (%s); running on the floor only." % err)
        allow()

    try:
        decision = evaluate(cfg, tool, inp, agent_type)
    except Exception as e:
        deny("[guard] error evaluating this call (fail-closed): %s" % e)
    if decision:
        _resp(decision[0], decision[1])
    allow()


if __name__ == "__main__":
    main()
