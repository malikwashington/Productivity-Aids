"""Offline tests for rag-lite. Network use is limited to a local 127.0.0.1 server for the adapters."""
import contextlib
import gc
import importlib.util
import io
import json
import math
import os
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import warnings
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import rag_lite as rl  # noqa: E402

EXAMPLE = HERE / "example" / "docs"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def scandir_patches(fake):
    """Patches that make every directory listing go through fake, on every supported Python: os.walk looks
    up os.scandir when it runs, but Python 3.9's pathlib bound its own reference at import."""
    patches = [mock.patch.object(os, "scandir", fake)]
    accessor = getattr(pathlib, "_NormalAccessor", None)
    if accessor is not None and hasattr(accessor, "scandir"):
        patches.append(mock.patch.object(accessor, "scandir", staticmethod(fake)))
    return patches


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rl.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class FakeClient:
    """Any object with .call(Request) is a client. This one answers from a script."""

    def __init__(self, reply):
        self.reply, self.requests = reply, []

    def call(self, req):
        self.requests.append(req)
        text = self.reply(req) if callable(self.reply) else self.reply
        return type("Resp", (), {"text": text})()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.docs = self.tmp / "docs"
        shutil.copytree(EXAMPLE, self.docs)
        self.idx = str(self.tmp / "rag.sqlite")
        self.cfg = rl.load_config(str(HERE / "rag-lite.example.json"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, cfg=None, **kw):
        return rl.build_index(self.idx, [str(self.docs)], cfg or self.cfg, log=lambda *_: None, **kw)



class RootCollision(Base):
    def test_same_relative_name_in_two_roots_refused(self):
        a, b = self.tmp / "ra", self.tmp / "rb"
        for r in (a, b):
            r.mkdir()
            (r / "a.md").write_text("# T\n\nbody " + r.name + "\n")
        idx = self.tmp / "coll.sqlite"
        with self.assertRaises(rl.ConfigError) as cm:
            rl.build_index(str(idx), [str(a), str(b)], self.cfg, log=lambda *_: None)
        msg = str(cm.exception)
        self.assertIn("two roots both contain a.md", msg)
        self.assertIn(str(a), msg)
        self.assertIn(str(b), msg)
        self.assertFalse(idx.exists())  # refused before the index was even created

    def test_iterator_roots_do_not_prune_everything(self):
        idx = str(self.tmp / "it.sqlite")
        rl.build_index(idx, [str(self.docs)], self.cfg, log=lambda *_: None)
        before = rl.build_index(idx, [str(self.docs)], self.cfg, log=lambda *_: None)["files_unchanged"]
        stats = rl.build_index(idx, iter([str(self.docs)]), self.cfg, prune=True, log=lambda *_: None)
        self.assertEqual(stats["files_removed"], 0)
        self.assertEqual(stats["files_unchanged"], before)

    def test_same_root_spelled_two_ways_is_not_a_collision(self):
        idx = str(self.tmp / "sp.sqlite")
        alias = self.tmp / "alias"
        os.symlink(str(self.docs), str(alias))
        rl.build_index(idx, [str(self.docs), str(alias)], self.cfg, log=lambda *_: None)

    @unittest.expectedFailure
    def test_same_root_spelled_in_another_letter_case_is_not_a_collision(self):
        """Third pass at a01e308, Task 4 F3, REGRESSION against 15a6e0f. Wanted: on a case-insensitive
        filesystem, one folder named as docs and as DOCS is the same root, as a symlink alias is (test above),
        and the index builds. Now: the two spellings resolve to different strings, so every file is reported as
        a "two roots both contain" collision and the build is refused."""
        alias = self.tmp / "DOCS"
        if not alias.exists() or not alias.samefile(self.docs):
            self.skipTest("needs a case-insensitive filesystem")
        rl.build_index(str(self.tmp / "case.sqlite"), [str(self.docs), str(alias)], self.cfg, log=lambda *_: None)

    def test_collision_leaves_existing_index_unchanged(self):
        a, b = self.tmp / "ra", self.tmp / "rb"
        for r in (a, b):
            r.mkdir()
            (r / "a.md").write_text("# T\n\nbody\n")
        idx = self.tmp / "keep.sqlite"
        rl.build_index(str(idx), [str(a)], self.cfg, log=lambda *_: None)
        with contextlib.closing(sqlite3.connect(str(idx))) as con:
            before = con.execute("SELECT source, sha256 FROM files").fetchall()
        with self.assertRaises(rl.ConfigError):
            rl.build_index(str(idx), [str(a), str(b)], self.cfg, log=lambda *_: None)
        with contextlib.closing(sqlite3.connect(str(idx))) as con:
            self.assertEqual(con.execute("SELECT source, sha256 FROM files").fetchall(), before)


    def test_same_root_listed_twice_is_not_a_collision(self):
        """Pins the chosen behaviour (report, 1c2804d): one root named twice is not refused, and the index
        holds each of its files once."""
        idx = str(self.tmp / "twice.sqlite")
        rl.build_index(idx, [str(self.docs), str(self.docs)], self.cfg, log=lambda *_: None)
        with contextlib.closing(sqlite3.connect(idx)) as con:
            sources = [r[0] for r in con.execute("SELECT source FROM files")]
        self.assertEqual(sorted(sources), sorted(p.relative_to(self.docs).as_posix()
                                                 for p in self.docs.rglob("*") if p.is_file()))

    @unittest.expectedFailure
    def test_same_root_listed_twice_counts_each_file_once(self):
        """Open gap (found in the coverage pass): with one root named twice, the walk indexes every file twice
        and files_indexed reports double; the index itself is right (test above). Not fixed: tests only."""
        stats = rl.build_index(str(self.tmp / "twice.sqlite"), [str(self.docs), str(self.docs)], self.cfg,
                               log=lambda *_: None)
        self.assertEqual(stats["files_indexed"], len([p for p in self.docs.rglob("*") if p.is_file()]))

    @unittest.expectedFailure
    def test_binary_file_does_not_collide_with_a_text_file(self):
        """Open gap (report, 1c2804d): the collision pre-pass counts binary files that indexing then skips, so
        a binary and a text file with the same name in two roots are refused although only one is indexed."""
        a, b = self.tmp / "ra", self.tmp / "rb"
        a.mkdir()
        b.mkdir()
        (a / "a.md").write_text("# T\n\nbody\n")
        (b / "a.md").write_bytes(b"\x00\x01binary")
        try:
            stats = rl.build_index(str(self.tmp / "bin.sqlite"), [str(a), str(b)], self.cfg, log=lambda *_: None)
        except rl.ConfigError as e:
            self.fail(f"binary file counted as a collision: {e}")
        self.assertEqual(stats["files_indexed"], 1)

    def test_build_index_closes_its_connection(self):
        """Guard (report, 1c2804d noted ResourceWarnings in this suite): build_index, which this task changed,
        closes its connection; the remaining warnings come from tests that open the index themselves and are
        on check_all's known-leak list."""
        import gc
        import warnings
        with warnings.catch_warnings():  # collect what other tests left open (known leak) before measuring
            warnings.simplefilter("ignore", ResourceWarning)
            gc.collect()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            self.build()
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])

