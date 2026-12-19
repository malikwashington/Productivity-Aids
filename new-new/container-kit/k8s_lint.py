#!/usr/bin/env python3
"""k8s_lint.py - line-based check that Kubernetes workloads meet the restricted security baseline.

Answers "will these manifests be admitted by a namespace enforcing Pod Security 'restricted', and is
every namespace default-deny on the network?" - before you find out from a rejected rollout. No
cluster, no kubectl, no YAML library: it reads the manifests as text, so it runs anywhere.

Usage:
    python k8s_lint.py <file-or-dir> [...] [--allow-placeholder-digest] [--no-netpol] [--ignore RULE] [--json]

Inputs:
    *.yaml / *.yml files (directories are searched recursively; multi-document files are split on ---)
    --allow-placeholder-digest  accept image ...@sha256:__PIN_DIGEST__ (templates)
    --no-netpol                 skip the per-namespace default-deny NetworkPolicy check

Rules (workloads: Pod, Deployment, StatefulSet, DaemonSet, ReplicaSet, Job, CronJob):
    run-as-non-root        no `runAsNonRoot: true` (pod or container), or runAsUser: 0 / runAsNonRoot: false
    seccomp                no seccompProfile type RuntimeDefault / Localhost
    privilege-escalation   a container without `allowPrivilegeEscalation: false`
    read-only-rootfs       a container without `readOnlyRootFilesystem: true`
    drop-all               a container whose capabilities do not drop ALL
    privileged             `privileged: true`
    host-namespace         hostNetwork / hostPID / hostIPC true
    image-digest           container image not pinned by @sha256 (placeholder allowed with the flag)
    netpol-default-deny    a namespace (declared or used) with no NetworkPolicy that selects all pods
                           ({}) and lists both Ingress and Egress policyTypes

Outputs:
    path:line rule message, or --json

Exit codes: 0 clean, 1 findings, 2 bad input.
Limitations: text-based; YAML anchors, Helm templates and kustomize overlays are not rendered first
(render with `helm template` / `kustomize build` and lint the output).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

WORKLOADS = {"Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "CronJob"}
RULES = ("run-as-non-root", "seccomp", "privilege-escalation", "read-only-rootfs", "drop-all", "privileged",
         "host-namespace", "image-digest", "netpol-default-deny")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}\s*$")
PLACEHOLDER = "@sha256:__PIN_DIGEST__"


def split_docs(text):
    """-> [(start_line, [lines])] split on '---' separator lines."""
    docs, cur, start = [], [], 1
    for no, line in enumerate(text.splitlines(), 1):
        if re.match(r"^---\s*(#.*)?$", line):
            if any(l.strip() and not l.strip().startswith("#") for l in cur):
                docs.append((start, cur))
            cur, start = [], no + 1
            continue
        cur.append(line)
    if any(l.strip() and not l.strip().startswith("#") for l in cur):
        docs.append((start, cur))
    return docs


def indent(line):
    return len(line) - len(line.lstrip(" "))


def strip_comment(line):
    return re.sub(r"\s+#.*$", "", line) if not line.lstrip().startswith("#") else ""


def doc_kind(lines):
    for l in lines:
        m = re.match(r"^kind:\s*([A-Za-z]+)", l)
        if m:
            return m.group(1)
    return None


def doc_namespace(lines):
    in_meta = False
    for l in lines:
        if re.match(r"^metadata:\s*$", l):
            in_meta = True
            continue
        if in_meta and l.strip() and indent(l) == 0:
            in_meta = False
        if in_meta:
            m = re.match(r"^\s+namespace:\s*[\"']?([\w.-]+)", l)
            if m:
                return m.group(1)
    return None


def doc_name(lines):
    in_meta = False
    for l in lines:
        if re.match(r"^metadata:\s*$", l):
            in_meta = True
            continue
        if in_meta and l.strip() and indent(l) == 0:
            break
        m = re.match(r"^\s{1,4}name:\s*[\"']?([\w.-]+)", l) if in_meta else None
        if m:
            return m.group(1)
    return None


def containers(lines):
    """-> [(offset, name, [lines])] for every item under containers/initContainers/ephemeralContainers."""
    out, i = [], 0
    while i < len(lines):
        m = re.match(r"^(\s*)(containers|initContainers|ephemeralContainers):\s*$", strip_comment(lines[i]))
        if not m:
            i += 1
            continue
        key_ind = len(m.group(1))
        i += 1
        item_ind, cur = None, None
        while i < len(lines):
            l = strip_comment(lines[i])
            if not l.strip():
                if cur:
                    cur[2].append(l)
                i += 1
                continue
            ind = indent(l)
            is_item = l.lstrip().startswith("- ")
            if item_ind is None and is_item and ind >= key_ind:
                item_ind = ind
            if item_ind is None or ind < item_ind or (ind == item_ind and not is_item) or \
                    (ind <= key_ind and not is_item):
                break
            if ind == item_ind and is_item:
                nm = re.search(r"name:\s*[\"']?([\w.-]+)", l)
                cur = [i, nm.group(1) if nm else "?", [l]]
                out.append(cur)
            elif cur:
                if not cur[1] or cur[1] == "?":
                    nm = re.match(r"^\s*name:\s*[\"']?([\w.-]+)", l)
                    if nm:
                        cur[1] = nm.group(1)
                cur[2].append(l)
            i += 1
    return out


def drops_all(text):
    return bool(re.search(r"drop:\s*\[[^\]]*[\"']?\bALL\b", text) or
                re.search(r"drop:\s*\n(\s*-\s*[\"']?\w+[\"']?\s*\n)*?\s*-\s*[\"']?ALL\b", text + "\n"))


def lint_doc(path, start, lines, allow_placeholder):
    out = []
    text = "\n".join(strip_comment(l) for l in lines)
    if re.search(r"\brunAsNonRoot:\s*false\b", text) or re.search(r"\brunAsUser:\s*0\b", text) or \
            not re.search(r"\brunAsNonRoot:\s*true\b", text):
        out.append((start, "run-as-non-root", "set runAsNonRoot: true (and a non-zero runAsUser)"))
    if not re.search(r"seccompProfile:\s*(\n\s*type:|\{\s*type:)\s*[\"']?(RuntimeDefault|Localhost)", text):
        out.append((start, "seccomp", "set securityContext.seccompProfile.type: RuntimeDefault"))
    for key in ("hostNetwork", "hostPID", "hostIPC"):
        m = re.search(r"\b%s:\s*true\b" % key, text)
        if m:
            out.append((start + text[:m.start()].count("\n"), "host-namespace", "%s: true" % key))
    m = re.search(r"\bprivileged:\s*true\b", text)
    if m:
        out.append((start + text[:m.start()].count("\n"), "privileged", "privileged: true"))
    for off, name, clines in containers(lines):
        ctext = "\n".join(clines)
        line = start + off
        if not re.search(r"\ballowPrivilegeEscalation:\s*false\b", ctext):
            out.append((line, "privilege-escalation", "container %s: allowPrivilegeEscalation: false" % name))
        if not re.search(r"\breadOnlyRootFilesystem:\s*true\b", ctext):
            out.append((line, "read-only-rootfs", "container %s: readOnlyRootFilesystem: true" % name))
        if not drops_all(ctext):
            out.append((line, "drop-all", "container %s: capabilities.drop: [\"ALL\"]" % name))
        im = re.search(r"\bimage:\s*[\"']?([^\s\"']+)", ctext)
        if im:
            ref = im.group(1)
            if ref.endswith(PLACEHOLDER):
                if not allow_placeholder:
                    out.append((line, "image-digest", "container %s: replace the placeholder digest" % name))
            elif not DIGEST.search(ref):
                out.append((line, "image-digest", "container %s: %s not pinned by @sha256" % (name, ref)))
    return out


def is_default_deny(lines):
    text = "\n".join(strip_comment(l) for l in lines)
    if not re.search(r"^\s*podSelector:\s*\{\s*\}\s*$", text, re.M):
        return False
    # the empty selector must be the policy's own spec.podSelector (indent 2), not a peer selector
    if not re.search(r"^  podSelector:\s*\{\s*\}", text, re.M):
        return False
    m = re.search(r"policyTypes:\s*(\[[^\]]*\]|(\n\s*-\s*\w+)+)", text)
    if not m:
        return False
    return "Ingress" in m.group(1) and "Egress" in m.group(1)


def lint_files(paths, allow_placeholder=False, check_netpol=True):
    findings, namespaces, deny_ns = [], {}, set()
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for start, lines in split_docs(text):
            kind = doc_kind(lines)
            ns = doc_namespace(lines)
            if kind == "Namespace":
                namespaces.setdefault(doc_name(lines) or "?", (path, start))
            elif kind == "NetworkPolicy":
                if is_default_deny(lines):
                    deny_ns.add(ns or "default")
            elif kind in WORKLOADS:
                namespaces.setdefault(ns or "default", (path, start))
                findings += [(path, l, r, m) for l, r, m in lint_doc(path, start, lines, allow_placeholder)]
    if check_netpol:
        for ns, (path, line) in sorted(namespaces.items()):
            if ns not in deny_ns:
                findings.append((path, line, "netpol-default-deny",
                                 "namespace %s has no default-deny NetworkPolicy (podSelector: {}, "
                                 "policyTypes Ingress+Egress)" % ns))
    return sorted(findings)


def expand(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for d, dirs, files in os.walk(p):
                dirs.sort()
                out += [os.path.join(d, f) for f in sorted(files) if f.endswith((".yaml", ".yml"))]
        elif os.path.isfile(p):
            out.append(p)
        else:
            raise FileNotFoundError(p)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Restricted-baseline lint for Kubernetes manifests.")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--allow-placeholder-digest", action="store_true")
    ap.add_argument("--no-netpol", action="store_true")
    ap.add_argument("--ignore", action="append", default=[], choices=RULES)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        files = expand(a.paths)
        if not files:
            raise FileNotFoundError("no .yaml/.yml files")
        res = [f for f in lint_files(files, a.allow_placeholder_digest, not a.no_netpol) if f[2] not in a.ignore]
    except (OSError, UnicodeDecodeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps([{"path": p.replace(os.sep, "/"), "line": l, "rule": r, "msg": m} for p, l, r, m in res],
                         indent=2))
    else:
        for p, l, r, m in res:
            print("%s:%d %s %s" % (p.replace(os.sep, "/"), l, r, m))
        print("%d file(s), %d finding(s)" % (len(files), len(res)), file=sys.stderr)
    return 1 if res else 0


if __name__ == "__main__":
    sys.exit(main())
