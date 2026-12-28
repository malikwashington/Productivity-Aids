import copy
import json
import unittest

from llmkit import grounded
from llmkit._kit import structured_output

EVIDENCE = {
    "rev-q3": {"text": "$4.1M", "source": "report.pdf"},
    "note-7": {"text": "Demand was strong across all regions this year."},
}


def reply(*claims, kind="summary", not_found=()):
    return {"sections": [{"kind": kind, "claims": [{"parts": list(c)} for c in claims]}],
            "not_found": list(not_found)}


def reason_of(*parts, **options):
    return grounded.claim_reason({"parts": list(parts)}, EVIDENCE, **options)


class ShapeTest(unittest.TestCase):
    def test_good_reply_passes_both_validators(self):
        good = reply([{"text": "Revenue was "}, {"ref": "rev-q3"}],
                     [{"ref": "note-7", "start": 0, "end": 18}],
                     not_found=[{"reason": "no_evidence", "subject": "margins"}])
        self.assertEqual(grounded.reply_problems(good), [])
        self.assertEqual(structured_output().validate(good, grounded.REPLY_SCHEMA), [])

    def test_empty_not_found_is_a_valid_reply(self):
        so = structured_output()
        self.assertEqual(so.validate(reply([{"ref": "rev-q3"}]), grounded.REPLY_SCHEMA), [])

    def test_all_not_found_reply_passes_schema_and_gate(self):
        # Ruling R9: sections: [] is a legitimate "could not answer" reply.
        r = {"sections": [], "not_found": [{"reason": "no_evidence", "subject": "margins"}]}
        self.assertEqual(structured_output().validate(r, grounded.REPLY_SCHEMA), [])
        self.assertEqual(grounded.reply_problems(r), [])
        self.assertTrue(grounded.check(r, EVIDENCE)["schema_ok"])

    def test_bad_shapes(self):
        cases = {
            "extra top key": {**reply([{"ref": "rev-q3"}]), "notes": "x"},
            "unknown kind": reply([{"ref": "rev-q3"}], kind="essay"),
            "empty parts": reply([]),
            "empty text": reply([{"text": ""}, {"ref": "rev-q3"}]),
            "text and ref": reply([{"text": "a", "ref": "rev-q3"}]),
            "start without end": reply([{"ref": "note-7", "start": 0}]),
            "bool offset": reply([{"ref": "note-7", "start": False, "end": 3}]),
            "bad reason": reply([{"ref": "rev-q3"}],
                                not_found=[{"reason": "shrug", "subject": "x"}]),
            "blank subject": reply([{"ref": "rev-q3"}],
                                   not_found=[{"reason": "no_evidence", "subject": " "}]),
        }
        for name, bad in cases.items():
            self.assertTrue(grounded.reply_problems(bad), name)
            result = grounded.check(bad, EVIDENCE)
            self.assertFalse(result["schema_ok"], name)
            self.assertIsNone(result["outcome"], name)

    def test_kinds_and_reasons_are_configurable(self):
        r = reply([{"ref": "rev-q3"}], kind="essay",
                  not_found=[{"reason": "late", "subject": "AB-1"}])
        self.assertEqual(grounded.reply_problems(r, ("essay",), ("late",)), [])
        self.assertEqual(grounded.reply_problems(r, None, ("late",)), [])
        self.assertTrue(grounded.reply_problems(r, None, ("late",),
                                                subject_pattern=r"[a-z]+"))
        schema = grounded.reply_schema(None, ("late",))
        self.assertEqual(structured_output().validate(r, schema), [])

    def test_instructions_follow_the_options(self):
        self.assertIn("comparison", grounded.INSTRUCTIONS)
        self.assertIn("Never write a number", grounded.INSTRUCTIONS)
        text = grounded.instructions(("a", "b"), ("gone",), literal_numbers=False)
        self.assertNotIn("Never write a number", text)
        self.assertIn("R is one of: gone.", text)