class SourceReadErrors(Base):
    """Source read problems behave as at the base: rglob skips a folder it cannot list, a dangling link and
    an entry it cannot classify; a listed file that cannot be read stops the build. The collision check and
    the indexing loop read one listing, so whatever is skipped is never indexed and cannot overwrite."""

    def _unreadable(self, folder):
        folder.chmod(0o000)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)  # cleanups run after tearDown: LIFO,
        self.addCleanup(folder.chmod, 0o755)                         # so the folder is readable first
        if os.access(str(folder), os.R_OK):
            self.skipTest("running with permissions that ignore chmod 000")

    def _sources(self, idx):
        with contextlib.closing(sqlite3.connect(idx)) as con:
            return sorted(r[0] for r in con.execute("SELECT source FROM files"))

    def _texts(self, idx):
        with contextlib.closing(sqlite3.connect(idx)) as con:
            return " ".join(r[0] for r in con.execute("SELECT text FROM chunks"))

    def test_listing_failure_of_a_root_overwrites_nothing(self):
        """Was test_listing_failure_in_the_collision_check_stops_before_the_index. A second root whose listing
        fails is skipped, as rglob did at the base; it is not indexed either, so the first root's a.md stays."""
        a, b = self.tmp / "ra", self.tmp / "rb"
        for r in (a, b):
            r.mkdir()
            (r / "a.md").write_text("# T\n\nbody " + r.name + "\n")
        real, failed = os.scandir, []

        def flaky(path):
            if not isinstance(path, int) and Path(path).resolve() == b.resolve() and not failed:
                failed.append(path)
                raise PermissionError(f"injected: cannot list {path}")
            return real(path)

        idx = self.tmp / "flaky.sqlite"
        with contextlib.ExitStack() as stack:
            for patch in scandir_patches(flaky):
                stack.enter_context(patch)
            try:
                rl.build_index(str(idx), [str(a), str(b)], self.cfg, log=lambda *_: None)
            except (rl.ConfigError, OSError):
                return
        self.assertEqual(self._sources(idx), ["a.md"])
        self.assertIn("body ra", self._texts(idx))
        self.assertNotIn("body rb", self._texts(idx))

    def test_directory_classification_error_overwrites_nothing(self):
        """Was test_directory_classification_error_does_not_bypass_the_collision_check. A folder whose type
        check fails is handled as rglob handles it (skipped on 3.14, raised on 3.9); either way rb/sub/a.md
        never overwrites ra/sub/a.md."""
        a, b = self.tmp / "ra", self.tmp / "rb"
        for r in (a, b):
            (r / "sub").mkdir(parents=True)
            (r / "sub" / "a.md").write_text("# T\n\nbody " + r.name + "\n")
        real, fault = os.DirEntry.is_dir, [str(b / "sub")]

        def is_dir(entry, *args, **kwargs):
            if fault and entry.path == fault[0]:
                raise OSError(5, "injected: transient I/O error", fault.pop())
            return real(entry, *args, **kwargs)

        idx = self.tmp / "cls.sqlite"
        with mock.patch.object(os.DirEntry, "is_dir", is_dir):
            try:
                rl.build_index(str(idx), [str(a), str(b)], self.cfg, log=lambda *_: None)
            except (rl.ConfigError, OSError):
                return
        self.assertIn("body ra", self._texts(idx))
        self.assertNotIn("body rb", self._texts(idx))

    def test_directory_symlink_is_not_followed(self):
        """The walk does not follow folder links, as rglob did not, so a linked archive contributes
        nothing to the index."""
        archive = self.tmp / "archive"
        archive.mkdir()
        (archive / "old.md").write_text("# Old\n\nwithdrawn text\n")
        os.symlink(str(archive), str(self.docs / "linked"))
        self.build()
        self.assertNotIn("linked/old.md", self._sources(self.idx))

    def test_no_linked_folder_is_followed_but_a_linked_file_is_read(self):
        """The class rule for links: a link to a folder (anywhere, including one back to an ancestor, which
        would otherwise loop) contributes nothing; a link to a file is read as before."""
        archive = self.tmp / "archive"
        archive.mkdir()
        (archive / "old.md").write_text("# Old\n\nwithdrawn text\n")
        (self.docs / "deep" / "er").mkdir(parents=True)
        os.symlink(str(archive), str(self.docs / "deep" / "er" / "linked"))
        os.symlink(str(self.docs), str(self.docs / "deep" / "loop"))
        os.symlink(str(archive / "old.md"), str(self.docs / "kept.md"))
        found = [rel for _path, rel in rl.iter_files(self.docs, self.cfg)]
        self.assertIn("kept.md", found)
        self.assertFalse([f for f in found if f.startswith("deep/")], found)
        self.build()
        sources = self._sources(self.idx)
        self.assertIn("kept.md", sources)
        self.assertFalse([f for f in sources if "linked" in f or "loop" in f], sources)

    def test_unclassifiable_entry_is_handled_as_rglob_does(self):
        """Was test_any_entry_the_walk_could_not_classify_stops_it. iter_files lists what the base's
        rglob lists under the same fault, and raises where it raises."""
        sub = self.docs / "sub"
        sub.mkdir()
        (sub / "inside.md").write_text("# In\n\nbody\n")
        real = os.DirEntry.is_dir

        def listing(fn):
            fault = [str(sub)]

            def is_dir(entry, *args, **kwargs):
                if fault and entry.path == fault[0]:
                    raise OSError(5, "injected: transient I/O error", fault.pop())
                return real(entry, *args, **kwargs)

            with mock.patch.object(os.DirEntry, "is_dir", is_dir):
                try:
                    return fn()
                except OSError as e:
                    return type(e)

        base = listing(lambda: [p.relative_to(self.docs).as_posix()
                                for p in sorted(self.docs.rglob("*")) if p.is_file()])
        now = listing(lambda: [rel for _path, rel in rl.iter_files(self.docs, self.cfg)])
        if isinstance(base, list):
            self.assertIsInstance(now, list, now)
            self.assertEqual("sub/inside.md" in now, "sub/inside.md" in base)
        else:
            self.assertIs(now, base)

    def test_unreadable_subfolder_at_depth_2_is_skipped_as_at_base(self):
        """Was test_unreadable_subfolder_at_depth_2_stops_the_build: at the base rglob skipped a folder it
        could not list, and the build went on; with --prune its documents leave the index."""
        deep = self.docs / "a" / "b"
        deep.mkdir(parents=True)
        (deep / "deep.md").write_text("# Deep\n\nbody\n")
        self.build()
        self.assertIn("a/b/deep.md", self._sources(self.idx))
        self._unreadable(deep)
        self.build(prune=True)
        self.assertNotIn("a/b/deep.md", self._sources(self.idx))

    def test_file_vanishing_between_listing_and_reading_stops_the_build(self):
        gone = self.docs / "vanishing.md"
        gone.write_text("# Gone\n\nbody\n")
        self.build()
        before = self._sources(self.idx)
        real = rl.iter_files

        def vanishing(root, cfg):
            for path, rel in real(root, cfg):
                yield path, rel
                if path == gone:
                    gone.unlink()  # listed, then removed before it is read

        with mock.patch.object(rl, "iter_files", vanishing), self.assertRaises(OSError) as cm:
            self.build(prune=True)
        self.assertIn(str(gone), str(cm.exception))
        self.assertEqual(self._sources(self.idx), before)

    def test_broken_symlink_in_a_root_is_skipped_as_at_base(self):
        """Was test_broken_symlink_in_a_root_stops_the_build: the base skipped a dangling link."""
        link = self.docs / "dangling.md"
        os.symlink(str(self.tmp / "missing.md"), str(link))
        self.build()
        self.assertNotIn("dangling.md", self._sources(self.idx))

    def test_cli_index_skips_an_unreadable_folder_as_at_base(self):
        """Was test_cli_index_reports_an_unreadable_folder_as_exit_2: the base indexed the rest, exit 0."""
        deep = self.docs / "a" / "b"
        deep.mkdir(parents=True)
        (deep / "deep.md").write_text("# Deep\n\nbody\n")
        self._unreadable(deep)
        code, out, err = run_cli("index", "--index", self.idx, "--path", str(self.docs), "--prune")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("a/b/deep.md", self._sources(self.idx))

