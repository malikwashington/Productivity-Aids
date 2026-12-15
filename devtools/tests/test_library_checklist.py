import contextlib
import io
import json
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path

from devtools import library_checklist as lc


def entry(id, kind, title, body, sources=(), languages=None, tags=()):
    lines = ["---", f"id: {id}", f'title: "{title}"', f"kind: {kind}", f"tags: [{', '.join(tags)}]"]
    if languages:
        lines.append(f"languages: [{', '.join(languages)}]")
    if sources:
        lines.append("sources:")
        lines += [f"  - {s}" for s in sources]
    lines += ["---", "", f"# {title}", "", textwrap.dedent(body).strip(), ""]
    return "\n".join(lines)


class LibraryChecklistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.lib = self.tmp / "library"
        (self.lib / "patterns").mkdir(parents=True)
        (self.lib / "anti-patterns").mkdir()
        self.repo = self.tmp / "repo"
        (self.repo / "pkg sub").mkdir(parents=True)

        self.write("anti-patterns/cited-by-source.md", entry(
            "cited-by-source", "anti-pattern", "Not found and error share one return",
            """
            > Every failure becomes an absence.

            ## Idea
            Seen in the fetcher.

            ## Counter
            - Return found, not found or error.

            <!-- BEGIN GENERATED -->
            `elsewhere/generated_only.py` is generated and must not count.
            <!-- END GENERATED -->
            """,
            sources=["own-repo | pkg sub/fetcher.py (working tree)"]))
        self.write("patterns/cited-in-body.md", entry(
            "cited-in-body", "pattern", "Write atomically",
            """
            > Rename into place.

            ## Idea
            See `pkg sub/fetcher.py:12-20` for the helper.

            ## Copy this
            - Write to a temp file, then rename.
            """))
        self.write("patterns/word-match.md", entry(
            "word-match", "pattern", "Throttle retries with backoff",
            """
            > Retries back off exponentially when throttled.

            ## Idea
            A throttled client retries with backoff and jitter.
            """, tags=["throttling"]))
        self.write("patterns/go-only.md", entry(
            "go-only", "pattern", "Throttle goroutines",
            """
            > Throttled backoff for goroutines.
            """, languages=["go"]))
        self.write("patterns/unrelated.md", entry(
            "unrelated", "pattern", "Bitboard move generation",
            """
            > Sliding pieces by magic bitboards.
            """))
        self.write("patterns/bare-name.md", entry(
            "bare-name", "pattern", "Bare file name only",
            """
            > Mentions `fetcher.py` with no folder.
            """))
        (self.repo / "pkg sub" / "fetcher.py").write_text(
            "def fetch_with_backoff(client):\n    # throttled: retry with backoff\n"
            "    return client.retry(backoff=True, throttled=True)\n", encoding="utf-8")

    def write(self, rel, text):
        (self.lib / rel).write_text(text, encoding="utf-8")

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = lc.main([*map(str, args)])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def hits(self, *paths, **kw):
        entries = lc.load_library(self.lib)
        return lc.rank(entries, lc.collect_targets(list(paths)), self.repo, **kw)

    def test_citations_from_sources_and_body_put_the_entry_in_the_cited_tier(self):
        hits = {h.entry.id: h for h in self.hits(self.repo)}
        self.assertEqual(hits["cited-by-source"].tier, "cited")
        self.assertEqual(hits["cited-in-body"].tier, "cited")
        self.assertEqual(hits["cited-by-source"].because, ["cites pkg sub/fetcher.py"])

    def test_cited_entries_come_first_and_anti_patterns_lead_each_tier(self):
        ids = [h.entry.id for h in self.hits(self.repo)]
        self.assertEqual(ids[:2], ["cited-by-source", "cited-in-body"])
        self.assertIn("word-match", ids[2:])

    def test_shared_rare_words_give_a_matched_lead_and_unrelated_entries_stay_out(self):
        hits = {h.entry.id: h for h in self.hits(self.repo)}
        self.assertEqual(hits["word-match"].tier, "matched")
        self.assertIn("backoff", hits["word-match"].because)
        self.assertNotIn("unrelated", hits)

    def test_language_tagged_entries_need_a_target_in_that_language(self):
        self.assertNotIn("go-only", {h.entry.id for h in self.hits(self.repo)})
        (self.repo / "throttle.go").write_text("// throttled backoff goroutines\n", encoding="utf-8")
        self.assertIn("go-only", {h.entry.id for h in self.hits(self.repo)})

    def test_generated_blocks_and_bare_file_names_are_not_citations(self):
        e = lc.parse_entry(self.lib / "anti-patterns/cited-by-source.md", "anti-pattern")
        self.assertEqual(e.cited_paths, ["pkg sub/fetcher.py"])
        hits = {h.entry.id: h for h in self.hits(self.repo)}
        self.assertNotEqual(hits.get("bare-name", None) and hits["bare-name"].tier, "cited")

    def test_counter_and_copy_this_give_the_first_action_line(self):
        a = lc.parse_entry(self.lib / "anti-patterns/cited-by-source.md", "anti-pattern")
        p = lc.parse_entry(self.lib / "patterns/cited-in-body.md", "pattern")
        self.assertEqual(a.counter, "Return found, not found or error.")
        self.assertEqual(p.counter, "Write to a temp file, then rename.")

    def test_kind_and_top_limit_the_list_but_never_drop_cited_entries(self):
        ids = [h.entry.id for h in self.hits(self.repo, kind="pattern", top=0)]
        self.assertEqual(ids, ["cited-in-body"])

    def test_json_output_lists_every_hit_with_its_tier(self):
        code, out, _ = self.run_main(self.repo, "--library", self.lib, "--root", self.repo, "--json")
        self.assertEqual(code, 0)
        rows = json.loads(out)
        self.assertEqual(rows[0]["id"], "cited-by-source")
        self.assertEqual(rows[0]["tier"], "cited")

    def test_markdown_output_is_a_checklist_with_entry_paths(self):
        code, out, _ = self.run_main(self.repo, "--library", self.lib, "--root", self.repo)
        self.assertEqual(code, 0)
        self.assertIn("- [ ] **anti-pattern** `cited-by-source`", out)
        self.assertIn("Entry: `anti-patterns/cited-by-source.md`", out)
        self.assertIn("Counter: Return found, not found or error.", out)

    def test_a_folder_that_is_not_the_library_exits_1(self):
        code, _, err = self.run_main(self.repo, "--library", self.tmp / "nowhere", "--root", self.repo)
        self.assertEqual(code, 1)
        self.assertIn("is not a folder", err)

    def test_a_missing_target_path_exits_2(self):
        code, _, _ = self.run_main(self.repo / "missing.py", "--library", self.lib)
        self.assertEqual(code, 2)

    def test_nothing_relevant_says_so(self):
        empty = self.tmp / "empty.py"
        empty.write_text("x = 1\n", encoding="utf-8")
        code, out, _ = self.run_main(empty, "--library", self.lib, "--root", self.tmp)
        self.assertEqual(code, 0)
        self.assertIn("No entry cites or matches these files.", out)


if __name__ == "__main__":
    unittest.main()
