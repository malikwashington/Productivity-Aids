#!/usr/bin/env python3
"""change_window.py - gate a deployment on freeze periods and allowed change windows, per environment.

Answers "are we allowed to deploy to this environment right now - and if not, when?". Encodes the
change calendar as reviewed config instead of tribal knowledge, so a pipeline stops a Friday-night or
year-end deploy by itself, and an emergency override leaves a ticketed, attributed audit line.

Usage:
    python change_window.py check --config change-window.json --env prod [--at ISO] [--json]
                                  [--override-ticket CHG-123 --by <role-or-id> [--reason "..."]]
    python change_window.py list  --config change-window.json [--env prod] [--at ISO] [--days 90]
    python change_window.py gitlab-freezes --config change-window.json --env prod
    common: [--tz-fallback]  force the fixed UTC offsets from config (what happens without tzdata)

Inputs:
    --config   JSON (see change-window.example.json):
                 default_timezone        IANA name (default UTC)
                 fallback_utc_offsets    {"<IANA name>": "+HH:MM"} used when tzdata is missing
                 environments.<env>      timezone, windows: [{days: [Mon..Sun], start: "HH:MM",
                                         end: "HH:MM" | "24:00"}] (end <= start crosses midnight);
                                         no "windows" key = always open apart from freezes
                 freezes                 [{name, start, end (ISO; naive = freeze/default tz), envs: [...] or
                                         "*", allow_override: true|false, timezone}]
                 overrides_log           path (default overrides.jsonl beside the config)
                 override_ticket_pattern regex the ticket must match (optional)
    --at       ISO instant to evaluate (default now). A naive value is read in the env's timezone.

Outputs:
    check   OPEN (until ...) | FROZEN (<name> until ...) | CLOSED, each with the next opening;
            OVERRIDE when an emergency override was used (and appended to overrides.jsonl)
    list    upcoming freezes in the horizon, with local and UTC times
    gitlab-freezes  JSON for GitLab "Deploy freezes" (cron-based; see gitlab/README.md)

Exit codes: 0 open (or overridden), 1 frozen / closed / override refused, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
UTC_NAMES = {"UTC", "Etc/UTC", "Z", "GMT", "Etc/GMT"}
HORIZON_DAYS = 400


# --------------------------------------------------------------------------- time zones
class TzResolver:
    def __init__(self, fallbacks, force_fallback=False):
        self.fallbacks = fallbacks or {}
        self.force = force_fallback
        self.warned = set()
        self.cache = {}

    def get(self, name):
        if name in self.cache:
            return self.cache[name]
        tz = self._resolve(name)
        self.cache[name] = tz
        return tz

    def _resolve(self, name):
        if name in UTC_NAMES:
            return dt.timezone.utc
        if not self.force:
            try:
                from zoneinfo import ZoneInfo
                return ZoneInfo(name)
            except Exception:  # ImportError, ZoneInfoNotFoundError, ValueError: tzdata missing or bad name
                pass
        off = self.fallbacks.get(name)
        if off is None:
            raise ValueError("timezone %s unavailable (no tzdata) and no fallback_utc_offsets entry" % name)
        m = re.match(r"^([+-])(\d{2}):?(\d{2})$", off)
        if not m:
            raise ValueError("fallback offset for %s must look like +05:30 / -06:00" % name)
        delta = dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        if name not in self.warned:
            print("warning: using fixed offset %s for %s (no daylight-saving adjustment)" % (off, name),
                  file=sys.stderr)
            self.warned.add(name)
        return dt.timezone(-delta if m.group(1) == "-" else delta, name)


def parse_instant(text, tz):
    t = text.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    v = dt.datetime.fromisoformat(t)
    if v.tzinfo is None:
        v = v.replace(tzinfo=tz)
    return v.astimezone(dt.timezone.utc)


def hhmm(s):
    m = re.match(r"^(\d{1,2}):(\d{2})$", s or "")
    if not m or int(m.group(1)) > 24 or int(m.group(2)) > 59 or (int(m.group(1)) == 24 and m.group(2) != "00"):
        raise ValueError("bad time %r (use HH:MM, 24:00 allowed as end)" % s)
    return int(m.group(1)) * 60 + int(m.group(2))


# --------------------------------------------------------------------------- calendar
class Calendar:
    def __init__(self, cfg, force_fallback=False):
        if not isinstance(cfg, dict) or not isinstance(cfg.get("environments"), dict):
            raise ValueError("config needs an 'environments' object")
        self.cfg = cfg
        self.tz = TzResolver(cfg.get("fallback_utc_offsets"), force_fallback)
        self.default_tz = cfg.get("default_timezone", "UTC")
        self.envs = {}
        for name, e in cfg["environments"].items():
            wins = None
            if "windows" in e:
                wins = []
                for w in e["windows"]:
                    days = [d.lower()[:3] for d in w.get("days", [])]
                    if not days or any(d not in DAYS for d in days):
                        raise ValueError("env %s: window days must be Mon..Sun" % name)
                    wins.append({"days": {DAYS.index(d) for d in days}, "start": hhmm(w["start"]),
                                 "end": hhmm(w["end"])})
            self.envs[name] = {"tz": self.tz.get(e.get("timezone", self.default_tz)), "windows": wins,
                               "tz_name": e.get("timezone", self.default_tz)}
        self.freezes = []
        for f in cfg.get("freezes", []):
            for k in ("name", "start", "end"):
                if not f.get(k):
                    raise ValueError("freeze missing %s: %s" % (k, f))
            ftz = self.tz.get(f.get("timezone", self.default_tz))
            start, end = parse_instant(f["start"], ftz), parse_instant(f["end"], ftz)
            if end <= start:
                raise ValueError("freeze %s ends before it starts" % f["name"])
            envs = f.get("envs", "*")
            self.freezes.append({"name": f["name"], "start": start, "end": end,
                                 "envs": envs if envs == "*" else set(envs),
                                 "allow_override": f.get("allow_override", True), "reason": f.get("reason", "")})
        self.freezes.sort(key=lambda f: f["start"])

    def env(self, name):
        if name not in self.envs:
            raise ValueError("unknown env %r (configured: %s)" % (name, ", ".join(sorted(self.envs))))
        return self.envs[name]

    def freeze_at(self, env, t):
        for f in self.freezes:
            if (f["envs"] == "*" or env in f["envs"]) and f["start"] <= t < f["end"]:
                return f
        return None

    def in_window(self, env, t):
        e = self.env(env)
        if e["windows"] is None:
            return True
        loc = t.astimezone(e["tz"])
        minute, wd = loc.hour * 60 + loc.minute, loc.weekday()
        for w in e["windows"]:
            if w["end"] > w["start"]:
                if wd in w["days"] and w["start"] <= minute < w["end"]:
                    return True
            else:  # crosses midnight
                if (wd in w["days"] and minute >= w["start"]) or ((wd - 1) % 7 in w["days"] and minute < w["end"]):
                    return True
        return False

    def is_open(self, env, t):
        return self.freeze_at(env, t) is None and self.in_window(env, t)

    def _window_edges(self, env, t, days, which):
        e = self.env(env)
        if not e["windows"]:
            return []
        out = []
        d0 = t.astimezone(e["tz"]).date() - dt.timedelta(days=1)
        for i in range(days + 2):
            d = d0 + dt.timedelta(days=i)
            for w in e["windows"]:
                if d.weekday() not in w["days"]:
                    continue
                mins = w[which]
                day = d
                if which == "end" and w["end"] <= w["start"]:
                    day = d + dt.timedelta(days=1)
                local = dt.datetime.combine(day, dt.time()) + dt.timedelta(minutes=mins)
                out.append(local.replace(tzinfo=e["tz"]).astimezone(dt.timezone.utc))
        return out

    def next_open(self, env, t):
        cands = {t}
        cands.update(f["end"] for f in self.freezes if f["end"] > t)
        cands.update(c for c in self._window_edges(env, t, HORIZON_DAYS, "start") if c > t)
        for c in sorted(cands):
            if self.is_open(env, c):
                return c
        return None

    def next_close(self, env, t):
        cands = {f["start"] for f in self.freezes if f["start"] > t and (f["envs"] == "*" or env in f["envs"])}
        cands.update(c for c in self._window_edges(env, t, 8, "end") if c > t)
        for c in sorted(cands):
            if not self.is_open(env, c):
                return c
        return None


# --------------------------------------------------------------------------- commands
def fmt(t, tz):
    return "%s (%s)" % (t.astimezone(tz).strftime("%a %Y-%m-%d %H:%M %Z"), t.strftime("%Y-%m-%dT%H:%MZ"))


def do_check(cal, a, cfg_path):
    e = cal.env(a.env)
    t = parse_instant(a.at, e["tz"]) if a.at else dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    if bool(a.override_ticket) != bool(a.by):
        raise ValueError("an override needs both --override-ticket and --by")
    freeze = cal.freeze_at(a.env, t)
    in_win = cal.in_window(a.env, t)
    res = {"env": a.env, "at": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "open": freeze is None and in_win}
    if res["open"]:
        nc = cal.next_close(a.env, t)
        res["status"] = "OPEN"
        res["closes_at"] = nc.strftime("%Y-%m-%dT%H:%M:%SZ") if nc else None
        msg = "OPEN  %s at %s%s" % (a.env, fmt(t, e["tz"]), "; closes %s" % fmt(nc, e["tz"]) if nc else "")
        if a.override_ticket:
            msg += "  (override not needed, not logged)"
        return emit(a, res, msg, 0)
    nxt = cal.next_open(a.env, t)
    res["next_open"] = nxt.strftime("%Y-%m-%dT%H:%M:%SZ") if nxt else None
    if freeze:
        res.update(status="FROZEN", freeze=freeze["name"], freeze_until=freeze["end"].strftime("%Y-%m-%dT%H:%M:%SZ"))
        why = "FROZEN  %s: %s until %s" % (a.env, freeze["name"], fmt(freeze["end"], e["tz"]))
    else:
        res["status"] = "CLOSED"
        why = "CLOSED  %s: outside the allowed change windows at %s" % (a.env, fmt(t, e["tz"]))
    why += "\n  next opening: %s" % (fmt(nxt, e["tz"]) if nxt else "none within %d days" % HORIZON_DAYS)
    if not a.override_ticket:
        return emit(a, res, why, 1)
    if freeze and not freeze["allow_override"]:
        res["override"] = "refused"
        return emit(a, res, why + "\n  override REFUSED: freeze %s does not allow overrides" % freeze["name"], 1)
    pat = cal.cfg.get("override_ticket_pattern")
    if pat and not re.match(pat, a.override_ticket):
        raise ValueError("ticket %r does not match override_ticket_pattern" % a.override_ticket)
    log = a.overrides_log or cal.cfg.get("overrides_log") or "overrides.jsonl"
    if not os.path.isabs(log):
        log = os.path.join(os.path.dirname(os.path.abspath(cfg_path)), log)
    rec = {"logged_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "evaluated_at": res["at"],
           "env": a.env, "blocked_by": res["status"] + (":" + freeze["name"] if freeze else ""),
           "ticket": a.override_ticket, "by": a.by, "reason": a.reason or "",
           "ci_run": os.environ.get("GITHUB_RUN_ID") or os.environ.get("BUILD_BUILDID") or os.environ.get("CI_JOB_ID")}
    with open(log, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    res.update(status="OVERRIDE", override=rec)
    return emit(a, res, why + "\n  OVERRIDE accepted: ticket %s by %s - logged to %s" % (a.override_ticket, a.by, log), 0)


def emit(a, res, text, code):
    print(json.dumps(res, indent=2, default=str) if a.json else text)
    return code


def do_list(cal, a):
    tz = cal.env(a.env)["tz"] if a.env else cal.tz.get(cal.default_tz)
    t = parse_instant(a.at, tz) if a.at else dt.datetime.now(dt.timezone.utc)
    horizon = t + dt.timedelta(days=a.days)
    rows = [f for f in cal.freezes if f["end"] > t and f["start"] < horizon
            and (not a.env or f["envs"] == "*" or a.env in f["envs"])]
    if not rows:
        print("no freezes in the next %d days" % a.days)
    for f in rows:
        envs = "*" if f["envs"] == "*" else ",".join(sorted(f["envs"]))
        state = "ACTIVE " if f["start"] <= t else "UPCOMING"
        print("%s %-20s %s -> %s  envs=%s%s" % (state, f["name"], fmt(f["start"], tz), fmt(f["end"], tz), envs,
                                                "" if f["allow_override"] else "  (no overrides)"))
    return 0


def do_gitlab(cal, a):
    """GitLab Deploy Freezes are cron pairs; dated freezes become yearly-recurring crons - review them."""
    e = cal.env(a.env)
    out = []
    for f in cal.freezes:
        if not (f["envs"] == "*" or a.env in f["envs"]):
            continue
        s, en = f["start"].astimezone(e["tz"]), f["end"].astimezone(e["tz"])
        out.append({"freeze_start": "%d %d %d %d *" % (s.minute, s.hour, s.day, s.month),
                    "freeze_end": "%d %d %d %d *" % (en.minute, en.hour, en.day, en.month),
                    "cron_timezone": e["tz_name"], "_name": f["name"]})
    print(json.dumps(out, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Change freeze / window gate.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", required=True)
    common.add_argument("--at")
    common.add_argument("--tz-fallback", action="store_true")
    c = sub.add_parser("check", parents=[common])
    c.add_argument("--env", required=True)
    c.add_argument("--override-ticket")
    c.add_argument("--by")
    c.add_argument("--reason")
    c.add_argument("--overrides-log")
    c.add_argument("--json", action="store_true")
    l = sub.add_parser("list", parents=[common])
    l.add_argument("--env")
    l.add_argument("--days", type=int, default=90)
    g = sub.add_parser("gitlab-freezes", parents=[common])
    g.add_argument("--env", required=True)
    a = ap.parse_args(argv)
    try:
        with open(a.config, encoding="utf-8") as fh:
            cfg = json.load(fh)
        force = a.tz_fallback or os.environ.get("CHANGE_WINDOW_TZ_FALLBACK") == "1"
        cal = Calendar(cfg, force)
        if a.cmd == "check":
            return do_check(cal, a, a.config)
        if a.cmd == "list":
            return do_list(cal, a)
        return do_gitlab(cal, a)
    except (OSError, ValueError, KeyError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