class ChunkingTests(unittest.TestCase):
    CH = dict(rl.DEFAULT_CHUNKING)

    def test_ids_stable_under_whitespace_and_reformat(self):
        a = rl.chunk_id_for("Raw extracts are kept\nfor 30 days.")
        b = rl.chunk_id_for("  Raw   extracts are kept for 30 days.  ")
        self.assertEqual(a, b)
        self.assertNotEqual(a, rl.chunk_id_for("Raw extracts are kept for 31 days."))
        self.assertEqual(len(a), rl.ID_LEN)

    def test_markdown_heading_path_and_fence(self):
        text = (EXAMPLE / "runbooks" / "rotate-credentials.md").read_text(encoding="utf-8")
        chunks = rl.chunk_markdown(text, self.CH)
        heads = [c["heading"] for c in chunks]
        self.assertEqual(heads, ["Rotate a service credential > When", "Rotate a service credential > Steps"])
        self.assertIn("# Step 2 helper", chunks[1]["text"])          # fenced '#' is not a heading
        self.assertTrue(chunks[1]["text"].startswith("Rotate a service credential > Steps"))

    def test_markdown_nested_heading_pops(self):
        text = "# A\n\none\n\n## B\n\ntwo\n\n# C\n\nthree\n"
        self.assertEqual([c["heading"] for c in rl.chunk_markdown(text, self.CH)], ["A", "A > B", "C"])

    def test_overlap_between_windows(self):
        paras = "\n\n".join(f"Paragraph {i} " + "word " * 30 for i in range(10))
        ch = dict(self.CH, max_chars=400, overlap_chars=200)
        chunks = rl.chunk_text(paras, ch)
        self.assertGreater(len(chunks), 2)
        for c in chunks:
            self.assertLessEqual(len(c["text"]), 400)
        for prev, nxt in zip(chunks, chunks[1:]):              # last paragraph of one opens the next
            self.assertTrue(nxt["text"].split("\n\n")[0] in prev["text"])

    def test_oversized_block_splits_by_words(self):
        ch = dict(self.CH, max_chars=100, overlap_chars=20)
        chunks = rl.chunk_text(" ".join(f"w{i}" for i in range(200)), ch)
        self.assertTrue(all(len(c["text"]) <= 100 for c in chunks))
        joined = " ".join(c["text"] for c in chunks).split()
        self.assertIn("w199", joined)

    def test_csv_rows(self):
        text = (EXAMPLE / "glossary.csv").read_text(encoding="utf-8")
        chunks = rl.chunk_csv(text, self.CH, "glossary")
        self.assertEqual(len(chunks), 3)
        self.assertIn("term: data-owner", chunks[0]["text"])
        self.assertEqual(chunks[0]["extra"]["row"], 1)
        two = rl.chunk_csv(text, dict(self.CH, csv_rows_per_chunk=2), "glossary")
        self.assertEqual(len(two), 2)

    def test_code_mode_splits_top_level(self):
        code = "import os\n\n\ndef a():\n    return 1\n\n\nclass B:\n    def m(self):\n        pass\n"
        chunks = rl.chunk_code(code, dict(self.CH, code_max_lines=5))
        self.assertTrue(any(c["heading"].startswith("def a") for c in chunks))
        self.assertTrue(any(c["heading"].startswith("class B") for c in chunks))
        long = "\n".join(f"x{i} = {i}" for i in range(50))
        win = rl.chunk_code(long, dict(self.CH, code_max_lines=20, code_overlap_lines=5))
        self.assertEqual(win[1]["start_line"], 16)

    def test_bad_overlap_config(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c.json"
            p.write_text(json.dumps({"chunking": {"max_chars": 100, "overlap_chars": 100}}))
            with self.assertRaises(rl.ConfigError):
                rl.load_config(str(p))


class IndexTests(Base):
    def test_index_query_and_reindex(self):
        s = self.build()
        self.assertEqual(s["files_indexed"], 3)
        self.assertEqual(s["vectors_written"], s["chunks_added"])
        s2 = self.build()
        self.assertEqual((s2["files_indexed"], s2["files_unchanged"], s2["chunks_added"]), (0, 3, 0))
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        top = rl.retrieve(con, "how long are raw extracts kept", k=3)[0]
        self.assertIn("Retention", top["heading"])
        self.assertEqual(top["source"], "policies/data-handling.md")

    def test_changed_file_replaces_chunks_and_ids_survive(self):
        self.build()
        con = rl.open_index(self.idx)
        before = {r[0] for r in con.execute("SELECT chunk_id FROM chunks")}
        con.close()
        p = self.docs / "policies" / "data-handling.md"
        p.write_text(p.read_text(encoding="utf-8").replace("30 days", "45 days"), encoding="utf-8")
        s = self.build()
        self.assertEqual((s["files_indexed"], s["chunks_added"], s["chunks_removed"]), (1, 1, 1))
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        after = {r[0] for r in con.execute("SELECT chunk_id FROM chunks")}
        self.assertEqual(len(before & after), len(before) - 1)   # untouched sections keep their ids
        self.assertTrue(all(ok for ok, _ in rl.verify(con)))

    def test_prune_removes_deleted_files(self):
        self.build()
        (self.docs / "glossary.csv").unlink()
        s = self.build(prune=True)
        self.assertEqual(s["files_removed"], 1)
        self.assertEqual(s["chunks_removed"], 3)

    def test_duplicate_content_one_chunk_two_refs(self):
        (self.docs / "copy.md").write_text((self.docs / "runbooks" / "rotate-credentials.md").read_text(encoding="utf-8"),
                                           encoding="utf-8")
        self.build()
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        r = rl.retrieve(con, "rotate every 90 days", k=1, mode="lexical")[0]
        self.assertEqual(len(r["also_in"]), 1)
        self.assertTrue(all(ok for ok, _ in rl.verify(con)))

    def test_bm25_hand_computed(self):
        cfg = dict(self.cfg, embedder=None, include=["*.txt"], tags=[])
        d = self.tmp / "tiny"
        d.mkdir()
        (d / "a.txt").write_text("apple banana", encoding="utf-8")
        (d / "b.txt").write_text("apple apple cherry durian", encoding="utf-8")
        rl.build_index(self.idx, [str(d)], cfg, log=lambda *_: None)
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        scores = dict(rl.bm25_scores(con, "banana"))
        # N=2, df=1 -> idf = ln(1 + 1.5/1.5) = ln 2; doc a: tf=1, dl=2, avgdl=3
        k1, b = 1.2, 0.75
        expect = math.log(2) * (1 * (k1 + 1)) / (1 + k1 * (1 - b + b * 2 / 3))
        self.assertAlmostEqual(scores[rl.chunk_id_for("apple banana")], expect, places=9)
        self.assertEqual(len(scores), 1)

    def test_lexical_engines_agree_on_top_hit(self):
        self.build()
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        q = "restricted data export ticket"
        a = rl.retrieve(con, q, k=1, mode="lexical", engine="bm25")[0]["chunk_id"]
        if rl.has_fts(con):
            b = rl.retrieve(con, q, k=1, mode="lexical", engine="fts5")[0]["chunk_id"]
            self.assertEqual(a, b)
        else:
            with self.assertRaises(rl.ConfigError):
                rl.retrieve(con, q, k=1, mode="lexical", engine="fts5")

    def test_filters_and_glob(self):
        self.build()
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        res = rl.retrieve(con, "data", k=10, mode="lexical", filters={"domain": "policy"})
        self.assertTrue(res and all(r["source"].startswith("policies/") for r in res))
        res = rl.retrieve(con, "credential", k=10, filters={"source": "runbooks/*"})
        self.assertTrue(res and all(r["source"].startswith("runbooks/") for r in res))
        self.assertEqual(rl.retrieve(con, "credential", k=10, filters={"domain": "nope"}), [])

    def test_rrf_comes_from_llmkit(self):
        import llmkit.embed
        import llmkit.retrieval
        self.assertFalse(hasattr(rl, "rrf"))
        self.assertIs(rl.rrf_scores, llmkit.retrieval.rrf_scores)
        self.assertIs(rl.HashingEmbedder, llmkit.embed.HashingEmbedder)

    def test_hybrid_ranking_is_llmkit_rrf(self):
        self.build()
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        seen = []

        def spy(*lists, **kw):
            out = llmkit_rrf(*lists, **kw)
            seen.append((lists, kw, out))
            return out

        llmkit_rrf = rl.rrf_scores
        with mock.patch.object(rl, "rrf_scores", spy):
            hits = rl.retrieve(con, "smoke probe consumer check", k=3, mode="hybrid")
        self.assertEqual(len(seen), 1)
        lists, kw, fused = seen[0]
        self.assertEqual(len(lists), 2)
        self.assertEqual(kw["k"], 60)
        self.assertEqual([h["chunk_id"] for h in hits], [item[0] for item, _ in fused[:3]])
        for hit, (_, score) in zip(hits, fused):
            self.assertAlmostEqual(hit["score"], float(score), places=5)

    def test_rrf_ties_break_by_rank_not_chunk_id(self):
        fused = [(item[0], float(s)) for item, s in
                 rl.rrf_scores([("zz", 1.0)], [("aa", 1.0)], key=lambda p: p[0])]
        self.assertEqual([c for c, _ in fused], ["zz", "aa"])
        fused = rl.rrf_scores([("a", 9), ("b", 8), ("b", 7)], [("b", 1.0), ("c", 0.5)],
                              k=60, key=lambda p: p[0])
        self.assertEqual(fused[0][0][0], "b")
        self.assertAlmostEqual(float(fused[0][1]), 1 / 62 + 1 / 61)

    def test_hashing_embedder_dim_floor_stays_a_config_error(self):
        with self.assertRaises(rl.ConfigError):
            rl.make_embedder({"type": "hashing", "dim": 4})
        self.assertEqual(rl.make_embedder({"type": "hashing", "dim": 8}).dim, 8)

    def test_vector_and_hybrid_modes(self):
        self.build()
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        v = rl.retrieve(con, "smoke probe consumer check", k=3, mode="vector")
        self.assertTrue(v and v[0]["vector_rank"] == 1)
        h = rl.retrieve(con, "smoke probe consumer check", k=3, mode="hybrid")
        self.assertIsNotNone(h[0]["lexical_rank"])
        cfg = dict(self.cfg, embedder=None)
        self.build(cfg)                                     # embedder removed -> vectors dropped
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM vectors").fetchone()[0], 0)
        with self.assertRaises(rl.ConfigError):
            rl.retrieve(con, "x", mode="vector")

    def test_vector_pack_roundtrip(self):
        v = rl.unit([3.0, 4.0])
        self.assertEqual([round(x, 6) for x in rl.unpack_vec(rl.pack_vec(v))], [0.6, 0.8])


class VerifyTests(Base):
    def test_clean_then_tampered(self):
        self.build()
        code, out, _ = run_cli("verify", "--index", self.idx, "--path", str(self.docs),
                               "--config", str(HERE / "rag-lite.example.json"))
        self.assertEqual(code, 0, out)
        con = sqlite3.connect(self.idx)
        cid = con.execute("SELECT chunk_id FROM chunks LIMIT 1").fetchone()[0]
        con.execute("UPDATE chunks SET text = text || ' tampered' WHERE chunk_id=?", (cid,))
        con.commit()
        con.close()
        code, out, _ = run_cli("verify", "--index", self.idx)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  chunk ids match content hash", out)

    def test_stale_source_detected(self):
        self.build()
        (self.docs / "glossary.csv").write_text("term,definition\nx,y\n", encoding="utf-8")
        code, out, _ = run_cli("verify", "--index", self.idx, "--path", str(self.docs),
                               "--config", str(HERE / "rag-lite.example.json"))
        self.assertEqual(code, 1)
        self.assertIn("stale: glossary.csv changed", out)

    def test_missing_index_is_exit_2(self):
        code, _, err = run_cli("verify", "--index", str(self.tmp / "nope.sqlite"))
        self.assertEqual(code, 2)
        self.assertIn("index not found", err)


class AnswerTests(Base):
    def setUp(self):
        super().setUp()
        self.build()
        self.con = rl.open_index(self.idx)

    def tearDown(self):
        self.con.close()
        super().tearDown()

    def test_cited_answer_passes_and_prompt_carries_ids(self):
        def reply(req):
            ids = [l[1:1 + rl.ID_LEN] for l in req.messages[0]["content"].splitlines() if l.startswith("[")]
            return f"Raw extracts are kept for 30 days [{ids[0]}]."
        client = FakeClient(reply)
        res = rl.answer(self.con, "how long are raw extracts kept", client, k=3)
        self.assertTrue(res["ok"], res)
        req = client.requests[0]
        self.assertIn("square brackets", req.system)
        self.assertEqual(req.model, "claude-sonnet-5-5")
        self.assertIn("Question: how long are raw extracts kept", req.messages[0]["content"])

    def test_no_citation_fails(self):
        res = rl.answer(self.con, "how long are raw extracts kept", FakeClient("Thirty days."))
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "no citations")

    def test_unretrieved_citation_fails(self):
        res = rl.answer(self.con, "how long are raw extracts kept", FakeClient("Thirty days [deadbeefdeadbeef]."), k=2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["unknown_citations"], ["deadbeefdeadbeef"])

    def test_citation_parser(self):
        chk = rl.check_citations("A [aaaaaaaaaaaaaaaa, bbbbbbbbbbbbbbbb]. B [aaaaaaaaaaaaaaaa]. [note]", ["aaaaaaaaaaaaaaaa"])
        self.assertEqual(chk["citations"], ["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"])
        self.assertEqual(chk["unknown_citations"], ["bbbbbbbbbbbbbbbb"])

    def test_cli_answer_with_python_factory(self):
        fac = self.tmp / "fake_factory.py"
        fac.write_text(
            "class C:\n"
            "    def __init__(self, cfg): self.cfg = cfg\n"
            "    def call(self, req):\n"
            "        line = [l for l in req.messages[0]['content'].splitlines() if l.startswith('[')][0]\n"
            "        return {'text': self.cfg['prefix'] + ' ' + line[:18] + '.'}\n"
            "def factory(cfg):\n    return C(cfg)\n", encoding="utf-8")
        cc = self.tmp / "client.json"
        cc.write_text(json.dumps({"python": "fake_factory.py:factory", "prefix": "Answer", "model": "claude-haiku-5-5"}))
        code, out, _ = run_cli("answer", "--index", self.idx, "--q", "rotate credential", "--client-config", str(cc), "--json")
        self.assertEqual(code, 0, out)
        self.assertTrue(json.loads(out)["ok"])
        cc.write_text(json.dumps({"python": "fake_factory.py:factory", "prefix": "[0000000000000000]"}))
        code, out, _ = run_cli("answer", "--index", self.idx, "--q", "rotate credential", "--client-config", str(cc))
        self.assertEqual(code, 1)
        self.assertIn("FAIL: cited ids that were not retrieved", out)

    def test_bad_client_config_exit_2(self):
        cc = self.tmp / "client.json"
        cc.write_text("{not json")
        code, _, _ = run_cli("answer", "--index", self.idx, "--q", "x", "--client-config", str(cc))
        self.assertEqual(code, 2)


