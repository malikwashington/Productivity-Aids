#!/usr/bin/env python3
"""trust_lint.py - lint CI-to-cloud OIDC trust before it trusts the wrong pipeline.

Answers "which pipelines can actually assume this role?": reads AWS IAM role trust policies, Azure
federated identity credentials and GCP workload identity provider conditions (plus optional
impersonation bindings). It fails when the answer is broader than one repository, one ref or
environment, and one audience. A federation trust is a password that never expires. A wildcard in it
hands that password to every fork, branch and repository that matches.

Usage:
    python trust_lint.py <file.json> [<file.json> ...] [--protected-env prod ...] [--format md|json]

Inputs (each file may hold one document, a wrapper, or a list of wrappers):
    wrapper     {"kind": "aws|azure|gcp", "name": "...", "purpose": "plan|apply", "document": {...},
                 "bindings": [...gcp members, optional...]}
    aws         an IAM trust policy: {"Version": ..., "Statement": [...]}  (aws iam get-role ...
                 --query Role.AssumeRolePolicyDocument)
    azure       a federated credential, or a list: {"name", "issuer", "subject", "audiences"}
                 (az identity federated-credential list / az ad app federated-credential list)
    gcp         a provider: {"name", "attributeCondition", "oidc": {"allowedAudiences": [...]}}
                 (gcloud iam workload-identity-pools providers describe --format json)
    purpose     taken from the wrapper, else inferred from the name ("apply" / "plan" substrings)
    --protected-env   environments that have required reviewers (default: prod, production). An
                 apply trust must be bound to one of them.

Findings (all fail the run):
    NO_CONDITION         a web-identity Allow with no Condition at all, or Principal "*"
    WILDCARD_REPO        repo:org/*, project_path:group/*, repository_owner-only, startsWith(...)
    WILDCARD_REF         repo:org/r:*, ref:refs/heads/*, ref matched by pattern
    NO_SCOPING           repository only - any branch, tag or PR in it may assume the role
    MISSING_AUD          no audience condition / empty audiences
    STRINGLIKE_NO_GLOB   StringLike used where the value has no wildcard: use StringEquals
    APPLY_NOT_PROTECTED  an apply trust whose subject is not a protected deployment environment

Exit codes: 0 clean, 1 findings, 2 unreadable or unrecognised input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

GLOB = re.compile(r"[*?]")
WEB_IDENTITY = "sts:AssumeRoleWithWebIdentity"


class InputError(Exception):
    pass


def parse_subject(sub: str) -> Dict[str, Optional[str]]:
    """Split a CI OIDC `sub` into repo / ref / environment / event (GitHub and GitLab shapes)."""
    out: Dict[str, Optional[str]] = {"repo": None, "ref": None, "environment": None, "event": None, "raw": sub}
    if sub.startswith("repo:"):
        rest = sub[len("repo:"):]
        repo, _, tail = rest.partition(":")
        out["repo"] = repo
        if tail.startswith("environment:"):
            out["environment"] = tail[len("environment:"):]
        elif tail.startswith("ref:"):
            out["ref"] = tail[len("ref:"):]
        elif tail:
            out["event"] = tail            # pull_request, or "*" (a wildcard ref)
    elif sub.startswith("project_path:"):
        parts = sub.split(":")
        out["repo"] = parts[1] if len(parts) > 1 else ""
        kv = dict(zip(parts[2::2], parts[3::2]))
        out["ref"] = kv.get("ref")
    else:
        out["repo"] = sub                  # sc://org/project/connection and other opaque subjects
        out["event"] = "opaque"
    return out


def subject_findings(sub: str, purpose: str, protected: List[str], where: str) -> List[Dict[str, str]]:
    f = []
    p = parse_subject(sub)
    if p["event"] == "opaque":
        return f
    repo = p["repo"] or ""
    if not repo or GLOB.search(repo) or "/" not in repo:
        f.append(finding("WILDCARD_REPO", where, f"subject {sub!r} matches more than one repository"))
    tail_glob = any(GLOB.search(p[k] or "") for k in ("ref", "environment", "event"))
    if tail_glob:
        f.append(finding("WILDCARD_REF", where, f"subject {sub!r} matches more than one ref or environment"))
    if not tail_glob and not (p["ref"] or p["environment"] or p["event"]):
        f.append(finding("NO_SCOPING", where, f"subject {sub!r} names a repository but no branch or environment"))
    if purpose == "apply" and not tail_glob:
        env = p["environment"]
        if not env:
            f.append(finding("APPLY_NOT_PROTECTED", where,
                             f"apply trust {sub!r} is not bound to a deployment environment"))
        elif env not in protected:
            f.append(finding("APPLY_NOT_PROTECTED", where,
                             f"apply trust environment {env!r} is not one of the protected {protected}"))
    return f


def finding(code: str, where: str, message: str) -> Dict[str, str]:
    return {"code": code, "where": where, "message": message}


def _as_list(v: Any) -> List[Any]:
    return v if isinstance(v, list) else [v]


# ---------------------------------------------------------------- aws
def lint_aws(doc: Dict[str, Any], name: str, purpose: str, protected: List[str]) -> List[Dict[str, str]]:
    out = []
    for i, st in enumerate(_as_list(doc.get("Statement") or [])):
        where = f"{name} Statement[{i}]"
        if st.get("Effect") != "Allow":
            continue
        principal = st.get("Principal")
        actions = _as_list(st.get("Action") or [])
        if principal == "*" or (isinstance(principal, dict) and principal.get("AWS") == "*"):
            out.append(finding("NO_CONDITION", where, "Principal is \"*\""))
            continue
        if WEB_IDENTITY not in actions and "sts:*" not in actions:
            continue
        cond = st.get("Condition") or {}
        if not cond:
            out.append(finding("NO_CONDITION", where, "web-identity trust with no Condition: any token from the issuer works"))
            continue
        subs, auds = [], []
        for op, kv in cond.items():
            for key, val in (kv or {}).items():
                vals = [str(v) for v in _as_list(val)]
                if key.endswith(":sub"):
                    subs += vals
                elif key.endswith(":aud"):
                    auds += vals
                else:
                    continue
                base_op = op.replace("ForAnyValue:", "").replace("ForAllValues:", "")
                if base_op == "StringLike" and not any(GLOB.search(v) for v in vals):
                    out.append(finding("STRINGLIKE_NO_GLOB", where,
                                       f"{op} on {key} has no wildcard; use StringEquals"))
        if not auds:
            out.append(finding("MISSING_AUD", where, "no :aud condition; tokens minted for another audience are accepted"))
        if not subs:
            out.append(finding("NO_SCOPING", where, "no :sub condition; every repository on the issuer may assume this role"))
        for s in subs:
            out += subject_findings(s, purpose, protected, where)
    return out


# ---------------------------------------------------------------- azure
def lint_azure(doc: Dict[str, Any], name: str, purpose: str, protected: List[str]) -> List[Dict[str, str]]:
    where = f"{name} credential {doc.get('name', '?')}"
    out = []
    if not [a for a in doc.get("audiences") or [] if str(a).strip()]:
        out.append(finding("MISSING_AUD", where, "audiences is empty"))
    sub = doc.get("subject")
    if not sub and doc.get("claimsMatchingExpression"):
        expr = json.dumps(doc["claimsMatchingExpression"])
        out.append(finding("WILDCARD_REF", where, f"flexible claims matching expression {expr}; prefer an exact subject"))
    elif not sub:
        out.append(finding("NO_SCOPING", where, "no subject"))
    else:
        out += subject_findings(sub, purpose, protected, where)
    return out


# ---------------------------------------------------------------- gcp
CEL_EQ = re.compile(r"(?:assertion|attribute)\.(\w+)\s*==\s*['\"]([^'\"]*)['\"]")
CEL_PATTERN = re.compile(r"(?:assertion|attribute)\.(\w+)\s*\.\s*(startsWith|endsWith|matches|contains)\s*\(")
CEL_IN = re.compile(r"(?:assertion|attribute)\.(\w+)\s+in\s+\[")


def lint_gcp(doc: Dict[str, Any], name: str, purpose: str, protected: List[str],
             bindings: List[str]) -> List[Dict[str, str]]:
    where = f"{name} provider {doc.get('name', '?').split('/')[-1]}"
    out = []
    cond = (doc.get("attributeCondition") or doc.get("attribute_condition") or "").strip()
    oidc = doc.get("oidc") or {}
    if not (oidc.get("allowedAudiences") or doc.get("allowed_audiences")):
        out.append(finding("MISSING_AUD", where, "allowedAudiences not set; state the expected audience explicitly"))
    if not cond:
        out.append(finding("NO_CONDITION", where, "no attributeCondition: any token from the issuer maps into the pool"))
    eq = {k: v for k, v in CEL_EQ.findall(cond)}
    patterned = {k for k, _ in CEL_PATTERN.findall(cond)} | set(CEL_IN.findall(cond))
    repo_exact = "repository" in eq or "repository_id" in eq or eq.get("sub", "").startswith("repo:")
    if cond and not repo_exact:
        out.append(finding("WILDCARD_REPO", where,
                           "condition does not pin assertion.repository (owner-only or pattern match)"))
    ref_scoped = any(k in eq for k in ("ref", "environment")) or ":" in eq.get("sub", "repo:x")[5:]
    for k in sorted(patterned & {"ref", "environment", "sub", "repository"}):
        out.append(finding("WILDCARD_REF" if k != "repository" else "WILDCARD_REPO", where,
                           f"assertion.{k} is matched by pattern; use =="))
    # Bindings can do the narrowing instead: principal://.../subject/<sub> is exact.
    subs = [m.split("/subject/", 1)[1] for m in bindings if "/subject/" in m]
    broad = [m for m in bindings if m.startswith("principalSet://")]
    for m in broad:
        if "/attribute.environment/" not in m and "/attribute.ref/" not in m:
            out.append(finding("NO_SCOPING", f"{name} binding", f"{m.split('/')[-2]}/{m.split('/')[-1]} grants every "
                                                               "identity with that attribute; bind exact subjects"))
    for s in subs:
        out += subject_findings(s, purpose, protected, f"{name} binding")
    if cond and not ref_scoped and not subs and not broad:
        out.append(finding("NO_SCOPING", where, "condition pins the repository but no ref or environment, "
                                                "and no subject-scoped bindings were supplied"))
    if purpose == "apply" and not subs:
        envs = [eq["environment"]] if "environment" in eq else []
        if not envs or envs[0] not in protected:
            out.append(finding("APPLY_NOT_PROTECTED", where, "apply provider/binding is not bound to a protected environment"))
    return out


# ---------------------------------------------------------------- dispatch
def detect(doc: Any) -> str:
    if isinstance(doc, dict):
        if "Statement" in doc:
            return "aws"
        if "issuer" in doc and ("subject" in doc or "claimsMatchingExpression" in doc):
            return "azure"
        if "attributeCondition" in doc or "attribute_condition" in doc or "oidc" in doc:
            return "gcp"
    raise InputError("unrecognised document (expected an AWS trust policy, Azure federated credential or GCP provider)")


def infer_purpose(name: str) -> str:
    n = name.lower()
    return "apply" if "apply" in n or "deploy-prod" in n else ("plan" if "plan" in n else "unknown")


def lint_entry(entry: Any, source: str, protected: List[str]) -> List[Dict[str, str]]:
    if isinstance(entry, dict) and "document" in entry:
        doc, kind = entry["document"], entry.get("kind") or detect(entry["document"])
        name = entry.get("name") or source
        purpose = entry.get("purpose") or infer_purpose(name)
        bindings = entry.get("bindings") or []
    else:
        doc, kind, name = entry, detect(entry), source
        purpose, bindings = infer_purpose(source + " " + str(entry.get("name", ""))), []
    if kind == "aws":
        return lint_aws(doc, name, purpose, protected)
    if kind == "azure":
        return lint_azure(doc, name, purpose, protected)
    if kind == "gcp":
        return lint_gcp(doc, name, purpose, protected, bindings)
    raise InputError(f"{source}: unknown kind {kind!r}")


def lint_file(path: Path, protected: List[str]) -> List[Dict[str, str]]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise InputError(f"{path}: {exc}")
    if isinstance(doc, dict) and isinstance(doc.get("value"), list):
        doc = doc["value"]                               # Graph API list shape
    out = []
    for entry in (doc if isinstance(doc, list) else [doc]):
        out += lint_entry(entry, Path(path).stem, protected)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Lint CI OIDC federation trust documents.")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--protected-env", action="append", default=None)
    ap.add_argument("--format", choices=["md", "json"], default="md")
    a = ap.parse_args(argv)
    protected = a.protected_env or ["prod", "production"]
    try:
        findings = [f for p in a.files for f in lint_file(Path(p), protected)]
    except InputError as exc:
        print(f"trust_lint: {exc}", file=sys.stderr)
        return 2
    if a.format == "json":
        print(json.dumps({"findings": findings, "protected_envs": protected}, indent=2))
    else:
        print(f"# Trust lint\n\n{len(a.files)} file(s), {len(findings)} finding(s).\n")
        if findings:
            print("| Code | Where | Message |\n|---|---|---|")
            for f in findings:
                print(f"| {f['code']} | {f['where']} | {f['message'].replace('|', '/')} |")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
