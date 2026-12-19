"""GitLab CI rules for pipeline_lint.py. check(ctx, cfg) -> [(line_number, rule_id, message)]."""
from __future__ import annotations

import re

KIND = "gitlab"
RULES = {
    "GL001": "include: remote (pipeline code fetched from a URL at run time)",
    "GL002": "image not pinned to a digest (@sha256:<64 hex>)",
    "GL003": "include: project without ref: (follows the other project's default branch)",
}
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}\b")


def detect(path: str, text: str) -> bool:
    return bool(re.search(r"(?m)^\s+script:", text) and re.search(r"(?m)^(stages|include|variables|default|workflow|image|\.[\w-]+):", text)
                and not re.search(r"(?m)^jobs:", text))


def _image_findings(ctx, i):
    v = ctx.value(i)
    if v:
        if not DIGEST.search(v):
            return [(i + 1, "GL002", f"image {v!r} has no digest" + (" (placeholder)" if "<" in v else ""))]
        return []
    kids = ctx.children(i)
    if "name" in kids and not DIGEST.search(ctx.value(kids["name"])):
        return [(kids["name"] + 1, "GL002", f"image {ctx.value(kids['name'])!r} has no digest")]
    return []


def check(ctx, cfg) -> list:
    f = []
    for i in range(len(ctx)):
        c = ctx.content(i)
        k = ctx.key(i)
        if k == "image" and re.match(r"^(?:-\s+)?image:", c):
            f += _image_findings(ctx, i)
        if k == "include" and ctx.indent(i) == 0:
            v = ctx.value(i)
            if re.match(r"^https?://", v):
                f.append((i + 1, "GL001", f"include: {v}"))
            for j in range(i + 1, ctx.block_end(i)):
                cj = ctx.content(j)
                if re.match(r"^(?:-\s+)?remote:", cj) or re.match(r"^-\s+['\"]?https?://", cj):
                    f.append((j + 1, "GL001", "include: remote; vendor the file or include project: with a pinned ref"))
                if re.match(r"^(?:-\s+)?project:", cj):
                    item = j
                    while item > i and not ctx.content(item).startswith("- "):
                        item -= 1
                    if "ref" not in ctx.children(item):
                        f.append((j + 1, "GL003", f"include project {ctx.value(j)!r} has no ref: (pin a tag or SHA)"))
    return f
