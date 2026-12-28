#!/usr/bin/env python3
"""config_contract.py - declare configuration once, then check, document and load it the same way everywhere.

Answers "is this environment's configuration complete, typed, free of literal secrets, and free of
production values that leaked into a non-production overlay?" - and lists EVERY problem in one run,
without ever printing a value.

The contract (config.json) declares each key once: name, type, required, secret, default, allowed,
pattern, description and per-environment overrides of those attributes. Values come from layers,
deep-merged in this order (later wins):

    contract default -> base.json -> <env>.json -> local.json (gitignored) -> APP_* environment variables

Usage:
    python config_contract.py check     --config config.json --env dev [--explain] [--json]
    python config_contract.py example   --config config.json [--out .env.example]
    python config_contract.py env-diff  --example .env.example (--env-file .env | --environ) [--strict]
    python config_contract.py doc       --config config.json [--out CONFIG.md]
    python config_contract.py render    --config config.json --env dev [--out dev.env]
    python config_contract.py preflight --config config.json --env prod [--out gates.preflight.json]
    python config_contract.py loader    --config config.json --lang python|node|dotnet|java|sh|powershell [--out FILE]

Inputs:
    --config     the contract (copy config-contract.example.json). Its "layers_dir" (relative to the
                 contract) holds base.json, <env>.json and local.json. Key names are dotted paths
                 ("db.host"); in layer files they are nested objects; the env var is
                 <prefix><NAME upper, dots to underscores> ("APP_DB_HOST").
    --env        one of the contract's "environments".
    --explain    print which layer set each key (secret literals shown as <redacted>).

Refusals (each is an error, exit 1):
    - a secret key holding a literal in a file layer (it must be a secret://<tenant>/<env>/<name> ref)
    - any non-secret value that looks like a credential (token shapes, key-ish names)
    - a value matching a "prod_markers" regex while --env is not a production environment
      (segregation tripwire), and a local.json present when --env is production
    - unknown keys in a layer file, type/enum/pattern violations, missing required keys

Outputs:
    check: one line per error, then a summary; --json gives a machine report.
    render: the resolved file layers for one env as dotenv (secret:// refs only), refused unless
            check passes - the loaders read environment variables, so this is what a deploy injects.
    example / doc / render / preflight / loader write the file named by --out, or stdout.

Exit codes: 0 clean, 1 errors found (check, env-diff), 2 bad input or config (fail closed).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TYPES = ("str", "int", "float", "bool", "url", "enum", "path", "duration")
LANG_FILES = {"python": "config_loader.py", "node": "configLoader.js", "dotnet": "ConfigLoader.cs",
              "java": "ConfigLoader.java", "sh": "config_loader.sh", "powershell": "ConfigLoader.ps1"}
ATTRS = ("type", "required", "secret", "default", "allowed", "pattern", "description")
DURATION = re.compile(r"^(\d+)(ms|s|m|h|d)?$")
DURATION_UNITS = {None: 1, "ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
URL = re.compile(r"^[a-z][a-z0-9+.-]*://[^\s/]+(/\S*)?$", re.I)
SECRET_REF = re.compile(r"^secret://[a-z0-9_.-]+/[a-z0-9_.-]+/[A-Za-z0-9_./-]+$")
SECRET_SHAPES = [  # a subset of the secrets-scan module; copied so this module stands alone
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{25,}")),
    ("url-credentials", re.compile(r"://[^/\s:@'\"]{1,64}:[^@\s/'\"]{1,64}@")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{36,}\b")),
    ("azure-sas-sig", re.compile(r"(?i)[?&]sig=[A-Za-z0-9%]{20,}")),
    ("google-api-key", re.compile(r"\bAIza[A-Za-z0-9_\-]{35}\b")),
    ("connection-string-password", re.compile(r"(?i)\b(password|pwd)\s*=\s*[^;\s]{4,}")),
]
SECRETISH_NAME = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|private[_-]?key|credential)")


class ConfigError(Exception):
    """Bad input: the contract itself is unusable. Exit 2."""


# ---------------------------------------------------------------- dotenv (stdlib)

def parse_dotenv(text: str) -> list:
    """Return [(key, value, line_no)] in file order; duplicates are kept so callers can report them."""
    out = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip(), val.strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", key):
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            q, val = val[0], val[1:-1]
            if q == '"':
                val = val.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
        else:
            val = re.split(r"\s+#", val, maxsplit=1)[0].rstrip()
        out.append((key, val, n))
    return out


def load_env(path=".env", override: bool = False, environ=None) -> dict:
    """Load a dotenv file into the environment. Existing variables win unless override=True.
    Returns the {key: value} pairs that were actually set. A missing file loads nothing."""
    environ = os.environ if environ is None else environ
    p = Path(path)
    if not p.is_file():
        return {}
    applied = {}
    for key, val, _ in parse_dotenv(p.read_text(encoding="utf-8-sig")):
        if override or key not in environ:
            environ[key] = val
            applied[key] = val
    return applied


# ---------------------------------------------------------------- contract

def read_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"{what} not found: {path}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"{what} is not valid JSON: {path}: {e}")


def load_contract(path) -> dict:
    path = Path(path)
    c = read_json(path, "contract")
    if not isinstance(c, dict) or not isinstance(c.get("keys"), list) or not c["keys"]:
        raise ConfigError("contract needs a non-empty \"keys\" list")
    c.setdefault("prefix", "APP_")
    c.setdefault("environments", ["dev", "test", "prod"])
    c.setdefault("prod_environments", ["prod"])
    c.setdefault("prod_markers", [])
    c.setdefault("layers_dir", "config")
    c["_dir"] = path.parent
    try:
        c["_markers"] = [re.compile(m) for m in c["prod_markers"]]
    except re.error as e:
        raise ConfigError(f"bad prod_markers regex: {e}")
    seen = set()
    for k in c["keys"]:
        name = k.get("name")
        if not name or not re.match(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$", name):
            raise ConfigError(f"key name must be lower dotted snake case: {name!r}")
        if name in seen:
            raise ConfigError(f"duplicate key in contract: {name}")
        seen.add(name)
        k.setdefault("type", "str")
        if k["type"] not in TYPES:
            raise ConfigError(f"{name}: unknown type {k['type']!r} (one of {', '.join(TYPES)})")
        if k["type"] == "enum" and not k.get("allowed"):
            raise ConfigError(f"{name}: enum needs \"allowed\"")
        if k.get("pattern"):
            try:
                re.compile(k["pattern"])
            except re.error as e:
                raise ConfigError(f"{name}: bad pattern: {e}")
        if k.get("secret") and k.get("default") not in (None, ""):
            raise ConfigError(f"{name}: a secret key may not carry a default in the contract")
        for env in (k.get("env") or {}):
            if env not in c["environments"]:
                raise ConfigError(f"{name}: override for undeclared environment {env!r}")
    return c


def env_var(contract: dict, name: str) -> str:
    return contract["prefix"] + name.upper().replace(".", "_")


def spec_for(key: dict, env) -> dict:
    """Key attributes with the per-environment override applied."""
    s = {a: key.get(a) for a in ATTRS}
    s["name"] = key["name"]
    s.update((key.get("env") or {}).get(env or "", {}))
    s["required"] = bool(s.get("required"))
    s["secret"] = bool(s.get("secret"))
    return s


def flatten(d, prefix="") -> dict:
    out = {}
    for k, v in d.items():
        p = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict) and v:
            out.update(flatten(v, p))
        else:
            out[p] = v
    return out


def deep_merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def layer_files(contract: dict, env: str) -> list:
    d = contract["_dir"] / contract["layers_dir"]
    return [("base.json", d / "base.json"), (f"{env}.json", d / f"{env}.json"), ("local.json", d / "local.json")]


# ---------------------------------------------------------------- resolve + check

def resolve(contract: dict, env: str, environ=None) -> tuple:
    """Return (values, sources, layers_seen, errors). values/sources are keyed by dotted name."""
    environ = os.environ if environ is None else environ
    keys = {k["name"]: k for k in contract["keys"]}
    values, sources, errors, seen = {}, {}, [], []
    for k in keys.values():
        d = spec_for(k, env).get("default")
        if d is not None:
            values[k["name"]], sources[k["name"]] = d, "default"
    merged = {}
    for label, path in layer_files(contract, env):
        if not path.is_file():
            continue
        data = read_json(path, f"layer {label}")
        if not isinstance(data, dict):
            raise ConfigError(f"layer {label} must be a JSON object")
        seen.append(label)
        merged = deep_merge(merged, data)
        for name, val in flatten(data).items():
            if name not in keys:
                errors.append((name, label, "unknown key (not in the contract; typo?)"))
                continue
            values[name], sources[name] = val, label
            if spec_for(keys[name], env)["secret"] and val not in (None, "") and not is_ref(val):
                errors.append((name, label, "secret holds a literal; use a secret://<tenant>/<env>/<name> reference"))
    for name in keys:
        var = env_var(contract, name)
        if var in environ:
            values[name], sources[name] = environ[var], f"env:{var}"
    return values, sources, seen, errors


def is_ref(v) -> bool:
    return isinstance(v, str) and bool(SECRET_REF.match(v))


def coerce(spec: dict, val):
    """Return (typed_value, problem_or_None). Problems never include the value."""
    t = spec["type"]
    s = val if isinstance(val, str) else None
    try:
        if t == "bool":
            if isinstance(val, bool):
                return val, None
            m = {"true": True, "1": True, "yes": True, "on": True, "false": False, "0": False, "no": False, "off": False}
            if s is not None and s.strip().lower() in m:
                return m[s.strip().lower()], None
            return None, "not a bool (true/false/1/0/yes/no)"
        if t == "int":
            if isinstance(val, bool) or isinstance(val, float):
                return None, "not an int"
            return int(val), None
        if t == "float":
            if isinstance(val, bool):
                return None, "not a float"
            return float(val), None
        if t == "duration":
            m = DURATION.match(str(val).strip()) if not isinstance(val, bool) else None
            if not m:
                return None, "not a duration (e.g. 30s, 5m, 2h, 1d, or plain seconds)"
            return int(m.group(1)) * DURATION_UNITS[m.group(2)], None
    except (TypeError, ValueError):
        return None, f"not a {t}"
    if not isinstance(val, str):
        return None, f"not a {t} (expected a string)"
    if t == "url" and not URL.match(val):
        return None, "not a URL (scheme://host[/path])"
    if t == "path" and not val.strip():
        return None, "empty path"
    return val, None


def check(contract: dict, env: str, environ=None) -> dict:
    if env not in contract["environments"]:
        raise ConfigError(f"--env {env!r} is not one of {contract['environments']}")
    is_prod = env in contract["prod_environments"]
    values, sources, seen, errors = resolve(contract, env, environ)
    if is_prod and "local.json" in seen and not contract.get("allow_local_in_prod"):
        errors.append(("*", "local.json", "segregation: local.json must not be present for a production environment"))
    for k in contract["keys"]:
        spec, name = spec_for(k, env), k["name"]
        src, val = sources.get(name, "-"), values.get(name)
        if val is None or val == "":
            if spec["required"]:
                errors.append((name, src, f"required but not set (set it in a layer or {env_var(contract, name)})"))
            continue
        text = val if isinstance(val, str) else json.dumps(val)
        if not is_prod:
            for i, m in enumerate(contract["_markers"], 1):
                if m.search(text):
                    errors.append((name, src, f"segregation: matches prod marker #{i} while env is '{env}'"))
        if spec["secret"]:
            continue  # a ref or an injected env value; never typed, never inspected further
        if is_ref(val):
            errors.append((name, src, "secret:// reference on a key not declared secret"))
            continue
        shape = next((lbl for lbl, rx in SECRET_SHAPES if rx.search(text)), None)
        if shape:
            errors.append((name, src, f"value looks like a credential ({shape}); declare the key secret and use a secret:// ref"))
            continue
        if SECRETISH_NAME.search(name):
            errors.append((name, src, "key name reads as a credential but is not declared secret"))
        v, problem = coerce(spec, val)
        if problem:
            errors.append((name, src, problem))
            continue
        if spec.get("allowed") and v not in spec["allowed"]:
            errors.append((name, src, f"not one of the {len(spec['allowed'])} allowed values"))
        if spec.get("pattern") and not re.fullmatch(spec["pattern"], str(v)):
            errors.append((name, src, "does not match the declared pattern"))
    return {"env": env, "layers": seen, "errors": [{"key": a, "layer": b, "problem": c} for a, b, c in errors],
            "sources": sources, "values": {n: display(contract, n, values.get(n), env) for n in sources}}


def display(contract, name, val, env):
    k = next(k for k in contract["keys"] if k["name"] == name)
    text = val if isinstance(val, str) else json.dumps(val)
    if spec_for(k, env)["secret"] or SECRETISH_NAME.search(name) or any(rx.search(text) for _, rx in SECRET_SHAPES):
        return val if is_ref(val) else ("<redacted>" if val not in (None, "") else "")
    return val


# ---------------------------------------------------------------- generators

def gen_env_example(contract: dict) -> str:
    lines = ["# generated by config_contract.py example - copy to .env (never commit .env)", ""]
    for k in contract["keys"]:
        s = spec_for(k, None)
        flags = [s["type"], "required" if s["required"] else "optional"] + (["secret"] if s["secret"] else [])
        if s.get("description"):
            lines.append(f"# {s['description']}")
        lines.append(f"# {', '.join(flags)}" + (f"; one of: {', '.join(map(str, s['allowed']))}" if s.get("allowed") else ""))
        default = "" if s["secret"] or s.get("default") is None else s["default"]
        if isinstance(default, bool):
            default = str(default).lower()
        lines.append(f"{env_var(contract, k['name'])}={default}")
        lines.append("")
    return "\n".join(lines)


def env_diff(example_text: str, actual: list, prefix: str, strict: bool) -> tuple:
    """actual: [(key, value, line)] from a .env file or the environment. Returns (findings, exit_code)."""
    ex = parse_dotenv(example_text)
    ex_keys = [k for k, _, _ in ex]
    act_keys = [k for k, _, _ in actual]
    f = []
    for k in sorted({k for k in ex_keys if ex_keys.count(k) > 1}):
        f.append(("duplicate", k, "repeated in .env.example"))
    for k in sorted({k for k in act_keys if act_keys.count(k) > 1}):
        f.append(("duplicate", k, f"repeated in actual ({act_keys.count(k)} times; the last one wins)"))
    act = {k: v for k, v, _ in actual}
    for k in dict.fromkeys(ex_keys):
        if k not in act:
            f.append(("missing", k, "in .env.example, not in actual"))
        elif act[k].strip() == "":
            f.append(("empty", k, "present but empty"))
    for k in dict.fromkeys(act_keys):
        if k not in ex_keys and (not prefix or k.startswith(prefix)):
            f.append(("extra", k, "not in .env.example"))
    bad = [x for x in f if x[0] != "extra" or strict]
    return f, (1 if bad else 0)


def gen_render(contract: dict, env: str, environ=None) -> str:
    """The resolved file layers for one environment as dotenv lines, for injection at deploy time.
    Refuses unless check passes; secrets are emitted only as their secret:// references."""
    r = check(contract, env, environ if environ is not None else {})
    if r["errors"]:
        raise ConfigError(f"render {env}: check reports {len(r['errors'])} error(s); run check first")
    values, _, _, _ = resolve(contract, env, {})
    lines = [f"# rendered by config_contract.py render --env {env}; secrets are references, not values"]
    for k in contract["keys"]:
        v = values.get(k["name"])
        if v is None:
            continue
        if isinstance(v, bool):
            v = str(v).lower()
        lines.append(f"{env_var(contract, k['name'])}={v}")
    return "\n".join(lines) + "\n"