class ClaimTest(unittest.TestCase):
    def test_reasons(self):
        self.assertEqual(reason_of({"text": "Things went well."}), "no_reference")
        self.assertEqual(reason_of({"ref": "made-up"}), "unknown_reference")
        self.assertEqual(reason_of({"ref": "note-7", "start": 5, "end": 500}),
                         "span_outside_served")
        self.assertEqual(reason_of({"ref": "note-7", "start": 5, "end": 5}),
                         "span_outside_served")
        self.assertEqual(reason_of({"ref": "note-7", "start": -1, "end": 3}),
                         "span_outside_served")
        self.assertEqual(reason_of({"text": "Revenue was 4.1M, see "}, {"ref": "rev-q3"}),
                         "literal_number")
        self.assertEqual(reason_of({"text": "Revenue roughly doubled, see "},
                                   {"ref": "rev-q3"}), None)
        self.assertEqual(reason_of({"text": "Two regions grew: "}, {"ref": "note-7"}),
                         "literal_number")
        self.assertEqual(reason_of({"text": "It said “strong” in "}, {"ref": "note-7"}),
                         "literal_quote")
        self.assertEqual(reason_of({"text": "It said 'strong' in "}, {"ref": "note-7"}),
                         "literal_quote")
        self.assertIsNone(reason_of({"text": "Revenue was "}, {"ref": "rev-q3"}))

    def test_span_needs_text_on_the_item(self):
        evidence = {"x": {"value": 3}}
        claim = {"parts": [{"ref": "x", "start": 0, "end": 1}]}
        self.assertEqual(grounded.claim_reason(claim, evidence), "span_outside_served")

    def test_literal_number_rule_is_switchable(self):
        parts = ({"text": "Up 14% to "}, {"ref": "rev-q3"})
        self.assertEqual(reason_of(*parts), "literal_number")
        self.assertIsNone(reason_of(*parts, literal_numbers=False))

    def test_apostrophes_in_words_are_not_quotes(self):
        for text in ("It's the firm's best year per ", "O'Neil's team cited ",
                     "the companies' revenue per "):
            self.assertIsNone(reason_of({"text": text}, {"ref": "note-7"}), text)

    def test_plural_possessive_before_a_ref_is_not_a_quote(self):
        # Regression: an apostrophe after a plural was accepted only when another word
        # followed in the same text part, so "both companies' " + ref was rejected.
        for text in ("both companies' ", "both companies'", "the regions', per "):
            self.assertIsNone(reason_of({"text": text}, {"ref": "note-7"}), text)
        self.assertEqual(reason_of({"text": "a 'quote' "}, {"ref": "note-7"}),
                         "literal_quote")

    def test_verify_fn(self):
        seen = []

        def verify(handle, item):
            seen.append(handle)
            return "stale" if handle == "rev-q3" else None

        self.assertEqual(reason_of({"ref": "rev-q3"}, {"ref": "rev-q3"}, verify_fn=verify),
                         "stale")
        self.assertEqual(seen, ["rev-q3"])          # each handle checked once
        self.assertIsNone(reason_of({"ref": "note-7"}, verify_fn=verify))

        def broken(handle, item):
            raise KeyError("inputs")

        self.assertEqual(reason_of({"ref": "note-7"}, verify_fn=broken), "verify_error")


class LiteralNumberTest(unittest.TestCase):
    def test_matches_read_as_a_reader_would_quote_them(self):
        cases = {
            "Revenue was $4,100 and 2.5 million dollars": ["$4,100", "2.5 million dollars"],
            "fifty-five percent of buyers": ["fifty-five percent"],
            "Up 14 % on ": ["14 %"],
            "growth of 5-10% in ": ["5", "10%"],
            "about two hundred thousand shares": ["two hundred thousand shares"],
            "Twenty basis points": ["twenty basis points"],
            "-3.5 against ": ["-3.5"],
        }
        for text, expected in cases.items():
            self.assertEqual(grounded.find_literal_numbers(text), expected, text)

    def test_one_time_and_one_off_are_not_figures(self):
        for text in ("a one-time charge per ", "One-off items per ", "one-offs per "):
            self.assertEqual(grounded.find_literal_numbers(text), [], text)
        self.assertEqual(grounded.find_literal_numbers("one item per "), ["one"])

    def test_digits_in_any_script(self):
        # Regression: an ASCII-only digit class let "٣" (Arabic-Indic) and "３"
        # (fullwidth) through.
        self.assertEqual(grounded.find_literal_numbers("\u0663 regions"), ["\u0663"])
        self.assertEqual(grounded.find_literal_numbers("\uff13 units"), ["\uff13"])

    def test_pattern_is_reusable(self):
        match = grounded.LITERAL_NUMBER.search("cut by two million euros, per")
        self.assertEqual(match.group("word", "suffix"), ("two", " million euros"))

    def test_count_exemption(self):
        exempt = [grounded.count_exemption(3)]
        for text in ("All three grew, per ", "each of the three vendors ",
                     "these three reported "):
            self.assertEqual(grounded.find_literal_numbers(text, exempt), [], text)
        self.assertEqual(grounded.find_literal_numbers("three vendors ", exempt), ["three"])
        self.assertEqual(grounded.find_literal_numbers("the three million ", exempt),
                         ["million"])
        self.assertEqual(grounded.find_literal_numbers("the two vendors ", exempt), ["two"])
        for bad in (0, 21, True, "3"):
            with self.assertRaises(ValueError):
                grounded.count_exemption(bad)

    def test_count_exemption_does_not_cover_a_hyphenated_compound(self):
        # Regression: "the two-year period" was exempt when two entities were in scope.
        exempt = [grounded.count_exemption(2)]
        self.assertEqual(grounded.find_literal_numbers("over the two-year period ", exempt),
                         ["two"])

    def test_string_patterns_and_claim_reason(self):
        parts = ({"text": "In the Top Ten list, "}, {"ref": "rev-q3"})
        self.assertEqual(reason_of(*parts), "literal_number")
        self.assertIsNone(reason_of(*parts, exempt=[r"\btop ten\b"]))

    def test_instructions_mention_the_count(self):
        text = grounded.instructions(count=4)
        self.assertIn('"each of the four"', text)
        self.assertNotIn("each of the", grounded.INSTRUCTIONS)


