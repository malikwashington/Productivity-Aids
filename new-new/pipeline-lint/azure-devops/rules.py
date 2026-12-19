"""Azure Pipelines rules for pipeline_lint.py. check(ctx, cfg) -> [(line_number, rule_id, message)]."""
from __future__ import annotations

import re

KIND = "azure-devops"
RULES = {
    "ADO001": "resources.repositories entry not pinned (no ref:, or ref: refs/heads/... follows a branch)",
    "ADO002": "container image not pinned to a digest (@sha256:<64 hex>)",
    "ADO003": "attacker-controllable macro ($(System.PullRequest.SourceBranch), $(Build.SourceVersionMessage) ...) inside a script",
}
UNTRUSTED = re.compile(r"\$\((System\.PullRequest\.(SourceBranch|SourceRepositoryURI)|Build\.SourceBranchName|"
                       r"Build\.SourceVersionMessage|Build\.RequestedFor|Build\.SourceBranch)\)")
SCRIPT_KEYS = ("script", "bash", "powershell", "pwsh")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}\b")


def detect(path: str, text: str) -> bool:
    return bool(re.search(r"(?m)^(trigger|pr|pool|extends|stages|resources):", text)
                and re.search(r"(?m)^\s*-?\s*(task|script|bash|pwsh|template|stage|job|deployment):", text))


def check(ctx, cfg) -> list:
    f = []
    top = ctx.top()
    if "resources" in top:
        res = ctx.children(top["resources"])
        if "repositories" in res:
            for item in ctx.items(res["repositories"]):
                kids = ctx.children(item)
                if "repository" not in kids:
                    continue
                alias = ctx.value(kids["repository"])
                kind = ctx.value(kids["type"]) if "type" in kids else "git"
                if "ref" not in kids:
                    f.append((item + 1, "ADO001", f"repository {alias!r} ({kind}) has no ref: (follows the default branch)"))
                else:
                    ref = ctx.value(kids["ref"])
                    if not ref.startswith("refs/tags/"):
                        f.append((kids["ref"] + 1, "ADO001", f"repository {alias!r} ref {ref!r} is not a tag (refs/tags/...)"))
        if "containers" in res:
            for item in ctx.items(res["containers"]):
                kids = ctx.children(item)
                if "image" in kids and not DIGEST.search(ctx.value(kids["image"])):
                    f.append((kids["image"] + 1, "ADO002", f"container image {ctx.value(kids['image'])!r} has no digest"))
    for i in range(len(ctx)):
        c = ctx.content(i)
        v = ctx.value(i) if re.match(r"^(?:-\s+)?container:\s*\S", c) else ""
        # "container: build" names a resources.containers alias; only an image reference (has : or /) is checked
        if v and re.search(r"[:/]", v) and not DIGEST.search(v) and "${{" not in v:
            f.append((i + 1, "ADO002", f"container {ctx.value(i)!r} has no digest"))
    i = 0
    while i < len(ctx):
        k = ctx.key(i)
        if k in SCRIPT_KEYS and re.match(r"^(?:-\s+)?" + k + ":", ctx.content(i)):
            end = ctx.block_end(i)
            for j in range(i, end):
                if ctx.key(j) == "env" and j != i:
                    break  # env: values are the safe way to pass these
                for m in UNTRUSTED.finditer(ctx.lines[j]):
                    f.append((j + 1, "ADO003", f"$({m.group(1)}) expanded into a script; map it through env: and quote it"))
            i = end
            continue
        i += 1
    return f
