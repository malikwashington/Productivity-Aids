"""Evaluation through the serving path for {{name}}: build the index, then ask rag_lite.answer.

The scripted model always cites the first passage it is shown and claims "30 days". The answer counts
only when rag-lite accepts the citation AND the cited chunk is from retention.md AND that chunk's text
holds the claim, so a citation that merely exists is not taken as evidence.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import contextlib
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUESTION = "How long are request records retained?"
CLAIM = "30 days"
SOURCE = "retention.md"


def load_rag_lite():
    spec = importlib.util.spec_from_file_location("rag_lite_serve_path", str(ROOT / "tools/rag-lite/rag_lite.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# characters that join a number to what is beside it: hyphens, dashes, the minus sign, slash, point, comma
JOINERS = "-\u2010\u2011\u2012\u2013\u2014\u2212/.,"


def states(text: str, claim: str) -> bool:
    """Whether text states claim as whole tokens: case-insensitive, any run of whitespace between words,
    and never inside a longer word or number. "30 days" is not in "130 days", "1.30 days", "-30 days",
    "10-30 days" or "1/30 days" (a claim starting with a digit may not follow a joiner), nor in
    "30 days" followed by a combining mark."""
    words = r"\s+".join(re.escape(w) for w in claim.lower().split())
    joiner = "[" + re.escape(JOINERS) + "]"
    lead = f"(?<!{joiner})" if claim[:1].isdigit() else rf"(?<!\d{joiner})"
    low = text.lower()
    for m in re.finditer(r"(?<!\w)" + lead + words + rf"(?!\w)(?!{joiner}\d)", low):
        after = low[m.end():m.end() + 1]
        if not (after and unicodedata.category(after).startswith("M")):
            return True
    return False


class ScriptedClient:
    """Replies citing the first [chunk_id] in the prompt and stating the given claim."""

    def __init__(self, claim=CLAIM):
        self.claim, self.prompts = claim, []

    def call(self, req):
        prompt = req.messages[-1]["content"]
        self.prompts.append(prompt)
        first = re.search(r"\[([0-9a-f]{6,64})\]", prompt)
        cite = f" [{first.group(1)}]" if first else ""
        return {"text": f"Request records are retained for {self.claim}{cite}."}


class ServePath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rag = load_rag_lite()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "source"
        shutil.copytree(ROOT / "docs/source", self.src)
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def build(self):
        p = subprocess.run([sys.executable, "scripts/build_index.py", "--source", str(self.src), "--out", str(self.out)],
                           cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p.stdout

    def ask(self, client):
        """rag_lite.answer's result and the list of reasons the answer is not supported (empty: supported)."""
        with contextlib.closing(self.rag.open_index(self.out / "rag.sqlite")) as con:
            res = self.rag.answer(con, QUESTION, client=client)
            if not res["ok"]:
                return res, [f"rag-lite did not accept the answer: {res['reason']}"]
            problems = []
            if not states(res["answer"], CLAIM):
                problems.append(f"the answer does not state {CLAIM!r}")
            cid = res["citations"][0]
            sources = [r["source"] for r in self.rag.refs_for(con, cid)]
            if SOURCE not in sources:
                problems.append(f"the cited chunk is from {sources}, not {SOURCE}")
            row = con.execute("SELECT text FROM chunks WHERE chunk_id=?", (cid,)).fetchone()
            if row is None or not states(row[0], CLAIM):
                problems.append(f"the cited chunk does not contain {CLAIM!r}")
            return res, problems

    def indexed_sources(self):
        with contextlib.closing(self.rag.open_index(self.out / "rag.sqlite")) as con:
            return sorted(r[0] for r in con.execute("SELECT DISTINCT source FROM refs"))

    def test_answer_cites_the_retention_chunk_holding_the_claim(self):
        self.build()
        client = ScriptedClient()
        res, problems = self.ask(client)
        self.assertTrue(res["ok"], res["reason"])
        self.assertEqual(problems, [])
        self.assertEqual(len(client.prompts), 1)

    def test_same_reply_fails_once_retention_md_is_withdrawn(self):
        self.build()
        (self.src / SOURCE).rename(Path(self.tmp.name) / SOURCE)
        out = self.build()
        # the failure below must come from the withdrawn document, not a stale or failed build
        self.assertIn("2 document(s)", out)
        self.assertNotIn(SOURCE, self.indexed_sources())
        client = ScriptedClient()
        res, problems = self.ask(client)
        if res["ok"]:   # rag-lite accepted a real citation: the evidence check is what refuses it
            self.assertEqual(len(problems), 2, problems)
            self.assertTrue(problems[0].startswith("the cited chunk is from"), problems)
            self.assertEqual(problems[1], f"the cited chunk does not contain {CLAIM!r}")
        else:           # the scripted reply always cites a retrieved id, so only an empty retrieval refuses it
            self.assertEqual(problems, ["rag-lite did not accept the answer: nothing retrieved"])
            self.assertEqual(client.prompts, [])

    def test_a_longer_number_in_the_source_does_not_support_the_claim(self):
        """Adversary F2: a policy of 130 days held "30 days" as a substring and was taken as support."""
        doc = self.src / SOURCE
        doc.write_text(doc.read_text(encoding="utf-8").replace("30 days", "130 days"), encoding="utf-8")
        self.build()
        res, problems = self.ask(ScriptedClient())
        self.assertTrue(res["ok"], res["reason"])
        self.assertEqual(problems, [f"the cited chunk does not contain {CLAIM!r}"])

    def test_a_wrong_claim_on_the_right_chunk_fails(self):
        self.build()
        res, problems = self.ask(ScriptedClient(claim="90 days"))
        self.assertTrue(res["ok"], res["reason"])
        self.assertEqual(problems, [f"the answer does not state {CLAIM!r}"])


class ClaimMatching(unittest.TestCase):
    """The claim matches on token boundaries, case-insensitively, with whitespace normalised."""

    def test_not_inside_a_longer_token(self):
        for text in ("kept for 130 days", "kept for 300 days", "kept for 30 daysx", "kept for 1.30 days",
                     "kept for 2,30 days", "kept for x30 days", "kept for 30 days_old"):
            self.assertFalse(states(text, CLAIM), text)

    def test_not_after_a_digit_joining_character_or_before_a_combining_mark(self):
        for text in ("kept for -30 days", "kept for 10-30 days", "kept for 7\u201330 days", "kept for 7\u201430 days",
                     "kept for 1/30 days", "kept for 1.30 days", "kept for 1,30 days", "kept for \u221230 days",
                     "kept for 30 days\u0301", "kept for 30 days\u20dd later"):
            self.assertFalse(states(text, CLAIM), ascii(text))

    def test_accepted_forms(self):
        for text in ("kept for 30 days.", "(30 days)", "kept for 30  days", "kept for 30\n   days", "30 DAYS",
                     "30 days", "for 30 days, then purged", "kept for 30 days,", "kept: 30 days", "\"30 days\""):
            self.assertTrue(states(text, CLAIM), text)


if __name__ == "__main__":
    unittest.main()
