"""Jenkins (Groovy) rules for pipeline_lint.py. check(ctx, cfg) -> [(line_number, rule_id, message)].

Jenkinsfiles are not YAML; these rules use plain line scans over ctx.lines.
"""
from __future__ import annotations

import re

KIND = "jenkins"
RULES = {
    "JK001": "@Library / library step without an @version (follows the library's default branch)",
    "JK002": "${params.*} interpolated by Groovy into a sh/bat/powershell string (shell injection)",
}
LIB = re.compile(r"@Library\s*\(\s*(\[[^\]]*\]|['\"][^'\"]*['\"])")
LIB_STEP = re.compile(r"\blibrary\s*\(?\s*(?:identifier:\s*)?['\"]([^'\"]+)['\"]")
STEP = re.compile(r"\b(sh|bat|powershell|pwsh)\s*(?:\(\s*)?(?:script:\s*)?")


def detect(path: str, text: str) -> bool:
    return bool(re.search(r"\bpipeline\s*\{|\bnode\s*(\(|\{)", text))


def check(ctx, cfg) -> list:
    f = []
    in_block = False   # inside sh """ ... """
    for i, raw in enumerate(ctx.lines):
        line = raw.split("//", 1)[0] if not in_block else raw
        for m in LIB.finditer(line):
            for name in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1)):
                if "@" not in name:
                    f.append((i + 1, "JK001", f"@Library('{name}') has no @version; pin a tag"))
        m = LIB_STEP.search(line)
        if m and "@" not in m.group(1):
            f.append((i + 1, "JK001", f"library '{m.group(1)}' has no @version; pin a tag"))
        if in_block:
            if "${params." in raw:
                f.append((i + 1, "JK002", "${params.*} inside a \"\"\" shell block; use single quotes and $VAR via withEnv"))
            if '"""' in raw:
                in_block = False
            continue
        s = STEP.search(line)
        if not s:
            continue
        rest = line[s.end():]
        if rest.startswith('"""'):
            body = rest[3:]
            if "${params." in body.split('"""')[0]:
                f.append((i + 1, "JK002", "${params.*} inside a \"\"\" shell string"))
            if '"""' not in body:
                in_block = True
        elif rest.startswith('"') and "${params." in rest:
            f.append((i + 1, "JK002", "${params.*} in a double-quoted shell string; use single quotes and \"$VAR\""))
    return f
