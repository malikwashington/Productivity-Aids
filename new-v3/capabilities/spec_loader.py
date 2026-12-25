"""Capability: load a set of declarative specs with the four boundary rules that a plain JSON parse
leaves open.

Design problem:
    A directory of declarative files -- rules, prompts, checks, pipelines, fixtures -- gets loaded with
    `json.load` and a schema check, and four things pass through anyway. Each is a defect that only
    appears once something downstream uses the value.

    - **The id inside disagrees with the filename.** `orders.json` declares `"id": "order"`. Both names
      then circulate: logs and error messages use one, cross-references and registries use the other, and
      a lookup by either succeeds somewhere and fails somewhere else. Requiring the id to equal the file
      stem makes the file its own index.
    - **Two files declare the same id.** The later one wins or the earlier one does, depending on
      directory order. Everything resolves, to one of two specs, consistently enough that nobody notices
      until the wrong one is loaded on a different filesystem.
    - **NaN and Infinity parse.** Python's `json` accepts them by default, emitting float objects that are
      not JSON and that no other reader will accept. A threshold of `Infinity` makes a comparison always
      false, silently, and the file looks fine. They have to be refused at the parse boundary with
      `parse_constant`, not checked for afterwards -- by then they are ordinary floats.
    - **Declared-but-unused keys, and unknown keys, are different findings and usually only one is
      checked.** Unknown keys are normally rejected. A key the schema declares and the consumer never
      reads is the opposite failure: the author believes they configured something, and nothing is
      listening. That one is almost never checked, and it is how a setting quietly does nothing.

Shape:
    SpecError                                     -- carries .path
    load(name, text, *, known, required=(), consumed=None) -> dict
    load_all(sources, *, known, required=(), consumed=None) -> dict[str, dict]
    parse_strict(text) -> Any                     -- refuses NaN and Infinity at the boundary

Deliberately not:
    - It does not read the filesystem. Hand it `(name, text)` pairs, so it works on a directory, a zip,
      a git blob or a test fixture.
    - It does not validate value types or ranges. A JSON-schema subset validator is a separate job; this
      covers the structural rules a schema cannot express.
    - It does not merge or layer specs. Composition is a different concern with its own precedence rules.
    - It does not know which keys the consumer reads. `consumed` is declared by the caller, because only
      the consumer knows -- and declaring it is what makes the inert-setting check possible at all.

Evidence:
    Failure class 1 (a setting that silently does nothing) and class 3. Named in a survey as "id equals
    file stem, no duplicate ids, NaN and Infinity refused at the JSON boundary via parse_constant, and
    declared-but-unused rejected alongside unknown keys" -- beside a separate finding of "inert
    configuration: valid, deployed, and doing nothing".
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

__all__ = ["SpecError", "parse_strict", "load", "load_all"]


class SpecError(ValueError):
    """A spec is structurally wrong. `.path` names the file so a batch load can report every one."""

    def __init__(self, path: str, detail: str) -> None:
        self.path = path
        super().__init__(f"{path}: {detail}")


def _refuse_constant(token: str) -> Any:
    raise ValueError(
        f"{token} is not JSON; a threshold of Infinity makes every comparison silently false, and no "
        "other reader will accept the file"
    )


def parse_strict(text: str) -> Any:
    """Parse JSON, refusing NaN, Infinity and -Infinity at the boundary.

    At the boundary specifically. Checking afterwards is too late -- by then they are ordinary floats
    indistinguishable from any other, and a recursive search for them is a scan nobody writes.
    """
    return json.loads(text, parse_constant=_refuse_constant)


def load(
    name: str,
    text: str,
    *,
    known: Sequence[str],
    required: Sequence[str] = (),
    consumed: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Parse and structurally check one spec. `name` is the file stem, without its extension.

    Checks, in order: it parses (with NaN and Infinity refused), it is an object, its `id` equals
    `name`, every required key is present, no unknown key appears, and -- when `consumed` is given --
    every key the caller actually set is one the consumer reads.

    `consumed` is the subset of `known` that the consumer actually looks at. Supplying it catches the
    inert setting: a key the schema allows, the author set, and nothing reads. Omit it only when every
    known key is read, which is worth knowing and rarely true.
    """
    try:
        parsed = parse_strict(text)
    except ValueError as error:
        raise SpecError(name, str(error)) from None

    if not isinstance(parsed, Mapping):
        raise SpecError(name, f"a spec must be an object, got {type(parsed).__name__}")

    spec: Dict[str, Any] = dict(parsed)

    declared_id = spec.get("id")
    if declared_id is None:
        raise SpecError(name, "no id; the file cannot be its own index")
    if str(declared_id) != name:
        raise SpecError(
            name,
            f"declares id {declared_id!r} but the file stem is {name!r}; two names would circulate, "
            "and a lookup by either would succeed somewhere and fail somewhere else",
        )

    known_set: Set[str] = set(known) | {"id"}
    missing = sorted(set(required) - set(spec))
    if missing:
        raise SpecError(name, f"missing required key(s): {', '.join(missing)}")

    unknown = sorted(set(spec) - known_set)
    if unknown:
        raise SpecError(name, f"unknown key(s): {', '.join(unknown)}")

    if consumed is not None:
        consumed_set = set(consumed) | {"id"}
        undeclared = sorted(set(known) - set(consumed))
        inert = sorted(set(spec) - consumed_set)
        if inert:
            raise SpecError(
                name,
                (
                    f"key(s) set but never read by the consumer: {', '.join(inert)}; the author "
                    "believes something is configured and nothing is listening"
                    + (f" (unread declared keys: {', '.join(undeclared)})" if undeclared else "")
                ),
            )

    return spec


def load_all(
    sources: Iterable[Tuple[str, str]],
    *,
    known: Sequence[str],
    required: Sequence[str] = (),
    consumed: Optional[Sequence[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Load every `(name, text)` pair, refusing a duplicate id.

    Every spec is attempted before raising, so one run reports every structural fault rather than the
    first -- the same reason a parameter check collects faults.

    A duplicate id is refused rather than resolved by order: whichever file wins depends on directory
    iteration, which differs between filesystems, so the same repository loads differently on two
    machines and consistently enough on each that nobody notices.
    """
    loaded: Dict[str, Dict[str, Any]] = {}
    problems: List[str] = []

    for name, text in sources:
        if name in loaded:
            problems.append(
                f"{name}: duplicate id; which file wins depends on directory order, so the same "
                "repository loads differently on two machines"
            )
            continue
        try:
            loaded[name] = load(
                name, text, known=known, required=required, consumed=consumed
            )
        except SpecError as error:
            problems.append(str(error))

    if problems:
        raise SpecError(
            "<spec set>",
            f"{len(problems)} problem(s): " + "; ".join(problems),
        )
    return loaded