class RejectionDetailTest(unittest.TestCase):
    def test_rejections_carry_what_matched(self):
        r = reply([{"text": "Up 14% and two million, per "}, {"ref": "rev-q3"}],
                  [{"text": "It said \u201cstrong\u201d in "}, {"ref": "note-7"}],
                  [{"text": "Odd "}, {"ref": "nope"}])
        rejected = grounded.check(r, EVIDENCE)["rejected"]
        self.assertEqual(rejected[0]["matched"], ["14%", "two million"])
        self.assertEqual(rejected[1]["quote"], "\u201c")
        self.assertEqual(set(rejected[2]), {"section", "claim", "reason", "parts"})

    def test_count_exemption_in_check(self):
        r = reply([{"text": "All three vendors, per "}, {"ref": "note-7"}])
        self.assertEqual(grounded.check(r, EVIDENCE)["outcome"], "not_found")
        checked = grounded.check(r, EVIDENCE, exempt=[grounded.count_exemption(3)])
        self.assertEqual(checked["outcome"], "answered")


class SpellingTest(unittest.TestCase):
    names = {"acme": ["Acme Industrial"], "nw": "Northwind Traders"}

    def check(self, text, **options):
        r = reply([{"text": text}, {"ref": "note-7"}])
        return grounded.check(r, EVIDENCE, names=self.names, **options)

    def test_near_miss_is_a_finding_not_a_rejection(self):
        checked = self.check("Industriel and Nortwind both said ")
        self.assertEqual(checked["outcome"], "answered")
        [claim] = checked["sections"][0]["claims"]
        self.assertEqual(claim["findings"], [
            {"kind": "name_spelling", "word": "Industriel", "expected": "industrial",
             "entity": "acme"},
            {"kind": "name_spelling", "word": "Nortwind", "expected": "northwind",
             "entity": "nw"},
        ])
        rendered = grounded.render(checked, EVIDENCE)
        self.assertIn("findings", rendered[0]["claims"][0])

    def test_correct_short_known_and_distant_words_pass(self):
        for text in ("Northwind and Industrial said ", "Acmo said ",
                     "Traders said ", "Something unrelated: "):
            claim = self.check(text)["sections"][0]["claims"][0]
            self.assertNotIn("findings", claim, text)
        self.assertIn("findings", self.check("Industrials, per ")["sections"][0]["claims"][0])
        claim = self.check("Industrials, per ", known_words=["INDUSTRIALS"])
        self.assertNotIn("findings", claim["sections"][0]["claims"][0])

    def test_each_word_reported_once_and_rejected_claims_skipped(self):
        claim = self.check("Nortwind, Nortwind: ")["sections"][0]["claims"][0]
        self.assertEqual(len(claim["findings"]), 1)
        self.assertEqual(self.check("Nortwind sold 5 ")["rejected"][0]["reason"],
                         "literal_number")
        self.assertEqual(grounded._levenshtein("kitten", "sitting"), 3)


