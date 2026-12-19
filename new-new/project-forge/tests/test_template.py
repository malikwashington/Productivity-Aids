"""Engine tests for _template.py: every construct, strictness, and the ${{ }} exemption. Offline."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _template as T  # noqa: E402


class Variables(unittest.TestCase):
    def test_plain_and_dotted(self):
        self.assertEqual(T.render("hi {{name}} / {{ owner.role }}", {"name": "x", "owner": {"role": "lead"}}),
                         "hi x / lead")

    def test_filters(self):
        v = {"n": "Orders API_v2"}
        self.assertEqual(T.render("{{n|lower}}", v), "orders api_v2")
        self.assertEqual(T.render("{{n|upper}}", v), "ORDERS API_V2")
        self.assertEqual(T.render("{{n|kebab}}", v), "orders-api-v2")
        self.assertEqual(T.render("{{n|snake}}", v), "orders_api_v2")
        self.assertEqual(T.render("{{ n | kebab | upper }}", v), "ORDERS-API-V2")
        self.assertEqual(T.render("{{n|snake}}", {"n": "camelCaseName"}), "camel_case_name")

    def test_bool_renders_lowercase(self):
        self.assertEqual(T.render("{{flag}}", {"flag": True}), "true")


class Blocks(unittest.TestCase):
    def test_if_else(self):
        tpl = "{{#if on}}yes{{else}}no{{/if}}"
        self.assertEqual(T.render(tpl, {"on": "1"}), "yes")
        for falsy in ("", "false", "0", "no", None, [], {}, False):
            self.assertEqual(T.render(tpl, {"on": falsy}), "no", falsy)

    def test_if_without_else(self):
        self.assertEqual(T.render("a{{#if x}}b{{/if}}c", {"x": ""}), "ac")

    def test_each_scalars_and_meta(self):
        tpl = "{{#each xs}}{{@index}}={{this}}{{#if @last}}.{{else}},{{/if}}{{/each}}"
        self.assertEqual(T.render(tpl, {"xs": ["a", "b", "c"]}), "0=a,1=b,2=c.")

    def test_each_objects_expose_keys_and_outer_scope(self):
        tpl = "{{#each items}}{{name}}@{{project}};{{/each}}"
        self.assertEqual(T.render(tpl, {"project": "p", "items": [{"name": "a"}, {"name": "b"}]}), "a@p;b@p;")

    def test_item_key_shadows_outer(self):
        self.assertEqual(T.render("{{name}}:{{#each xs}}{{name}}{{/each}}", {"name": "outer", "xs": [{"name": "in"}]}),
                         "outer:in")

    def test_nested(self):
        tpl = "{{#each groups}}[{{#each members}}{{this}}{{/each}}]{{/each}}"
        self.assertEqual(T.render(tpl, {"groups": [{"members": [1, 2]}, {"members": []}]}), "[12][]")

    def test_each_needs_a_list(self):
        with self.assertRaises(T.TemplateError):
            T.render("{{#each x}}{{/each}}", {"x": "string"})


class Strictness(unittest.TestCase):
    def test_unknown_variable_lists_every_problem(self):
        with self.assertRaises(T.TemplateError) as cm:
            T.render("{{a}}\n{{b}}\n{{#if c}}{{/if}}", {})
        self.assertEqual(len(cm.exception.problems), 3)
        self.assertIn("line 2", cm.exception.problems[1])

    def test_none_is_unset(self):
        with self.assertRaises(T.TemplateError):
            T.render("{{a}}", {"a": None})

    def test_unknown_filter(self):
        with self.assertRaises(T.TemplateError) as cm:
            T.render("{{a|shout}}", {"a": "x"})
        self.assertIn("unknown filter", str(cm.exception))

    def test_unbalanced_blocks(self):
        for tpl in ("{{#if a}}x", "x{{/if}}", "{{#each a}}{{/if}}", "{{else}}"):
            with self.assertRaises(T.TemplateError, msg=tpl):
                T.render(tpl, {"a": [1]})

    def test_where_is_reported(self):
        with self.assertRaises(T.TemplateError) as cm:
            T.render("{{zz}}", {}, where="ci.json")
        self.assertIn("ci.json", str(cm.exception))


class Exemptions(unittest.TestCase):
    def test_dollar_expressions_are_never_touched(self):
        tpl = "group: ci-${{ github.ref }}\nif: ${{ github.event_name == 'push' }}\n${{ each x in parameters.images }}:"
        self.assertEqual(T.render(tpl, {}), tpl)

    def test_dollar_next_to_a_real_var(self):
        self.assertEqual(T.render("${{ env.A }} {{name}}", {"name": "n"}), "${{ env.A }} n")

    def test_non_tag_braces_are_literal(self):
        for tpl in ('{{}}', '{{ "a": 1 }}', 'x = {{1, 2}}', "f'{x}'", "{single}"):
            self.assertEqual(T.render(tpl, {}), tpl)

    def test_has_tags(self):
        self.assertFalse(T.has_tags("${{ secrets.X }} and {{ }}"))
        self.assertTrue(T.has_tags("{{name}}"))


class Helpers(unittest.TestCase):
    def test_render_path(self):
        self.assertEqual(T.render_path("loads/{{name|snake}}_load.json", {"name": "sales-feed"}),
                         "loads/sales_feed_load.json")
        with self.assertRaises(T.TemplateError):
            T.render_path("{{#if a}}x{{/if}}", {"a": 1})

    def test_render_value_walks_json(self):
        out = T.render_value({"a": ["{{n}}", 1, {"b": "{{n|upper}}"}], "c": None}, {"n": "x"})
        self.assertEqual(out, {"a": ["x", 1, {"b": "X"}], "c": None})

    def test_variables_used(self):
        self.assertEqual(T.variables_used("{{a}} {{#each b}}{{this}}{{@index}}{{/each}} {{c.d}} {{a}}"), ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