def gen_doc(contract: dict) -> str:
    envs = contract["environments"]
    out = ["# Configuration", "", "Generated by `config_contract.py doc` from the contract. Do not edit by hand.", "",
           f"Layers, later wins: contract default, `base.json`, `<env>.json`, `local.json` (gitignored), "
           f"`{contract['prefix']}*` environment variables. Environments: {', '.join(envs)}.", "",
           "| Key | Env var | Type | Required | Secret | Default | Constraint | Per-env | Description |",
           "|---|---|---|---|---|---|---|---|---|"]
    def esc(x):
        x = json.dumps(x) if isinstance(x, (bool, list)) else str(x)
        return x.replace("|", "\\|").replace("\n", " ")
    for k in contract["keys"]:
        s = spec_for(k, None)
        cons = ", ".join(map(str, s["allowed"])) if s.get("allowed") else (f"`{esc(s['pattern'])}`" if s.get("pattern") else "")
        per = "; ".join(f"{e}: " + ", ".join(f"{a}={esc(v)}" for a, v in o.items()) for e, o in (k.get("env") or {}).items())
        d = "" if s["secret"] or s.get("default") is None else f"`{esc(s['default'])}`"
        out.append(f"| `{k['name']}` | `{env_var(contract, k['name'])}` | {s['type']} | {'yes' if s['required'] else 'no'} | "
                   f"{'yes' if s['secret'] else 'no'} | {d} | {cons} | {per} | {esc(s.get('description') or '')} |")
    return "\n".join(out) + "\n"


