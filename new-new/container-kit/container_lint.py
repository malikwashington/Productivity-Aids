#!/usr/bin/env python3
"""container_lint.py - lint a Dockerfile / Containerfile against a hardened-image baseline.

Answers "would this image pass a security review without a single comment?". Each rule is one a
reviewer in a locked-down environment will raise: mutable base images, root at runtime, no health
signal, remote code piped into a shell, secrets baked into layers, the build context leaking .env or
.git, compilers shipped to production, and an image nobody can trace back to a commit.

Usage:
    python container_lint.py <Dockerfile> [<Dockerfile> ...] [--config container-kit.json]
                             [--allowed-registry registry.example.com ...] [--allow-placeholder-digest]
                             [--ignore RULE ...] [--json]

Inputs:
    Dockerfile paths (or directories: every Dockerfile* / Containerfile* / *.dockerfile inside)
    --config                    JSON: allowed_registries, allow_placeholder_digest, ignore_rules
    --allowed-registry          registry host allowed in FROM (repeatable). If none configured,
                                the registry rule is off.
    --allow-placeholder-digest  accept @sha256:__PIN_DIGEST__ (templates only)

Rules:
    from-digest           FROM not pinned by @sha256:<64 hex>
    from-placeholder      FROM uses the template placeholder digest (unless allowed)
    from-registry         FROM registry not in the allowed list (bare names mean docker.io)
    user-root             final stage has no USER, or USER root / 0
    healthcheck           final stage has no HEALTHCHECK (or HEALTHCHECK NONE)
    add-remote            ADD with an http(s) URL - use a pinned, checksummed download instead
    pipe-to-shell         curl/wget output piped into sh/bash
    secret-env            ENV / ARG whose name looks like a secret (use RUN --mount=type=secret)
    dockerignore          no .dockerignore beside the Dockerfile, or it does not exclude .env and .git
    multi-stage           a compiled stack (SDK image or build command) in a single-stage file
    oci-labels            final stage lacks org.opencontainers.image.{revision,source,version}

Outputs:
    path:line rule message   (one per finding), or --json

Exit codes: 0 clean, 1 findings, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys

DIGEST = re.compile(r"@sha256:([0-9a-f]{64})$")
PLACEHOLDER = "@sha256:__PIN_DIGEST__"
SECRET_NAME = re.compile(r"(?i)(passw(or)?d|secret|token|api[_-]?key|private[_-]?key|credential|access[_-]?key|"
                         r"client[_-]?secret|conn(ection)?[_-]?str)")
PIPE_SHELL = re.compile(r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(ba|z|da)?sh\b")
COMPILED_IMAGE = re.compile(r"(?i)(golang|rust|maven|gradle|dotnet/sdk|/sdk:|openjdk|jdk|gcc|buildpack-deps|"
                            r"build-essential|mcr\.microsoft\.com/dotnet/sdk)")
BUILD_CMD = re.compile(r"\b(go build|cargo build|mvn |mvnw |gradle |gradlew |dotnet (publish|build)|"
                       r"npm run build|yarn build|tsc\b|javac |make\b|gcc |pip wheel)")
REQUIRED_LABELS = ("org.opencontainers.image.revision", "org.opencontainers.image.source",
                   "org.opencontainers.image.version")
ALL_RULES = ("from-digest", "from-placeholder", "from-registry", "user-root", "healthcheck", "add-remote",
             "pipe-to-shell", "secret-env", "dockerignore", "multi-stage", "oci-labels")


def instructions(text):
    """Yield (line_no, INSTRUCTION, args) with backslash continuations joined; comments skipped."""
    buf, start = "", 0
    for no, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if buf and s.startswith("#"):
            continue  # comment lines inside a continuation are ignored by docker
        if not buf and (not s or s.startswith("#")):
            continue
        if not buf:
            start = no
        if s.endswith("\\"):
            buf += s[:-1].rstrip() + " "
            continue
        buf += s
        parts = buf.split(None, 1)
        yield start, parts[0].upper(), parts[1] if len(parts) > 1 else ""
        buf = ""
    if buf.strip():
        parts = buf.split(None, 1)
        yield start, parts[0].upper(), parts[1] if len(parts) > 1 else ""


def expand(value, args):
    """Substitute ${VAR}, ${VAR:-default} and $VAR from global ARG defaults."""
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)",
                  lambda m: args.get(m.group(1) or m.group(3)) or (m.group(2) or ""), value)


def registry_of(image):
    first = image.split("/", 1)[0]
    if "/" in image and ("." in first or ":" in first or first == "localhost"):
        return first.lower()
    return "docker.io"


def kv_pairs(args):
    """Parse KEY=VALUE pairs (quoted values allowed) or the legacy 'KEY VALUE' form."""
    pairs = re.findall(r"""([A-Za-z_][A-Za-z0-9_.\-]*)=("(?:[^"\\]|\\.)*"|'[^']*'|\S*)""", args)
    if pairs:
        return [(k, v.strip("\"'")) for k, v in pairs]
    parts = args.split(None, 1)
    return [(parts[0], parts[1] if len(parts) > 1 else "")] if parts else []


