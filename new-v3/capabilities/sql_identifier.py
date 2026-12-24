"""Capability: keep the two ways a value reaches SQL apart -- identifiers allow-listed and quoted,
values bound -- so neither path can be used for the other's job.

Design problem:
    Parameter binding solves injection for *values* and cannot solve it for *identifiers*. No engine
    lets you bind a table name, a column name, or a schema prefix: those are part of the statement's
    grammar, so they have to be interpolated. Which means every query builder has one path that is
    safe by construction and one that is not, and the unsafe one is indistinguishable from the safe
    one at the call site -- both are an f-string with a variable in it.

    What follows is predictable. Someone adds a filter by interpolating the value the way the column
    name beside it is interpolated, because that is the local idiom. Or a dynamic `ORDER BY` takes a
    column name straight from a request. Or a schema prefix read from configuration is pasted in
    because "configuration is trusted" -- until the configuration is per-tenant and supplied by an
    onboarding form.

    Quoting an identifier is necessary and not sufficient. Correct quoting stops a name breaking out
    of its quotes; it does nothing about a *valid* name pointing somewhere it should not -- another
    tenant's schema, an internal audit table, a column holding something the caller may not read. So
    identifiers are checked against an allow-list of names the statement is permitted to mention, and
    only then quoted. The allow-list is the authorization decision; the quoting is the syntax.

    The remaining problem is ergonomic and is the one that actually keeps this working: as long as
    both paths look like string formatting, the wrong one gets used. So the value path returns a
    placeholder and collects the bound parameters, and never returns anything that can be
    concatenated into a statement. Reaching for the identifier function with a value then looks wrong,
    and reaching for the value function with a column name does not compile into a working query.

Shape:
    NotAllowed                                       -- carries .name
    Dialect(quote_char, placeholder)                 -- ANSI / MYSQL / POSTGRES / SQLITE presets
    Query(dialect, identifiers)
      .ident(name) -> str                            (allow-list, then quote)
      .qualify(*parts) -> str                        (each part allow-listed and quoted)
      .bind(value) -> str                            (returns the placeholder, records the value)
      .parameters                                    -> the bound values, in order

Deliberately not:
    - It does not build or parse SQL. It produces the two kinds of fragment safely; assembling the
      statement is the caller's, and a builder that owned the whole statement would have to model
      every dialect's grammar.
    - It does not supply the allow-list. Which tables and columns a statement may name is the schema
      and the authorization model; a default would be either every name (useless) or none.
    - It does not escape values as a fallback. There is no fallback: a value that cannot be bound
      means the statement is wrong, and an escaping path would become the one everybody uses.
    - It does not validate that an allowed identifier exists in the database. Whether a permitted
      column is present is a migration question, answered by the query failing.

Evidence:
    Failure class 6 (trusting a channel that does not carry the guarantee). Drawn from a tenant
    registry whose dynamic-SQL suppression is justified in the source with exactly this split: every
    query "interpolates only a schema prefix validated against a pattern, column names drawn from a
    fixed allow-list, and integer parameter positions; every VALUE is bound".
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List, NamedTuple, Sequence

__all__ = ["NotAllowed", "Dialect", "ANSI", "MYSQL", "SQLITE", "POSTGRES", "Query"]

_SAFE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")


class NotAllowed(ValueError):
    """An identifier is not on the statement's allow-list.

    `.name` is carried so a caller can report which identifier was refused. This is an authorization
    result as much as a validation one: the allow-list says what this statement may mention, and a
    name outside it is a request to read or write something the statement has no business naming.
    """

    def __init__(self, name: str, allowed: Iterable[str]) -> None:
        self.name = name
        self.allowed = sorted(allowed)
        super().__init__(
            f"identifier {name!r} is not permitted in this statement; "
            f"allowed: {', '.join(self.allowed) or 'none'}"
        )


class Dialect(NamedTuple):
    """How a dialect quotes an identifier and marks a bound parameter.

    `quote_char` is doubled inside a name to escape it, which is the ANSI rule and the one every
    listed dialect follows for its own quote character.
    """

    quote_char: str
    placeholder: str


#: Double quotes, positional `?`. Correct for SQLite, DuckDB and standard SQL.
ANSI = Dialect(quote_char='"', placeholder="?")
SQLITE = ANSI
#: Backticks, positional `%s`.
MYSQL = Dialect(quote_char="`", placeholder="%s")
#: Double quotes, positional `%s`.
POSTGRES = Dialect(quote_char='"', placeholder="%s")


class Query:
    """A statement under construction, with the identifier and value paths kept separate.

    `identifiers` is the complete set of names this statement may mention -- tables, columns, schema
    prefixes. Anything not in it is refused, which makes the set a reviewable statement of what the
    query can touch.
    """

    def __init__(self, dialect: Dialect = ANSI, identifiers: Sequence[str] = ()) -> None:
        self.dialect = dialect
        self.identifiers = frozenset(identifiers)
        self._parameters: List[Any] = []

    # ------------------------------------------------------------------ identifiers

    def ident(self, name: str) -> str:
        """Allow-list `name`, then quote it for the dialect. The only way a name reaches a statement.

        Both steps. The allow-list is the decision about what may be named; the quoting is what stops
        a permitted but awkward name (a reserved word, a name with a space) from breaking the
        grammar. Neither substitutes for the other.

        Raises NotAllowed for a name outside the set, and ValueError for one that is not a plain
        identifier -- the allow-list itself should never contain such a name, so this catches a
        mistake in the allow-list rather than in the call.
        """
        text = str(name)
        if text not in self.identifiers:
            raise NotAllowed(text, self.identifiers)
        if not _SAFE_NAME.fullmatch(text):
            raise ValueError(
                f"{text!r} is on the allow-list but is not a plain identifier; "
                "the allow-list should hold only simple names"
            )
        quote = self.dialect.quote_char
        return f"{quote}{text.replace(quote, quote * 2)}{quote}"

    def qualify(self, *parts: str) -> str:
        """A dotted identifier with every part allow-listed and quoted separately.

        `qualify("analytics", "events")` gives `"analytics"."events"`. Quoting the parts separately
        matters: quoting the whole dotted string produces a single identifier whose name contains a
        dot, which is a different object and usually does not exist.
        """
        if not parts:
            raise ValueError("qualify needs at least one part")
        return ".".join(self.ident(part) for part in parts)

    # ------------------------------------------------------------------ values

    def bind(self, value: Any) -> str:
        """Record `value` as a bound parameter and return the dialect's placeholder.

        It returns a placeholder, never the value, so there is nothing here that could be
        concatenated into a statement by mistake. That is the ergonomic half of the design: the safe
        path is the one that is easy to use correctly, and the unsafe thing is not available.
        """
        self._parameters.append(value)
        return self.dialect.placeholder

    def bind_many(self, values: Iterable[Any]) -> str:
        """Placeholders for an `IN (...)` list, comma-joined, with every value bound.

        An empty iterable raises: `IN ()` is a syntax error in most engines and, where it parses,
        matches nothing -- which turns an empty filter into a silently empty result instead of an
        error the caller can see.
        """
        placeholders = [self.bind(value) for value in values]
        if not placeholders:
            raise ValueError(
                "an empty IN list is a syntax error or a silently empty result; "
                "handle the empty case before building the clause"
            )
        return ", ".join(placeholders)

    @property
    def parameters(self) -> List[Any]:
        """The bound values in the order they were bound, for passing alongside the statement."""
        return list(self._parameters)