class EvalTests(Base):
    def test_example_labels_and_thresholds(self):
        self.build()
        labels = str(HERE / "example" / "labels.jsonl")
        code, out, _ = run_cli("eval-retrieval", "--index", self.idx, "--labels", labels, "-k", "3", "--json")
        self.assertEqual(code, 0, out)
        rep = json.loads(out)
        self.assertEqual(rep["queries"], 5)
        self.assertEqual(rep["unknown_label_ids"], [])
        self.assertEqual(rep["recall_at_k"], 1.0)
        code, out, _ = run_cli("eval-retrieval", "--index", self.idx, "--labels", labels, "-k", "3", "--min-mrr", "0.99")
        self.assertEqual(code, 1)

    def test_metric_math_and_stale_labels(self):
        self.build()
        con = rl.open_index(self.idx)
        self.addCleanup(con.close)
        top = rl.retrieve(con, "raw extracts kept", k=5)
        labels = [{"query": "raw extracts kept", "relevant": [top[1]["chunk_id"], "ffffffffffffffff"]}]
        rep = rl.eval_retrieval(con, labels, k=5)
        self.assertEqual(rep["recall_at_k"], 0.5)
        self.assertEqual(rep["mrr"], 0.5)
        self.assertEqual(rep["unknown_label_ids"], ["ffffffffffffffff"])

    def test_bad_labels_exit_2(self):
        self.build()
        p = self.tmp / "l.json"
        p.write_text(json.dumps([{"query": "x"}]))
        code, _, _ = run_cli("eval-retrieval", "--index", self.idx, "--labels", str(p))
        self.assertEqual(code, 2)