def lint_text(text, path="Dockerfile", allowed_registries=(), allow_placeholder=False, dockerignore=None):
    """-> list of (line, rule, message). dockerignore: text of .dockerignore or None if absent."""
    out = []
    global_args, stage_names, stages = {}, set(), []
    seen_from = False
    for no, ins, args in instructions(text):
        if ins == "ARG":
            for k, v in kv_pairs(args):
                if not seen_from:
                    global_args[k] = expand(v, global_args)
                if SECRET_NAME.search(k):
                    out.append((no, "secret-env", "ARG %s looks like a secret; build args are stored in image "
                                                  "history - use RUN --mount=type=secret" % k))
            continue
        if ins == "FROM":
            seen_from = True
            toks = [t for t in args.split() if not t.startswith("--")]
            if not toks:
                out.append((no, "from-digest", "FROM without an image"))
                continue
            image = expand(toks[0], global_args)
            stage = {"line": no, "image": image, "user": None, "user_line": None, "health": None,
                     "labels": set(), "build_cmd": False}
            stages.append(stage)
            ref_is_stage = image.lower() in stage_names
            if len(toks) >= 3 and toks[1].lower() == "as":
                stage["name"] = toks[2].lower()
                stage_names.add(stage["name"])
            if ref_is_stage or image.lower() == "scratch":
                stage["inherits"] = image.lower()
                continue
            if image.endswith(PLACEHOLDER):
                if not allow_placeholder:
                    out.append((no, "from-placeholder", "%s: replace the placeholder with the real digest" % image))
            elif not DIGEST.search(image):
                out.append((no, "from-digest", "%s: pin with @sha256:<digest>" % image))
            if allowed_registries:
                reg = registry_of(image)
                if reg not in allowed_registries:
                    out.append((no, "from-registry", "%s: registry %s not in allowed list (%s)"
                                % (image, reg, ", ".join(allowed_registries))))
            continue
        if not stages:
            continue
        st = stages[-1]
        if ins == "USER":
            st["user"], st["user_line"] = args.strip().split(":")[0], no
        elif ins == "HEALTHCHECK":
            st["health"] = "none" if args.strip().upper().startswith("NONE") else "yes"
        elif ins == "LABEL":
            for k, _ in kv_pairs(args):
                st["labels"].add(k)
        elif ins == "ENV":
            for k, _ in kv_pairs(args):
                if SECRET_NAME.search(k):
                    out.append((no, "secret-env", "ENV %s looks like a secret; it is visible in every layer and "
                                                  "`docker inspect`" % k))
        elif ins == "ADD":
            if re.search(r"(?i)(^|\s)https?://", args):
                out.append((no, "add-remote", "ADD from a URL is unpinned and unverified; download with a "
                                              "checksum check or COPY from a pinned stage"))
        if ins == "RUN":
            if PIPE_SHELL.search(args):
                out.append((no, "pipe-to-shell", "remote script piped into a shell; download, verify sha256, "
                                                 "then run"))
            if BUILD_CMD.search(args):
                st["build_cmd"] = True

    if not stages:
        return [(1, "from-digest", "no FROM instruction")]
    final = stages[-1]
    # USER / HEALTHCHECK / LABEL are inherited from a parent stage in the same file
    by_name = {s["name"]: s for s in stages if s.get("name")}
    chain, cur = [final], final
    while cur.get("inherits") in by_name and by_name[cur["inherits"]] not in chain:
        cur = by_name[cur["inherits"]]
        chain.append(cur)
    user = next((s["user"] for s in chain if s["user"]), None)
    uline = next((s["user_line"] for s in chain if s["user"]), final["line"])
    if not user:
        out.append((final["line"], "user-root", "final stage runs as root (no USER); add a numeric non-root USER"))
    elif user.lower() in ("root", "0"):
        out.append((uline, "user-root", "final stage USER is root"))
    health = next((s["health"] for s in chain if s["health"]), None)
    if health != "yes":
        out.append((final["line"], "healthcheck", "final stage has no HEALTHCHECK" if not health
                    else "HEALTHCHECK NONE disables the health signal"))
    labels = set().union(*(s["labels"] for s in chain))
    missing = [l for l in REQUIRED_LABELS if l not in labels]
    if missing:
        out.append((final["line"], "oci-labels", "missing LABEL %s (see labels.py)" % ", ".join(missing)))
    if len(stages) == 1 and (COMPILED_IMAGE.search(final["image"]) or final["build_cmd"]):
        out.append((final["line"], "multi-stage", "compiled stack in a single stage ships the toolchain; "
                                                  "build in one stage, COPY --from into a runtime image"))
    if dockerignore is None:
        out.append((1, "dockerignore", "no .dockerignore beside %s; .env and .git would enter the build context"
                    % os.path.basename(path)))
    else:
        pats = [l.strip() for l in dockerignore.splitlines() if l.strip() and not l.strip().startswith("#")]
        for must in (".env", ".git"):
            if not any(fnmatch.fnmatch(must, p.lstrip("/").replace("**/", "")) for p in pats if not p.startswith("!")):
                out.append((1, "dockerignore", ".dockerignore does not exclude %s" % must))
    return sorted(out)