def gen_preflight(contract: dict, env: str) -> dict:
    if env not in contract["environments"]:
        raise ConfigError(f"--env {env!r} is not one of {contract['environments']}")
    checks = []
    for k in contract["keys"]:
        s = spec_for(k, env)
        if s["required"] and s.get("default") in (None, ""):
            v = env_var(contract, k["name"])
            checks.append({"name": f"{v} set ({env})", "type": "envVarSet", "var": v})
    return {"preflight": {"checks": checks}}


def java_str(v) -> str:
    """A Java string literal (or null). Octal escapes only: Java pre-processes \\u escapes in source."""
    if v is None:
        return "null"
    out = []
    for ch in v:
        if ch in "\\\"":
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append("\\%03o" % ord(ch))
        elif ord(ch) > 126:
            raise ConfigError("java loader: non-ASCII characters in the contract are not supported")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def gen_loader(contract: dict, lang: str) -> str:
    if lang not in LANG_FILES:
        raise ConfigError(f"--lang must be one of {', '.join(LANG_FILES)}")
    tpl = (HERE / "templates" / lang / LANG_FILES[lang]).read_text(encoding="utf-8")
    rows = []
    for k in contract["keys"]:
        s = spec_for(k, None)
        rows.append({"name": k["name"], "env": env_var(contract, k["name"]), "type": s["type"],
                     "required": s["required"], "secret": s["secret"],
                     "default": None if s.get("default") is None else str(s["default"]).lower() if isinstance(s["default"], bool) else str(s["default"]),
                     "allowed": [str(a) for a in s.get("allowed") or []], "pattern": s.get("pattern") or ""})
    js = json.dumps(rows, indent=2)
    subs = {"KEYS_JSON": js, "KEYS_PY": repr(js), "KEYS_CS": js.replace('"', '""'),
            "KEYS_JAVA": ",\n".join("        {" + ", ".join(java_str(x) for x in (
                r["env"], r["type"], str(r["required"]).lower(), str(r["secret"]).lower(),
                r["default"], "\037".join(r["allowed"]), r["pattern"])) + "}" for r in rows),
            "KEYS_SH": "\n".join("\x1f".join((r["env"], r["type"], "1" if r["required"] else "0", "1" if r["secret"] else "0",
                                            r["default"] if r["default"] is not None else "", ",".join(r["allowed"]), r["pattern"])) for r in rows),
            "PREFIX": contract["prefix"]}
    def rep(m):
        if m.group(1) not in subs:
            raise ConfigError(f"template {lang}: unknown placeholder {m.group(0)}")
        return subs[m.group(1)]
    # the Python template quotes its placeholder ("@@KEYS_PY@@") so the template itself parses
    tpl = tpl.replace('"@@KEYS_PY@@"', "@@KEYS_PY@@")
    return re.sub(r"@@([A-Z_]+)@@", rep, tpl)