class _Handler(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.calls.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        vec = lambda i: [float(i + 1), 1.0, 0.0]  # noqa: E731
        if self.path.split("?")[0].endswith("/embeddings"):
            out = {"data": [{"index": i, "embedding": vec(i)} for i in reversed(range(len(body["input"])))]}
        elif self.path == "/api/embed":
            out = {"embeddings": [vec(i) for i in range(len(body["input"]))]}
        elif self.path.endswith(":predict"):
            out = {"predictions": [{"embeddings": {"values": vec(i)}} for i in range(len(body["instances"]))]}
        elif self.path.endswith("/invoke"):
            out = {"embeddings": [vec(i) for i in range(len(body["texts"]))]} if "texts" in body else {"embedding": vec(0)}
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        os.environ["RAG_LITE_TEST_KEY"] = "test-key-value"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        _Handler.calls.clear()

    def adapter(self, vendor):
        return load(HERE / vendor / "embed_adapter.py", "t_" + vendor.replace("-", "_"))

    def test_openai_compatible_orders_by_index(self):
        m = self.adapter("openai-compatible")
        v = m.embed(["a", "b"], {"base_url": self.base + "/v1", "model": "m", "api_key_env": "RAG_LITE_TEST_KEY"})
        self.assertEqual(v, [[1.0, 1.0, 0.0], [2.0, 1.0, 0.0]])
        self.assertEqual(_Handler.calls[0]["headers"]["authorization"], "Bearer test-key-value")

    def test_azure_openai(self):
        m = self.adapter("azure-openai")
        v = m.embed(["a"], {"endpoint": self.base, "deployment": "emb", "api_key_env": "RAG_LITE_TEST_KEY"})
        self.assertEqual(len(v), 1)
        self.assertTrue(_Handler.calls[0]["path"].startswith("/openai/deployments/emb/embeddings?api-version="))
        self.assertEqual(_Handler.calls[0]["headers"]["api-key"], "test-key-value")

    def test_ollama(self):
        m = self.adapter("ollama")
        self.assertEqual(len(m.embed(["a", "b", "c"], {"base_url": self.base, "model": "m", "batch_size": 2})), 3)
        self.assertEqual(len(_Handler.calls), 2)

    def test_vertex(self):
        m = self.adapter("vertex")
        v = m.embed(["a", "b"], {"project": "p", "region": "r1", "model": "m", "token_env": "RAG_LITE_TEST_KEY",
                                 "endpoint": self.base})
        self.assertEqual(len(v), 2)
        self.assertEqual(_Handler.calls[0]["path"], "/v1/projects/p/locations/r1/publishers/google/models/m:predict")

    def test_bedrock_titan_and_cohere(self):
        m = self.adapter("bedrock")
        cfg = {"region": "r1", "model_id": "vendor.model-v1:0", "token_env": "RAG_LITE_TEST_KEY", "endpoint": self.base}
        self.assertEqual(len(m.embed(["a", "b"], cfg)), 2)                     # titan: one call per text
        self.assertEqual(len(_Handler.calls), 2)
        self.assertEqual(_Handler.calls[0]["path"], "/model/vendor.model-v1%3A0/invoke")
        self.assertEqual(len(m.embed(["a", "b"], dict(cfg, format="cohere"))), 2)
        argv = m.Embedder(dict(cfg, transport="cli")).cli_argv("b.json", "o.json")
        self.assertEqual(argv[:3], ["aws", "bedrock-runtime", "invoke-model"])

    def test_missing_secret_and_plain_http_refused(self):
        m = self.adapter("openai-compatible")
        with self.assertRaises(RuntimeError) as cm:
            m.embed(["a"], {"base_url": self.base, "model": "m", "api_key_env": "RAG_LITE_UNSET_VAR_XYZ"})
        self.assertIn("RAG_LITE_UNSET_VAR_XYZ", str(cm.exception))
        with self.assertRaises(RuntimeError):
            m.embed(["a"], {"base_url": "http://example.com/v1", "model": "m"})

    def test_vendor_embedder_through_index(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "d").mkdir()
            (tmp / "d" / "a.md").write_text("# T\n\nhello world\n", encoding="utf-8")
            cfg = rl.load_config(None)
            cfg["embedder"] = {"vendor": "ollama", "base_url": self.base, "model": "m"}
            s = rl.build_index(str(tmp / "i.sqlite"), [str(tmp / "d")], cfg, log=lambda *_: None)
            self.assertEqual(s["vectors_written"], 1)
            con = rl.open_index(str(tmp / "i.sqlite"))
            self.assertEqual(rl.get_meta(con, "embed_dim"), "3")
            con.close()
            with self.assertRaises(rl.ConfigError):
                rl.make_embedder({"vendor": "../evil"})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ExportTests(Base):
    def test_pgvector(self):
        self.build()
        m = load(HERE / "pgvector" / "export_pgvector.py", "t_pg")
        out = self.tmp / "pg"
        res = m.export(self.idx, str(out))
        self.assertEqual(res["dim"], 256)
        ddl = (out / "schema.sql").read_text(encoding="utf-8")
        self.assertIn("embedding  vector(256)", ddl)
        self.assertIn("hnsw (embedding vector_cosine_ops)", ddl)
        lines = (out / "chunks.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), res["rows"])
        self.assertTrue(all(len(l.split("\t")) == 9 for l in lines))
        self.assertIn("\\copy public.rag_chunks", (out / "load.sql").read_text(encoding="utf-8"))
        self.assertEqual(m.copy_escape("a\tb\nc\\"), "a\\tb\\nc\\\\")
        with self.assertRaises(rl.ConfigError):
            m.export(self.idx, str(out), table="x; drop table y")

    def test_opensearch(self):
        self.build()
        m = load(HERE / "opensearch" / "export_opensearch.py", "t_os")
        out = self.tmp / "os"
        res = m.export(self.idx, str(out), "rag-chunks")
        mp = json.loads((out / "mapping.json").read_text(encoding="utf-8"))
        self.assertEqual(mp["mappings"]["properties"]["embedding"]["dimension"], 256)
        lines = (out / "bulk.ndjson").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2 * res["docs"])
        action, doc = json.loads(lines[0]), json.loads(lines[1])
        self.assertEqual(action["index"]["_id"], doc["chunk_id"])


class ConnectionClosedTests(Base):
    """A connection opened on an error path is closed, with the same exception as before."""

    def leaks(self, fn, exc=None):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            if exc is None:
                fn()
            else:
                try:
                    fn()
                except exc:
                    pass
                else:
                    self.fail(f"{exc.__name__} not raised")
            gc.collect()
        return [str(w.message) for w in caught if issubclass(w.category, ResourceWarning)
                and "unclosed database" in str(w.message)]

    def not_an_index(self):
        f = self.tmp / "labels.jsonl"
        f.write_text('{"query": "x"}\n', encoding="utf-8")
        return f

    def test_exporters_close_the_connection_when_reading_metadata_fails(self):
        bad = self.not_an_index()
        for name, rel in (("t_pg", "pgvector/export_pgvector.py"), ("t_os", "opensearch/export_opensearch.py")):
            m = load(HERE / rel, name)
            with self.subTest(exporter=name):
                self.assertEqual(self.leaks(lambda: m.export(str(bad), str(self.tmp / name)),
                                            sqlite3.DatabaseError), [])

    def test_exporters_close_the_connection_on_success(self):
        self.build()
        for name, rel in (("t_pg", "pgvector/export_pgvector.py"), ("t_os", "opensearch/export_opensearch.py")):
            m = load(HERE / rel, name)
            with self.subTest(exporter=name):
                self.assertEqual(self.leaks(lambda: m.export(self.idx, str(self.tmp / name))), [])

    def test_build_index_closes_the_connection_on_a_bad_embedder_config(self):
        cfg = dict(self.cfg, embedder={"type": "hashing", "dim": 4})
        self.assertEqual(self.leaks(lambda: rl.build_index(":memory:", [str(self.docs)], cfg,
                                                           log=lambda *_: None), rl.ConfigError), [])

    def test_open_index_closes_the_connection_when_schema_setup_fails(self):
        bad = self.not_an_index()
        self.assertEqual(self.leaks(lambda: rl.open_index(bad, create=True), sqlite3.DatabaseError), [])


class CliTests(Base):
    def test_index_and_query_cli(self):
        code, out, _ = run_cli("index", "--index", self.idx, "--path", str(self.docs),
                               "--config", str(HERE / "rag-lite.example.json"))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["files_indexed"], 3)
        code, out, _ = run_cli("query", "--index", self.idx, "--q", "who assigns the classification label",
                               "--filter", "domain=policy", "--json")
        self.assertEqual(code, 0)
        self.assertIn("Classification", json.loads(out)[0]["heading"])
        code, _, err = run_cli("query", "--index", self.idx, "--q", "x", "--filter", "novalue")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