class CheckAndRenderTest(unittest.TestCase):
    def test_outcomes(self):
        good = [{"text": "Revenue was "}, {"ref": "rev-q3"}, {"text": "."}]
        bad = [{"text": "Revenue was 4.1M."}]
        self.assertEqual(grounded.check(reply(good), EVIDENCE)["outcome"], "answered")
        partial = grounded.check(reply(good, bad), EVIDENCE)
        self.assertEqual(partial["outcome"], "partial")
        self.assertEqual(partial["rejected"], [{"section": 0, "claim": 1,
                                                "reason": "no_reference", "parts": bad}])
        missing = reply(good, not_found=[{"reason": "no_evidence", "subject": "margins"}])
        self.assertEqual(grounded.check(missing, EVIDENCE)["outcome"], "partial")
        self.assertEqual(grounded.check(reply(bad), EVIDENCE)["outcome"], "not_found")
        self.assertEqual(grounded.check(reply(bad), EVIDENCE)["sections"], [])

    def test_render_copies_figures_and_quotes_from_evidence(self):
        r = reply([{"text": "Revenue was "}, {"ref": "rev-q3"}, {"text": "."}],
                  [{"text": "The note says "}, {"ref": "note-7", "start": 0, "end": 18}])
        before = copy.deepcopy(r)
        checked = grounded.check(r, EVIDENCE)
        rendered = grounded.render(checked, EVIDENCE)
        first = rendered[0]["claims"][0]["parts"][1]["rendered"]
        self.assertEqual(first, {"text": "$4.1M", "source": "report.pdf", "handle": "rev-q3"})
        span = rendered[0]["claims"][1]["parts"][1]["rendered"]
        self.assertEqual((span["text"], span["start"], span["end"]),
                         ("Demand was strong ", 0, 18))
        self.assertEqual(grounded.to_text(rendered),
                         "Revenue was $4.1M.\nThe note says “Demand was strong ”")
        self.assertEqual(r, before)
        self.assertEqual(EVIDENCE["note-7"]["text"],
                         "Demand was strong across all regions this year.")


class ServedTest(unittest.TestCase):
    payload = {"call_id": "c1", "evidence": [{"handle": "h1", "text": "Up sharply."}]}

    def entries(self, payload, disposition="served"):
        return [{"call_id": "c1", "disposition": disposition,
                 "payload_sha256": grounded.payload_sha256(payload)}]

    def test_canonical_is_order_and_spacing_independent(self):
        a = json.dumps({"b": 1, "a": "é"}, indent=2)
        b = '{"a":"é","b":1}'
        self.assertEqual(grounded.payload_sha256(json.loads(a)),
                         grounded.payload_sha256(json.loads(b)))
        self.assertEqual(grounded.canonical({"b": 1, "a": "é"}), b.encode("utf-8"))

    def test_matching_payload_counts_in_any_form(self):
        entries = self.entries(self.payload)
        for seen in (self.payload, json.dumps(self.payload, indent=1),
                     grounded.canonical(self.payload)):
            self.assertEqual(grounded.served(entries, [seen]),
                             {"h1": self.payload["evidence"][0]})

    def test_altered_unrecorded_or_unserved_payload_counts_for_nothing(self):
        altered = copy.deepcopy(self.payload)
        altered["evidence"][0]["text"] = "Up 900%."
        self.assertEqual(grounded.served(self.entries(self.payload), [altered]), {})
        self.assertEqual(grounded.served([], [self.payload]), {})
        self.assertEqual(grounded.served(self.entries(self.payload, "error"),
                                         [self.payload]), {})
        self.assertEqual(grounded.served(self.entries(self.payload), ["{not json", 7]), {})

    def test_evidence_as_mapping_or_custom_extractor(self):
        mapped = {"evidence": {"h2": {"text": "x"}}}
        self.assertEqual(grounded.served(self.entries(mapped), [mapped]),
                         {"h2": {"text": "x"}})
        custom = {"rows": [["h3", "y"]]}
        got = grounded.served(self.entries(custom), [custom],
                              evidence_fn=lambda p: ((h, {"text": t}) for h, t in p["rows"]))
        self.assertEqual(got, {"h3": {"text": "y"}})

    def test_responses_adapter(self):
        out = json.dumps(self.payload)
        response = {"output": [
            {"type": "message", "content": []},
            {"type": "mcp_call", "status": "completed", "error": None, "output": out},
            {"type": "mcp_call", "status": "failed", "error": None, "output": "x"},
            {"type": "mcp_call", "status": "completed", "error": "boom", "output": "y"},
        ]}
        self.assertEqual(grounded.responses_mcp_payloads(response), [out])
        self.assertEqual(grounded.responses_mcp_payloads(None), [])


if __name__ == "__main__":
    unittest.main()