# ---------------------------------------------------------------- CLI

def write_out(text: str, out) -> None:
    if out:
        with open(Path(out), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(text)
        print(f"wrote {out}", file=sys.stderr)
    else:
        sys.stdout.write(text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Declare configuration once; check, document and load it.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check"); p.add_argument("--config", required=True); p.add_argument("--env", required=True)
    p.add_argument("--explain", action="store_true"); p.add_argument("--json", action="store_true")
    for name in ("example", "doc"):
        p = sub.add_parser(name); p.add_argument("--config", required=True); p.add_argument("--out")
    p = sub.add_parser("env-diff"); p.add_argument("--example", required=True)
    g = p.add_mutually_exclusive_group(required=True); g.add_argument("--env-file"); g.add_argument("--environ", action="store_true")
    p.add_argument("--prefix", default="APP_", help="with --environ, only variables with this prefix count as extra")
    p.add_argument("--strict", action="store_true", help="extra keys fail too")
    p = sub.add_parser("render"); p.add_argument("--config", required=True); p.add_argument("--env", required=True); p.add_argument("--out")
    p = sub.add_parser("preflight"); p.add_argument("--config", required=True); p.add_argument("--env", required=True); p.add_argument("--out")
    p = sub.add_parser("loader"); p.add_argument("--config", required=True); p.add_argument("--lang", required=True); p.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "env-diff":
            ex = Path(a.example)
            if not ex.is_file():
                raise ConfigError(f"not found: {ex}")
            if a.environ:
                actual = [(k, v, 0) for k, v in sorted(os.environ.items())]
            else:
                ef = Path(a.env_file)
                actual = parse_dotenv(ef.read_text(encoding="utf-8-sig")) if ef.is_file() else []
                if not ef.is_file():
                    print(f"note: {ef} not found; treating it as empty", file=sys.stderr)
            findings, rc = env_diff(ex.read_text(encoding="utf-8-sig"), actual, a.prefix if a.environ else "", a.strict)
            for kind, key, why in findings:
                print(f"{kind.upper():9} {key}  {why}")
            print(f"env-diff: {len(findings)} finding(s)" + ("" if rc == 0 else " - FAIL"))
            return rc
        c = load_contract(a.config)
        if a.cmd == "check":
            r = check(c, a.env)
            if a.json:
                rep = {k: r[k] for k in ("env", "layers", "errors", "sources")}
                if a.explain:
                    rep["values"] = r["values"]
                print(json.dumps(rep, indent=2))
            else:
                if a.explain:
                    for k in c["keys"]:
                        n = k["name"]
                        print(f"  {n:32} {r['sources'].get(n, '(unset)'):24} {json.dumps(r['values'].get(n)) if n in r['values'] else ''}")
                for e in r["errors"]:
                    print(f"ERROR  {e['key']}  [{e['layer']}]  {e['problem']}")
                print(f"check {a.env}: layers {', '.join(r['layers']) or '(none)'}; {len(r['errors'])} error(s)")
            return 1 if r["errors"] else 0
        if a.cmd == "example":
            write_out(gen_env_example(c), a.out)
        elif a.cmd == "doc":
            write_out(gen_doc(c), a.out)
        elif a.cmd == "render":
            write_out(gen_render(c, a.env), a.out)
        elif a.cmd == "preflight":
            write_out(json.dumps(gen_preflight(c, a.env), indent=2) + "\n", a.out)
        elif a.cmd == "loader":
            write_out(gen_loader(c, a.lang), a.out)
        return 0
    except ConfigError as e:
        print(f"config-contract: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
