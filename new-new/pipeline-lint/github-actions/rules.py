"""GitHub Actions rules for pipeline_lint.py. check(ctx, cfg) -> [(line_number, rule_id, message)].

ctx is pipeline_lint.Ctx (line/indent view); no YAML parser is used.
"""
from __future__ import annotations

import re

KIND = "github-actions"
RULES = {
    "GHA001": "uses: not pinned to a full 40-hex commit SHA (docker:// not pinned to a digest)",
    "GHA002": "action owner not on the allowlist (allowed_owners)",
    "GHA003": "no permissions: at workflow level or on the job (token gets the repo default)",
    "GHA004": "over-broad permissions (write-all, or write scopes at workflow level)",
    "GHA005": "pull_request_target workflow checks out the PR head (untrusted code with a privileged token)",
    "GHA006": "${{ github.event.* / inputs.* / github.head_ref }} expanded inside run: (script injection)",
    "GHA007": "job has no timeout-minutes (default is 6 hours)",
    "GHA008": "deploy-like job has no environment: (no approval gate / scoped secrets)",
    "GHA009": "actions/checkout without persist-credentials: false (token left in .git/config)",
}
USES = re.compile(r"^(?:-\s+)?uses:\s*['\"]?([^'\"\s]+)")
SHA = re.compile(r"^[0-9a-f]{40}$")
INJECT = re.compile(r"\$\{\{\s*(github\.event\.[\w.\[\]'\"*-]+|inputs\.[\w-]+|github\.head_ref)")
PR_HEAD = re.compile(r"github\.event\.pull_request\.head\.(sha|ref)|github\.head_ref|refs/pull/")


def detect(path: str, text: str) -> bool:
    return bool(re.search(r"(?m)^jobs:\s*$", text) and re.search(r"(?m)^(on|\"on\"|'on'|true):", text)
                and re.search(r"(?m)^\s+(runs-on|uses):", text))


def jobs(ctx):
    top = ctx.top()
    if "jobs" not in top:
        return []
    j = top["jobs"]
    end, out, ind = ctx.block_end(j), [], None
    for i in range(j + 1, end):
        if not ctx.significant(i):
            continue
        if ind is None:
            ind = ctx.indent(i)
        if ctx.indent(i) == ind and ctx.key(i):
            out.append(i)
    return out


def check(ctx, cfg) -> list:
    f = []
    allowed = set(cfg.get("allowed_owners", ["actions"]))
    top = ctx.top()

    # GHA001 / GHA002 / GHA009 - every uses: line
    for i in range(len(ctx)):
        m = USES.match(ctx.content(i))
        if not m:
            continue
        ref = m.group(1)
        if ref.startswith("./"):
            continue
        if ref.startswith("docker://"):
            if "@sha256:" not in ref:
                f.append((i + 1, "GHA001", f"{ref} is not pinned to an image digest (@sha256:...)"))
            continue
        name, _, version = ref.partition("@")
        if not SHA.match(version):
            f.append((i + 1, "GHA001", f"{ref} is pinned to {version or 'nothing'!r}, not a commit SHA"))
        owner = name.split("/", 1)[0]
        if owner not in allowed:
            f.append((i + 1, "GHA002", f"owner {owner!r} is not in allowed_owners ({', '.join(sorted(allowed))})"))
        if name == "actions/checkout":
            step = i
            while step > 0 and not ctx.content(step).startswith("- ") and ctx.indent(step) >= ctx.indent(i):
                step -= 1
            block = range(step, ctx.block_end(step))
            if not any(re.match(r"^persist-credentials:\s*['\"]?false", ctx.content(k)) for k in block):
                f.append((i + 1, "GHA009", "actions/checkout without persist-credentials: false"))

    # GHA004 - write-all anywhere; write scopes at workflow level
    for i in range(len(ctx)):
        if re.match(r"^permissions:\s*['\"]?write-all", ctx.content(i)):
            f.append((i + 1, "GHA004", "permissions: write-all"))
    if "permissions" in top:
        p = top["permissions"]
        for k in range(p + 1, ctx.block_end(p)):
            if re.search(r":\s*write\b", ctx.content(k)):
                f.append((k + 1, "GHA004", f"workflow-level '{ctx.content(k)}'; grant write on the one job that needs it"))

    # GHA005 - pull_request_target + checkout of the PR head
    on_text = ""
    for key in ("on", '"on"', "'on'", "true"):
        if key in top:
            o = top[key]
            on_text = "\n".join(ctx.content(k) for k in range(o, ctx.block_end(o)))
    if "pull_request_target" in on_text:
        for i in range(len(ctx)):
            c = ctx.content(i)
            if (c.startswith(("ref:", "repository:")) and PR_HEAD.search(c)) or \
                    re.search(r"gh pr checkout|git fetch\s+\S+\s+(?:\+?refs/)?pull/", c):
                f.append((i + 1, "GHA005", "pull_request_target with a checkout of the PR head"))

    # GHA006 - expressions inside run:
    i = 0
    while i < len(ctx):
        c = ctx.content(i)
        if re.match(r"^(?:-\s+)?run:", c):
            end = ctx.block_end(i)
            for k in range(i, end):
                for m in INJECT.finditer(ctx.lines[k]):
                    f.append((k + 1, "GHA006", f"${{{{ {m.group(1)} }}}} inside run:; pass it through env: and quote \"$VAR\""))
            i = end
            continue
        i += 1

    # GHA003 / GHA007 / GHA008 - per job
    top_perms = "permissions" in top
    dep = re.compile(cfg.get("deploy_job_pattern", r"(?i)deploy|release|publish|promote"))
    for j in jobs(ctx):
        kids = ctx.children(j)
        job_id = ctx.key(j)
        if "uses" in kids:  # a reusable-workflow call: timeouts/environment belong to the callee
            if not top_perms and "permissions" not in kids:
                f.append((j + 1, "GHA003", f"job {job_id!r} calls a reusable workflow with no permissions:"))
            continue
        if not top_perms and "permissions" not in kids:
            f.append((j + 1, "GHA003", f"job {job_id!r} has no permissions: and the workflow sets none"))
        if "timeout-minutes" not in kids:
            f.append((j + 1, "GHA007", f"job {job_id!r} has no timeout-minutes"))
        name = ctx.value(kids["name"]) if "name" in kids else ""
        if (dep.search(job_id or "") or dep.search(name)) and "environment" not in kids:
            f.append((j + 1, "GHA008", f"job {job_id!r} looks like a deploy but has no environment:"))
    return f
