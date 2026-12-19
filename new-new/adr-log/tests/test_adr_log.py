"""Offline tests for adr_log.py, in temporary folders."""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import adr_log  # noqa: E402


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = adr_log.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


def fill(path: Path):
    """Replace template placeholders with real text, as an author would."""
    import re
    text = re.sub(r"<[^>]*>", "Filled in.", path.read_text(encoding="utf-8"), flags=re.S)
    path.write_text(text, encoding="utf-8")


class AdrLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name) / "docs" / "adr"

    def tearDown(self):
        self.tmp.cleanup()

    def files(self):
        return sorted(p.name for p in self.d.glob("[0-9]*.md"))

    def test_new_numbers_and_template(self):
        self.assertEqual(run("new", "Use a queue!", "--dir", self.d, "--date", "2026-05-01")[0], 0)
        self.assertEqual(run("new", "Second one", "--dir", self.d, "--date", "2026-05-02")[0], 0)
        self.assertEqual(self.files(), ["0001-use-a-queue.md", "0002-second-one.md"])
        text = (self.d / "0001-use-a-queue.md").read_text()
        for needle in ("# ADR-0001: Use a queue!", "**Status:** Proposed", "**Date:** 2026-05-01",
                       "## Context", "## Decision", "## Consequences", "## Alternatives"):
            self.assertIn(needle, text)
        code, out, _ = run("lint", "--dir", self.d)       # Proposed with placeholders: warnings only
        self.assertEqual(code, 0, out)
        self.assertIn("WARN", out)

    def test_supersede_links_both_ways_and_lints_clean(self):
        run("new", "Poll for changes", "--dir", self.d, "--date", "2026-05-01")
        fill(self.d / "0001-poll-for-changes.md")
        (self.d / "0001-poll-for-changes.md").write_text(
            (self.d / "0001-poll-for-changes.md").read_text().replace("Proposed", "Accepted"))
        self.assertEqual(run("supersede", "1", "Use webhooks", "--dir", self.d, "--date", "2026-06-01")[0], 0)
        fill(self.d / "0002-use-webhooks.md")
        old = (self.d / "0001-poll-for-changes.md").read_text()
        new = (self.d / "0002-use-webhooks.md").read_text()
        self.assertIn("**Status:** Superseded", old)
        self.assertIn("**Superseded-by:** [ADR-0002](0002-use-webhooks.md)", old)
        self.assertIn("**Supersedes:** [ADR-0001](0001-poll-for-changes.md)", new)
        self.assertIn("**Status:** Accepted", new)
        code, out, _ = run("lint", "--dir", self.d)
        self.assertEqual(code, 0, out)
        self.assertEqual(run("supersede", "1", "Again", "--dir", self.d)[0], 2)   # already superseded
        code, out, _ = run("list", "--dir", self.d)
        self.assertIn("superseded by 0002", out)

    def test_lint_catches_each_problem(self):
        run("seed", "--dir", self.d, "--date", "2026-07-01")
        self.assertEqual(run("lint", "--dir", self.d)[0], 0)
        p = self.d / "0002-structured-json-logging-schema.md"
        t = p.read_text()
        p.write_text(t.replace("**Status:** Proposed", "**Status:** Maybe").replace("## Alternatives", "## Other"))
        dup = self.d / "0002-duplicate.md"
        dup.write_text((self.d / "0001-use-stdlib-http-until-a-framework-is-approved.md").read_text()
                       .replace("ADR-0001", "ADR-0002"))
        q = self.d / "0004-build-once-promote-by-digest.md"
        q.write_text(q.read_text().replace("- **Deciders:**", "- **Supersedes:** [ADR-0005](0005-keyless-ci-to-cloud-authentication.md)\n- **Deciders:**")
                     .replace("**Date:** 2026-07-01", "**Date:** 2026-13-01"))
        r = self.d / "0006-tenant-isolation-model.md"
        r.write_text(r.read_text().replace("**Status:** Proposed", "**Status:** Superseded") + "\nSee [gone](missing.md).\n")
        (self.d / "notes.md").write_text("stray")
        code, out, _ = run("lint", "--dir", self.d)
        self.assertEqual(code, 1)
        for needle in ("invalid status 'Maybe'", "missing section '## Alternatives'", "duplicate number",
                       "one-directional", "invalid Date", "status Superseded but no Superseded-by",
                       "broken link missing.md", "notes.md: file name"):
            self.assertIn(needle, out)

    def test_broken_supersede_target(self):
        run("seed", "--dir", self.d, "--only", "1", "--date", "2026-07-01")
        p = self.d / "0001-use-stdlib-http-until-a-framework-is-approved.md"
        p.write_text(p.read_text().replace("- **Deciders:**", "- **Supersedes:** [ADR-0009](0009-nope.md)\n- **Deciders:**"))
        code, out, _ = run("lint", "--dir", self.d)
        self.assertEqual(code, 1)
        self.assertIn("broken (no such file)", out)

    def test_seed_renumbers_and_rewrites_links(self):
        run("new", "Existing decision", "--dir", self.d)
        self.assertEqual(run("seed", "--dir", self.d, "--date", "2026-07-01")[0], 0)
        self.assertEqual(len(self.files()), 7)
        cfg = (self.d / "0004-config-contract-with-fail-fast-validation.md").read_text()
        self.assertIn("# ADR-0004:", cfg)
        self.assertIn("[ADR-0002](0002-use-stdlib-http-until-a-framework-is-approved.md)", cfg)
        self.assertIn("**Status:** Proposed", cfg)
        self.assertIn("**Date:** 2026-07-01", cfg)
        self.assertEqual(run("lint", "--dir", self.d)[0], 0)

    def test_index_respects_hand_written_readme(self):
        run("seed", "--dir", self.d, "--date", "2026-07-01")
        self.assertEqual(run("index", "--dir", self.d)[0], 0)
        readme = (self.d / "README.md").read_text()
        self.assertIn(adr_log.GENERATED_MARKER, readme)
        self.assertIn("| [0006](0006-tenant-isolation-model.md) | Proposed |", readme)
        (self.d / "README.md").write_text("# Our ADRs\nhand-written\n")
        run("index", "--dir", self.d)
        self.assertEqual((self.d / "README.md").read_text(), "# Our ADRs\nhand-written\n")
        self.assertTrue((self.d / "README.generated.md").exists())

    def test_seed_folder_itself_is_clean(self):
        code, out, _ = run("lint", "--dir", ROOT / "seed")
        self.assertEqual(code, 0, out)

    def test_bad_input(self):
        self.assertEqual(run("new", "x", "--dir", self.d, "--status", "Done")[0], 2)
        self.assertEqual(run("new", "x", "--dir", self.d, "--date", "2026-02-30")[0], 2)
        self.assertEqual(run("lint", "--dir", self.d / "nope")[0], 2)
        self.assertEqual(run("supersede", "9", "x", "--dir", self.d)[0], 2)


if __name__ == "__main__":
    unittest.main()
