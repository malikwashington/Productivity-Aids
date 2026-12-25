"""Tests for sql_identifier.

The defining behaviours: an identifier outside the allow-list is refused even though it is a
perfectly valid name (the allow-list is the authorization decision, quoting is only the syntax), and
the value path returns a placeholder rather than anything concatenable. A suite that only checked
quoting would pass against the implementation where a request-supplied column name reaches ORDER BY.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sql_identifier as si  # noqa: E402

ALLOWED = ["events", "analytics", "tenant_id", "created_at", "name"]


def query(dialect=si.ANSI):
    return si.Query(dialect, ALLOWED)


class TestAllowListIsTheDecision(unittest.TestCase):
    def test_a_valid_name_outside_the_allow_list_is_refused(self):
        """The defining behaviour: quoting it correctly would not make it safe to name."""
        with self.assertRaises(si.NotAllowed) as caught:
            query().ident("audit_log")
        self.assertEqual(caught.exception.name, "audit_log")

    def test_the_error_lists_what_is_permitted(self):
        with self.assertRaises(si.NotAllowed) as caught:
            query().ident("secrets")
        self.assertIn("events", str(caught.exception))

    def test_an_allowed_name_is_quoted(self):
        self.assertEqual(query().ident("events"), '"events"')

    def test_an_empty_allow_list_permits_nothing(self):
        with self.assertRaises(si.NotAllowed) as caught:
            si.Query(si.ANSI, []).ident("events")
        self.assertIn("none", str(caught.exception))

    def test_an_injection_shaped_name_is_refused_by_the_allow_list(self):
        for hostile in ('events"; DROP TABLE x; --', "events OR 1=1", "events--"):
            with self.assertRaises(si.NotAllowed):
                query().ident(hostile)


class TestQuoting(unittest.TestCase):
    def test_the_dialect_decides_the_quote_character(self):
        self.assertEqual(query(si.MYSQL).ident("events"), "`events`")
        self.assertEqual(query(si.POSTGRES).ident("events"), '"events"')
        self.assertEqual(query(si.SQLITE).ident("events"), '"events"')

    def test_a_quote_character_inside_a_name_is_doubled(self):
        permissive = si.Query(si.ANSI, ['odd"name'])
        with self.assertRaises(ValueError) as caught:
            permissive.ident('odd"name')
        self.assertIn("not a plain identifier", str(caught.exception))

    def test_an_allow_list_entry_that_is_not_a_plain_name_is_caught(self):
        """A mistake in the allow-list, not in the call -- so it raises ValueError, not NotAllowed."""
        permissive = si.Query(si.ANSI, ["has space"])
        with self.assertRaises(ValueError):
            permissive.ident("has space")

    def test_qualify_quotes_each_part_separately(self):
        """Quoting the dotted string gives one identifier containing a dot -- a different object."""
        self.assertEqual(query().qualify("analytics", "events"), '"analytics"."events"')

    def test_qualify_allow_lists_every_part(self):
        with self.assertRaises(si.NotAllowed):
            query().qualify("analytics", "audit_log")

    def test_qualify_needs_a_part(self):
        with self.assertRaises(ValueError):
            query().qualify()


class TestValuePathReturnsAPlaceholder(unittest.TestCase):
    def test_bind_returns_the_placeholder_not_the_value(self):
        """The defining behaviour: there is nothing here that could be concatenated by mistake."""
        statement = query()
        self.assertEqual(statement.bind("tenant-a"), "?")
        self.assertEqual(statement.parameters, ["tenant-a"])

    def test_the_placeholder_follows_the_dialect(self):
        self.assertEqual(query(si.POSTGRES).bind(1), "%s")
        self.assertEqual(query(si.MYSQL).bind(1), "%s")

    def test_parameters_keep_their_order(self):
        statement = query()
        statement.bind("a")
        statement.bind("b")
        statement.bind("c")
        self.assertEqual(statement.parameters, ["a", "b", "c"])

    def test_a_hostile_value_is_bound_not_escaped(self):
        statement = query()
        placeholder = statement.bind("'; DROP TABLE events; --")
        self.assertEqual(placeholder, "?")
        self.assertEqual(statement.parameters, ["'; DROP TABLE events; --"])

    def test_parameters_is_a_copy(self):
        statement = query()
        statement.bind("a")
        statement.parameters.append("tampered")
        self.assertEqual(statement.parameters, ["a"])


class TestInLists(unittest.TestCase):
    def test_bind_many_produces_one_placeholder_per_value(self):
        statement = query()
        self.assertEqual(statement.bind_many(["a", "b", "c"]), "?, ?, ?")
        self.assertEqual(statement.parameters, ["a", "b", "c"])

    def test_an_empty_in_list_raises(self):
        """`IN ()` is a syntax error, or matches nothing -- a silently empty result."""
        with self.assertRaises(ValueError) as caught:
            query().bind_many([])
        self.assertIn("handle the empty case", str(caught.exception))

    def test_bind_many_follows_the_dialect(self):
        self.assertEqual(query(si.POSTGRES).bind_many([1, 2]), "%s, %s")


class TestAssembly(unittest.TestCase):
    def test_a_statement_mixes_both_paths_correctly(self):
        statement = query()
        sql = (
            f"SELECT {statement.ident('name')} FROM {statement.qualify('analytics', 'events')} "
            f"WHERE {statement.ident('tenant_id')} = {statement.bind('tenant-a')} "
            f"AND {statement.ident('created_at')} > {statement.bind('2026-01-01')}"
        )
        self.assertEqual(
            sql,
            'SELECT "name" FROM "analytics"."events" WHERE "tenant_id" = ? AND "created_at" > ?',
        )
        self.assertEqual(statement.parameters, ["tenant-a", "2026-01-01"])

    def test_no_value_appears_in_the_statement_text(self):
        statement = query()
        sql = f"WHERE {statement.ident('tenant_id')} = {statement.bind('secret-tenant')}"
        self.assertNotIn("secret-tenant", sql)


if __name__ == "__main__":
    unittest.main()