def find_dockerignore(dockerfile):
    """BuildKit looks for <Dockerfile>.dockerignore first, then .dockerignore in the context root."""
    for cand in (dockerfile + ".dockerignore", os.path.join(os.path.dirname(dockerfile) or ".", ".dockerignore")):
        if os.path.isfile(cand):
            with open(cand, encoding="utf-8") as fh:
                return fh.read()
    return None


def is_dockerfile(name):
    low = name.lower()
    return (low.startswith(("dockerfile", "containerfile")) or low.endswith((".dockerfile", ".containerfile"))) \
        and not low.endswith(".dockerignore")


def expand_paths(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for d, dirs, files in os.walk(p):
                dirs[:] = sorted(x for x in dirs if x not in (".git", "node_modules"))
                out += [os.path.join(d, f) for f in sorted(files) if is_dockerfile(f)]
        else:
            out.append(p)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lint Dockerfiles against a hardened baseline.")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--config")
    ap.add_argument("--allowed-registry", action="append", default=[])
    ap.add_argument("--allow-placeholder-digest", action="store_true")
    ap.add_argument("--ignore", action="append", default=[])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    cfg = {}
    if a.config:
        try:
            with open(a.config, encoding="utf-8") as fh:
                cfg = json.load(fh).get("container_lint", {})
        except (OSError, ValueError, AttributeError) as exc:
            print("config error: %s" % exc, file=sys.stderr)
            return 2
    registries = [r.lower() for r in a.allowed_registry + cfg.get("allowed_registries", [])]
    ignore = set(a.ignore + cfg.get("ignore_rules", []))
    unknown = ignore - set(ALL_RULES)
    if unknown:
        print("error: unknown rule(s): %s" % ", ".join(sorted(unknown)), file=sys.stderr)
        return 2
    files = expand_paths(a.paths)
    if not files:
        print("error: no Dockerfiles found", file=sys.stderr)
        return 2
    results = []
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        for line, rule, msg in lint_text(text, f, registries, a.allow_placeholder_digest or
                                         cfg.get("allow_placeholder_digest", False), find_dockerignore(f)):
            if rule not in ignore:
                results.append({"path": f.replace(os.sep, "/"), "line": line, "rule": rule, "msg": msg})
    if a.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            print("%s:%d %s %s" % (r["path"], r["line"], r["rule"], r["msg"]))
        print("%d file(s), %d finding(s)" % (len(files), len(results)), file=sys.stderr)
    return 1 if results else 0


if __name__ == "__main__":
    sys.exit(main())
