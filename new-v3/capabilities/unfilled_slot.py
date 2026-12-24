"""Sweep a whole tree for placeholders nothing deterministic was going to fill.

Capability
    Walk an output tree and report every surviving placeholder and every
    leftover template file, with no exemption by file extension.

Design problem
    A strict renderer errors on an unknown variable, so a tree it produced cannot
    carry an unfilled slot.  That protection evaporates the moment the filling was
    done by a model rather than by the renderer: there is no render step to fail,
    the output is plausible, and a slot that was skipped looks like prose.

    Two refinements matter, both earned:

      * no exemption by extension.  The instinct is to sweep documents and skip
        code, configuration and data -- which is exactly where a surviving
        placeholder is most harmful, because a config file carrying
        ``<placeholder>`` as a hostname fails at runtime and far from here.
      * a leftover template file is itself a finding.  If the tree still contains
        the template the output was supposed to replace, something did not run,
        and every judgement about the output is about the wrong file.

    A sweep also needs to say where: a count of surviving slots that cannot be
    acted on gets acknowledged and left, so every hit carries its path and line.

Shape
    Pattern(name, regex)  -- the placeholder shapes to hunt
    sweep(files, *, patterns=DEFAULT_PATTERNS, template_markers=...) -> Report

    ``files`` maps a relative path to its text.  A Report carries slot hits and
    template findings separately, each with a path and -- for slots -- a line
    number and the line.

Deliberately not
    Does not render, fill, or repair.  Does not exempt by extension.  Does not
    read the filesystem -- the caller supplies the mapping, which keeps the sweep
    testable and keeps the scope explicit.  Does not treat a placeholder inside a
    fenced code block as exempt: a documented example and a forgotten slot look
    identical, and guessing wrong in that direction is how the sweep stops
    finding anything.

Evidence
    Failure class 1 (silent wrong result) and class 3 (evidence that does not
    describe what shipped).  Observed where generated configuration shipped with
    an unfilled angle-bracket slot that failed on first use in another system.
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping, NamedTuple, Sequence, Tuple


class Pattern(NamedTuple):
    name: str
    regex: str


DEFAULT_PATTERNS: Tuple[Pattern, ...] = (
    Pattern("angle-slot", r"<[A-Za-z][A-Za-z0-9 _.\-]{1,60}>"),
    Pattern("mustache-slot", r"\{\{\s*[A-Za-z_][A-Za-z0-9_.]*\s*\}\}"),
    Pattern("dollar-slot", r"\$\{[A-Za-z_][A-Za-z0-9_]*\}"),
    Pattern("todo-slot", r"\b(?:TODO|TBD|FIXME|FILL ?ME|XXX)\b"),
    Pattern("ellipsis-slot", r"\.\.\.\s*$"),
)

DEFAULT_TEMPLATE_MARKERS: Tuple[str, ...] = (
    ".template",
    ".tmpl",
    ".j2",
    ".mustache",
    ".in",
)

SLOT = "slot"
TEMPLATE = "template"


class Hit(NamedTuple):
    kind: str
    path: str
    line_number: int
    pattern: str
    text: str


class Report(NamedTuple):
    slots: Tuple[Hit, ...]
    templates: Tuple[Hit, ...]
    files_swept: int

    @property
    def ok(self) -> bool:
        return not self.slots and not self.templates

    @property
    def findings(self) -> Tuple[Hit, ...]:
        return self.slots + self.templates


def _is_template(path: str, markers: Sequence[str]) -> bool:
    lowered = path.lower()
    return any(marker in lowered for marker in markers)


def sweep(
    files: Mapping[str, str],
    *,
    patterns: Sequence[Pattern] = DEFAULT_PATTERNS,
    template_markers: Sequence[str] = DEFAULT_TEMPLATE_MARKERS,
    allow_paths: Iterable[str] = (),
) -> Report:
    """Sweep every supplied file.  No extension is exempt.

    ``allow_paths`` takes path substrings the caller has decided are legitimately
    allowed to contain slot syntax -- a template library, a documented example of
    the syntax itself.  Each one is a standing decision, so it is explicit rather
    than inferred from a file's type.
    """
    compiled = [(p.name, re.compile(p.regex, re.MULTILINE)) for p in patterns]
    allowed = tuple(allow_paths)

    slots = []
    templates = []

    for path in sorted(files):
        if any(fragment in path for fragment in allowed):
            continue

        if _is_template(path, template_markers):
            templates.append(
                Hit(
                    TEMPLATE,
                    path,
                    0,
                    "leftover-template",
                    "the template the output should have replaced is still here, so "
                    "something did not run and every judgement about the output is "
                    "about the wrong file",
                )
            )
            continue

        for index, line in enumerate((files[path] or "").splitlines(), start=1):
            for name, matcher in compiled:
                match = matcher.search(line)
                if match:
                    slots.append(Hit(SLOT, path, index, name, line.strip()))
                    break  # one finding per line is enough to act on

    return Report(tuple(slots), tuple(templates), len(files))


def assert_filled(
    files: Mapping[str, str],
    *,
    patterns: Sequence[Pattern] = DEFAULT_PATTERNS,
    template_markers: Sequence[str] = DEFAULT_TEMPLATE_MARKERS,
    allow_paths: Iterable[str] = (),
) -> None:
    """Raise when any slot survived or any template was left behind."""
    report = sweep(
        files,
        patterns=patterns,
        template_markers=template_markers,
        allow_paths=allow_paths,
    )
    if report.ok:
        return
    lines = []
    for hit in report.templates:
        lines.append("  %s: %s" % (hit.path, hit.text))
    for hit in report.slots:
        lines.append("  %s:%d [%s] %s" % (hit.path, hit.line_number, hit.pattern, hit.text))
    raise ValueError(
        "%d unfilled slot(s) and %d leftover template(s) across %d file(s):\n%s"
        % (len(report.slots), len(report.templates), report.files_swept, "\n".join(lines))
    )
