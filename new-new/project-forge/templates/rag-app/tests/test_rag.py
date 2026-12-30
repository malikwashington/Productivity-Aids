"""Retrieval tests for {{name}}: redact -> index -> query, offline, in a temp folder.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def scandir_patches(fake):
    """Patches that make every directory listing go through fake, on every supported Python: os.walk looks
    up os.scandir when it runs, but Python 3.9's pathlib bound its own reference at import."""
    patches = [mock.patch.object(os, "scandir", fake)]
    accessor = getattr(pathlib, "_NormalAccessor", None)
    if accessor is not None and hasattr(accessor, "scandir"):
        patches.append(mock.patch.object(accessor, "scandir", staticmethod(fake)))
    return patches


def run(*argv):
    p = subprocess.run([sys.executable, *map(str, argv)], cwd=str(ROOT), capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


class Rag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        rc, out, err = run("scripts/build_index.py", "--out", cls.out)
        assert rc == 0, out + err
        cls.index = cls.out / "rag.sqlite"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def query(self, q):
        rc, out, err = run("tools/rag-lite/rag_lite.py", "query", "--index", self.index, "--q", q, "-k", "3", "--json")
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def test_contact_details_never_reach_the_index(self):
        with closing(sqlite3.connect(str(self.index))) as con:
            text = " ".join(str(v) for row in con.execute("SELECT * FROM chunks") for v in row)
        self.assertNotIn("records-desk@example.com", text)
        self.assertNotIn("555 0100", text)

    def test_retention_question_finds_the_retention_document(self):
        hits = self.query("how long are request records retained")
        top = hits["results"][0] if isinstance(hits, dict) else hits[0]
        self.assertIn("retention", json.dumps(top))

    def test_index_integrity(self):
        rc, out, err = run("tools/rag-lite/rag_lite.py", "verify", "--index", self.index)
        self.assertEqual(rc, 0, out + err)


class Rebuild(unittest.TestCase):
    """Rebuilds run against a private copy of the project, so the shared fixture above stays intact.

    One published build is made per class and copied into each test that needs a previous state, which
    keeps this class well inside the forge demo's per-recipe time budget. Standard output is captured
    for every test, so the script's in-process success line does not reach the test log.
    """

    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.TemporaryDirectory()
        cls.base_out = Path(cls.base.name) / "out"
        rc, out, err = run("scripts/build_index.py", "--out", cls.base_out)
        assert rc == 0, out + err

    @classmethod
    def tearDownClass(cls):
        cls.base.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name) / "proj"
        shutil.copytree(ROOT, self.proj, ignore=shutil.ignore_patterns("out", ".git", "__pycache__"))
        self.out = Path(self.tmp.name) / "out"
        self._stdout = contextlib.redirect_stdout(io.StringIO())
        self._stdout.__enter__()

    def tearDown(self):
        self._stdout.__exit__(None, None, None)
        self.tmp.cleanup()

    def build(self):
        p = subprocess.run([sys.executable, "scripts/build_index.py", "--out", str(self.out)],
                           cwd=str(self.proj), capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def test_withdrawn_document_not_retrievable(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertTrue((self.out / "corpus" / "retention.md").exists())
        (self.proj / "docs/source/retention.md").rename(Path(self.tmp.name) / "retention.md")
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("2 document(s)", out)
        self.assertFalse((self.out / "corpus" / "retention.md").exists())
        p = subprocess.run([sys.executable, "tools/rag-lite/rag_lite.py", "query", "--index", str(self.out / "rag.sqlite"),
                            "--q", "how long are request records retained", "-k", "3", "--json"],
                           cwd=str(self.proj), capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("retention.md", p.stdout)

    def test_failed_rebuild_keeps_old_index(self):
        """Guard, not a reproduction: this passed on master too, because an invalid redact.json stops the
        rebuild before anything is indexed. It keeps the brief's exit 1 and a clean out/ after a failed build."""
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        idx = self.out / "rag.sqlite"
        before = hashlib.sha256(idx.read_bytes()).hexdigest()
        corpus_before = sorted(p.name for p in (self.out / "corpus").iterdir())
        (self.proj / "tools/redact/redact.json").write_text("{not json")
        rc, out, err = self.build()
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), before)
        self.assertEqual(sorted(p.name for p in (self.out / "corpus").iterdir()), corpus_before)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_source_inside_out_but_beside_the_corpus_builds_and_is_untouched(self):
        """Adversary F1 at 1c2804d: with --source at out/.corpus-old, a rebuild deleted the originals. The
        set-aside folder is now named for its run, so a source beside out/corpus is never touched, and it
        builds as it did at the base (it was refused with exit 2 for a while; that refusal is undone)."""
        keep = self.out / ".corpus-old"
        keep.mkdir(parents=True)
        (keep / "a.md").write_text("original\n")
        for _ in range(2):  # the second run sets the first run's corpus aside and deletes it
            p = subprocess.run([sys.executable, "scripts/build_index.py", "--source", str(keep), "--out", str(self.out)],
                               cwd=str(self.proj), capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((keep / "a.md").read_text(), "original\n")
        self.assertTrue((self.out / "corpus" / "a.md").exists())

    def test_out_dot_with_the_default_source_builds(self):
        """--out . puts the corpus at ./corpus, beside docs/source: the base built it, and so does this."""
        for _ in range(2):
            p = subprocess.run([sys.executable, "scripts/build_index.py", "--out", "."],
                               cwd=str(self.proj), capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue((self.proj / "corpus" / "retention.md").exists())
        self.assertTrue((self.proj / "docs/source/retention.md").exists())

    def test_source_given_in_another_letter_case_is_refused_and_untouched(self):
        """Adversary F1 at 1152f21: on a case-insensitive filesystem, --source docs/corpus/raw spelled
        Docs/corpus/raw slipped past the containment check, and the publish step deleted the originals.
        The base copied redacted files and never deleted the source folder."""
        raw = self.proj / "docs/corpus/raw"
        raw.mkdir(parents=True)
        (raw / "records.md").write_bytes(b"Contact records-desk@example.com for details.\n")
        alias = self.proj / "Docs/corpus/raw"
        if not alias.exists() or not alias.samefile(raw):
            self.skipTest("needs a case-insensitive filesystem")
        p = subprocess.run([sys.executable, "scripts/build_index.py", "--source", "Docs/corpus/raw", "--out", "docs"],
                           cwd=str(self.proj), capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 2), p.stdout + p.stderr)
        self.assertEqual((raw / "records.md").read_bytes(), b"Contact records-desk@example.com for details.\n")

    @unittest.expectedFailure
    def test_withdrawn_document_not_retrievable_with_a_live_wal(self):
        """Adversary F2 at 1152f21, same at 15a6e0f: only the main database file is copied and replaced, so
        a write-ahead log left beside the published index still holds the previous pages and a fresh query
        returns the withdrawn retention.md."""
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        index = self.out / "rag.sqlite"
        with closing(sqlite3.connect(str(index))) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("VACUUM")
            self.assertGreater(Path(str(index) + "-wal").stat().st_size, 32)
            (self.proj / "docs/source/retention.md").rename(Path(self.tmp.name) / "retention.md")
            rc, out, err = self.build()
            self.assertEqual(rc, 0, out + err)
            p = subprocess.run([sys.executable, "tools/rag-lite/rag_lite.py", "query", "--index", str(index),
                                "--q", "how long are request records retained", "-k", "3", "--json"],
                               cwd=str(self.proj), capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(all(h["source"] != "retention.md" for h in json.loads(p.stdout)), p.stdout)

    @unittest.expectedFailure
    def test_empty_source_with_invalid_redact_config_keeps_old_index(self):
        """Adversary F3 at 1152f21, same at 15a6e0f: the redaction config is only read inside the per-file
        loop, so an empty source folder skips it and an empty index replaces the populated one. Wanted: exit 1
        and the previous index byte for byte."""
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        idx = self.out / "rag.sqlite"
        before = hashlib.sha256(idx.read_bytes()).hexdigest()
        for p in (self.proj / "docs/source").iterdir():
            p.unlink()
        (self.proj / "tools/redact/redact.json").write_text("{invalid")
        rc, out, err = self.build()
        self.assertEqual((rc, hashlib.sha256(idx.read_bytes()).hexdigest()), (1, before), out + err)

    def test_unrelated_dotdir_in_out_survives_a_rebuild(self):
        """Adversary F1 at 1c2804d, second half: the set-aside name was fixed, so any folder there was deleted."""
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        other = self.out / ".corpus-old"
        other.mkdir()
        (other / "x.md").write_text("mine\n")
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual((other / "x.md").read_text(), "mine\n")

    def test_failed_publish_rolls_back_both_outputs(self):
        """Adversary F2 at 1c2804d, on a real disk: installing the staged corpus fails after the old one was
        set aside; both published outputs must be as before. (The F2 proof's fake filesystem now stops at
        the script's first read, before publishing, so this test is the one that exercises the scenario.)"""
        shutil.copytree(str(self.base_out), str(self.out))
        idx, corpus = self.out / "rag.sqlite", self.out.resolve() / "corpus"
        sha = hashlib.sha256(idx.read_bytes()).hexdigest()
        names = sorted(p.name for p in corpus.iterdir())
        bi = self._load_script()
        real = bi.os.rename

        def flaky(a, b):
            if Path(b) == corpus and Path(a).name.startswith(".corpus-") and not Path(a).name.startswith(".corpus-old-"):
                raise PermissionError("cannot install staged corpus")
            return real(a, b)

        err = io.StringIO()
        with mock.patch.object(bi.os, "rename", flaky), contextlib.redirect_stderr(err):
            rc = bi.main(["--out", str(self.out)])
        self.assertEqual(rc, 1)
        self.assertIn("previous outputs are unchanged (verified)", err.getvalue())
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), sha)
        self.assertEqual(sorted(p.name for p in corpus.iterdir()), names)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_published_corpus_is_not_private(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertTrue((self.out / "corpus").stat().st_mode & 0o055 == 0o055)

    @unittest.expectedFailure
    def test_rebuild_does_not_widen_a_private_corpus_document(self):
        """Third pass at a01e308, Task 4 F2, REGRESSION against 15a6e0f. Wanted: a corpus document first
        published under umask 077 (mode 0600) is still not world-readable after a rebuild under umask 022
        while the folder above it is world-traversable. Now: the rebuild publishes it as 0644, so documents the
        owner kept private become readable by other users."""
        self.out.mkdir()
        self.out.chmod(0o755)
        cmd = [sys.executable, "scripts/build_index.py", "--out", str(self.out)]
        doc = self.out / "corpus" / "retention.md"
        p = subprocess.run(cmd, cwd=str(self.proj), capture_output=True, text=True, umask=0o077)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(doc.stat().st_mode & 0o077, 0)
        p = subprocess.run(cmd, cwd=str(self.proj), capture_output=True, text=True, umask=0o022)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertFalse(doc.parent.stat().st_mode & 0o001 and doc.stat().st_mode & 0o004, oct(doc.stat().st_mode))

    def test_out_inside_source_is_refused_too(self):
        """Pins a ruling (fix round 1): the brief only asked not to delete what the script does not own, but
        --source containing --out is refused as well (exit 2), since the build would redact its own output."""
        src = Path(self.tmp.name) / "src"
        shutil.copytree(str(self.proj / "docs/source"), str(src))
        before = sorted(p.name for p in src.iterdir())
        p = subprocess.run([sys.executable, "scripts/build_index.py", "--source", str(src), "--out", str(src / "out")],
                           cwd=str(self.proj), capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("must not contain one another", p.stderr)
        self.assertEqual(sorted(p.name for p in src.iterdir()), before)

    def test_stale_folders_from_a_killed_run_are_left_alone(self):
        """Pins a ruling (fix round 1): the script deletes only folders it made in this run, so staging and
        set-aside folders left by a killed run stay until a person removes them; a rebuild still publishes."""
        shutil.copytree(str(self.base_out), str(self.out))
        stale = [self.out / ".corpus-k1lled9x", self.out / (".corpus-old-" + "0" * 32)]
        for d in stale:
            d.mkdir()
            (d / "left.md").write_text("left by a killed run\n")
        self.assertEqual(self._load_script().main(["--out", str(self.out)]), 0)
        for d in stale:
            self.assertEqual((d / "left.md").read_text(), "left by a killed run\n")
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), sorted(["corpus", "rag.sqlite"] + [d.name for d in stale]))

    @unittest.expectedFailure
    def test_a_later_build_removes_stale_temporary_indexes(self):
        """Open gap (re-review O5, minor, parked): each run names its temporary index `.rag.sqlite.tmp-<id>`,
        and only a run's own file is removed, so one left by a killed run, and the fixed-name
        `.rag.sqlite.tmp` a version before this change left, stay in out/ after a later successful build.
        Wanted: a later successful build leaves no stale temporary index files behind."""
        shutil.copytree(str(self.base_out), str(self.out))
        stale = [self.out / (".rag.sqlite.tmp-" + "0" * 32), self.out / ".rag.sqlite.tmp"]
        for f in stale:
            f.write_bytes(b"left by a killed run\n")
        self.assertEqual(self._load_script().main(["--out", str(self.out)]), 0)
        self.assertEqual(sorted(p.name for p in self.out.iterdir() if p.name.startswith(".rag.sqlite.tmp")), [])

    def test_corpus_stays_private_where_chmod_is_refused(self):
        """Pins the chosen behaviour: where the filesystem refuses chmod, publishing still succeeds and the
        corpus keeps mkdtemp's 0700, because no other mode can be set there. Simulated: chmod on the staging
        folder raises; a real such filesystem is not available on this machine."""
        bi = self._load_script()
        real = bi.os.chmod

        def chmod(path, mode, *a, **kw):
            if Path(path).name.startswith(".corpus-"):
                raise PermissionError("injected: chmod refused")
            return real(path, mode, *a, **kw)

        with mock.patch.object(bi.os, "chmod", chmod):
            self.assertEqual(bi.main(["--out", str(self.out)]), 0)
        self.assertEqual((self.out / "corpus").stat().st_mode & 0o777, 0o700)

    def test_indexing_failure_keeps_the_outputs(self):
        """Review of 1c2804d: no test covered a failing indexer. A broken rag-lite config fails the build and
        leaves the previous corpus and index exactly as they were, with nothing left over in out/."""
        shutil.copytree(str(self.base_out), str(self.out))
        sha = hashlib.sha256((self.out / "rag.sqlite").read_bytes()).hexdigest()
        (self.proj / "tools/rag-lite/rag-lite.json").write_text("{not json")
        rc, out, err = self.build()
        self.assertNotEqual(rc, 0, out + err)
        self.assertIn("indexing failed", err)
        self.assertIn("previous outputs are unchanged (verified)", err)
        self.assertEqual(hashlib.sha256((self.out / "rag.sqlite").read_bytes()).hexdigest(), sha)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    @unittest.expectedFailure
    def test_indexer_bad_input_keeps_exit_2(self):
        """Open gap (review of 1c2804d, deferred): the indexer's exit 2 (bad input) is reported as exit 1, so
        a broken config looks like a plain failure; build() maps every non-zero indexer exit to 1."""
        (self.proj / "tools/rag-lite/rag-lite.json").write_text("{not json")
        rc, out, err = self.build()
        self.assertIn("indexing failed (exit 2)", err)  # the indexer itself said "bad input"
        self.assertEqual(rc, 2, err)

    # --- publish failure handling -------------------------------------------------------------
    def _load_script(self):
        """A fresh copy of this test's own build_index.py, so ROOT is the temp project and not a stale one.

        Its redact and indexing subprocesses run with their output discarded: in-process they would
        otherwise write straight to the test log."""
        spec = importlib.util.spec_from_file_location("build_index_under_test", str(self.proj / "scripts/build_index.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.subprocess = types.SimpleNamespace(call=lambda argv, **kw: subprocess.call(
            argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw))
        return mod

    def _publish_env(self):
        """A published previous build in self.out (a copy of the class's build) and the script, loaded."""
        shutil.copytree(str(self.base_out), str(self.out))
        idx, corpus = self.out / "rag.sqlite", self.out.resolve() / "corpus"
        bi = self._load_script()
        state = (hashlib.sha256(idx.read_bytes()).hexdigest(), sorted(p.name for p in corpus.iterdir()))
        return bi, idx, corpus, state

    @staticmethod
    def _kind(path):
        n = Path(path).name
        if n == "corpus":
            return "corpus"
        if n.startswith(".corpus-old-"):
            return "old"
        if n.startswith(".corpus-"):
            return "stage"
        if n.startswith(".rag.sqlite.tmp-"):  # the temporary index is named for its run
            return "tmp"
        return {"rag.sqlite": "index"}.get(n, "other")

    def _tmp_index(self):
        """The temporary index a run left in out/ (it is named for its run), or None."""
        found = [p for p in self.out.iterdir() if self._kind(p) == "tmp"]
        self.assertLessEqual(len(found), 1, found)
        return found[0] if found else None

    def _run_failing(self, bi, fail_rename=(), fail_replace=None):
        """fail_rename: (source kind, target kind) pairs whose os.rename raises; fail_replace: exception."""
        real_rename, real_replace = bi.os.rename, bi.os.replace

        def rename(a, b):
            if (self._kind(a), self._kind(b)) in fail_rename:
                raise PermissionError(f"injected: {self._kind(a)} -> {self._kind(b)}")
            return real_rename(a, b)

        def replace(a, b):
            if fail_replace is not None:
                raise fail_replace
            return real_replace(a, b)

        err = io.StringIO()
        with mock.patch.object(bi.os, "rename", rename), mock.patch.object(bi.os, "replace", replace), \
                contextlib.redirect_stderr(err):
            rc = bi.main(["--out", str(self.out)])
        return rc, err.getvalue()

    def _assert_unchanged(self, idx, corpus, state, err):
        self.assertIn("previous outputs are unchanged (verified)", err)
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), state[0])
        self.assertEqual(sorted(p.name for p in corpus.iterdir()), state[1])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def _paths(self):
        """The set-aside and staging folders this run left in out/, as the script names them (resolved)."""
        found = {self._kind(p): p for p in self.out.resolve().iterdir()}
        return found.get("old"), found.get("stage")

    def test_failed_index_replace_rolls_back_the_corpus_swap(self):
        bi, idx, corpus, state = self._publish_env()
        rc, err = self._run_failing(bi, fail_replace=PermissionError("injected index replace"))
        self.assertEqual(rc, 1)
        self._assert_unchanged(idx, corpus, state, err)

    def test_interrupt_during_publish_rolls_back(self):
        bi, idx, corpus, state = self._publish_env()
        with self.assertRaises(KeyboardInterrupt):
            self._run_failing(bi, fail_replace=KeyboardInterrupt())
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), state[0])
        self.assertEqual(sorted(p.name for p in corpus.iterdir()), state[1])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_restore_of_old_corpus_failing_keeps_everything(self):
        bi, idx, corpus, state = self._publish_env()
        rc, err = self._run_failing(bi, fail_rename=[("stage", "corpus"), ("old", "corpus")])
        self.assertEqual(rc, 1)
        self.assertNotIn("previous outputs are unchanged", err)
        old, stage = self._paths()
        self.assertEqual(sorted(p.name for p in old.iterdir()), state[1])
        self.assertIn(f"inconsistent: previous corpus at {old}, new build at {stage}, index is old; "
                      "nothing was deleted; re-run after checking", err)
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), state[0])
        self.assertIsNotNone(self._tmp_index())

    def test_undoing_the_corpus_swap_failing_keeps_everything(self):
        bi, idx, corpus, state = self._publish_env()
        rc, err = self._run_failing(bi, fail_rename=[("corpus", "stage")], fail_replace=PermissionError("injected"))
        self.assertEqual(rc, 1)
        self.assertNotIn("previous outputs are unchanged", err)
        old, stage = self._paths()
        self.assertIsNone(stage)
        self.assertEqual(sorted(p.name for p in old.iterdir()), state[1])
        self.assertIn(f"inconsistent: previous corpus at {old}, new build at {corpus}, index is old; "
                      "nothing was deleted; re-run after checking", err)
        self.assertIsNotNone(self._tmp_index())

    def test_working_replace_with_an_unused_rename_fault_publishes(self):
        # the helper's replace stub once called the patched os.replace and recursed
        bi, idx, corpus, state = self._publish_env()
        rc, err = self._run_failing(bi, fail_rename=[("old", "corpus")])
        self.assertEqual(rc, 0, err)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_build_phase_oserror_is_not_reported_as_publishing(self):
        bi, idx, corpus, state = self._publish_env()
        err = io.StringIO()
        with mock.patch.object(bi, "build", side_effect=PermissionError("injected build")), \
                contextlib.redirect_stderr(err):
            rc = bi.main(["--out", str(self.out)])
        self.assertEqual(rc, 1)
        self.assertIn("build failed", err.getvalue())
        self.assertNotIn("publishing failed", err.getvalue())
        self._assert_unchanged(idx, corpus, state, err.getvalue())

    def test_build_phase_interrupt_is_reported_then_reraised(self):
        bi, idx, corpus, state = self._publish_env()
        err = io.StringIO()
        with mock.patch.object(bi, "build", side_effect=KeyboardInterrupt()), contextlib.redirect_stderr(err), \
                self.assertRaises(KeyboardInterrupt):
            bi.main(["--out", str(self.out)])
        self.assertIn("build failed (KeyboardInterrupt)", err.getvalue())
        self._assert_unchanged(idx, corpus, state, err.getvalue())

    # --- interrupts at every step, state read back from the disk ----------------------------------
    ADDED = "added.md"

    def _interrupt_env(self):
        """A published build, then a source change so the next build differs in corpus and index."""
        bi, idx, corpus, state = self._publish_env()
        (self.proj / "docs/source" / self.ADDED).write_text("Visitors sign in at the front desk.\n")
        return bi, idx, corpus, state

    def _run_injected(self, bi, faults):
        """faults: {call number: (when, exception)}, calls counted over os.rename and os.replace together;
        when is "before" (the call raises instead of acting) or "after" (it acts, then raises).
        Returns (exit code or None, exception raised or None, stderr, [(op, source kind, target kind)])."""
        real = {"rename": bi.os.rename, "replace": bi.os.replace}
        calls = []

        def wrap(op):
            def call(a, b):
                calls.append((op, self._kind(a), self._kind(b)))
                when, exc = faults.get(len(calls), (None, None))
                if when == "before":
                    raise exc
                real[op](a, b)
                if when == "after":
                    raise exc
            return call

        err, rc, raised = io.StringIO(), None, None
        with mock.patch.object(bi.os, "rename", wrap("rename")), mock.patch.object(bi.os, "replace", wrap("replace")), \
                contextlib.redirect_stderr(err):
            try:
                rc = bi.main(["--out", str(self.out)])
            except BaseException as e:
                raised = e
        return rc, raised, err.getvalue(), calls

    def _disk(self, state):
        """What out/ holds, by kind: folders as "old"/"new" corpus, the index and tmp index as "old"/"new"."""
        old_names = state[1]
        new_names = sorted(old_names + [self.ADDED])
        seen = {}
        for p in self.out.iterdir():
            kind = self._kind(p)
            if kind in ("corpus", "old", "stage"):
                names = sorted(c.name for c in p.iterdir())
                seen[kind] = "old" if names == old_names else "new" if names == new_names else repr(names)
            else:
                seen[kind] = "old" if hashlib.sha256(p.read_bytes()).hexdigest() == state[0] else "new"
        return seen

    UNCHANGED = {"corpus": "old", "index": "old"}
    PUBLISHED = {"corpus": "new", "index": "new"}
    KI, EXIT = KeyboardInterrupt, SystemExit
    # call 1 set aside the old corpus, 2 install the new build, 3 replace the index; 4 and 5 are the rollback
    # (new build back to staging, old corpus back) after call 3 fails with a PermissionError.
    STEPS = [
        # name, faults, op of the last faulted call, report, disk afterwards, raised
        ("set aside: before", {1: ("before", KI)}, ("rename", "corpus", "old"), "unchanged", UNCHANGED, KI),
        ("set aside: after", {1: ("after", KI)}, ("rename", "corpus", "old"), "unchanged", UNCHANGED, KI),
        ("install: before", {2: ("before", KI)}, ("rename", "stage", "corpus"), "unchanged", UNCHANGED, KI),
        ("install: after", {2: ("after", KI)}, ("rename", "stage", "corpus"), "unchanged", UNCHANGED, KI),
        ("index: before", {3: ("before", KI)}, ("replace", "tmp", "index"), "unchanged", UNCHANGED, KI),
        ("index: after", {3: ("after", KI)}, ("replace", "tmp", "index"), "published", PUBLISHED, KI),
        ("index: after, exit", {3: ("after", EXIT)}, ("replace", "tmp", "index"), "published", PUBLISHED, EXIT),
        ("rollback uninstall: before", {3: ("before", PermissionError), 4: ("before", KI)},
         ("rename", "corpus", "stage"), "new at corpus", {"corpus": "new", "old": "old", "index": "old", "tmp": "new"}, KI),
        ("rollback uninstall: after", {3: ("before", PermissionError), 4: ("after", KI)},
         ("rename", "corpus", "stage"), "new at stage", {"stage": "new", "old": "old", "index": "old", "tmp": "new"}, KI),
        ("rollback restore: before", {3: ("before", PermissionError), 5: ("before", KI)},
         ("rename", "old", "corpus"), "new at stage", {"stage": "new", "old": "old", "index": "old", "tmp": "new"}, KI),
        ("rollback restore: after", {3: ("before", PermissionError), 5: ("after", KI)},
         ("rename", "old", "corpus"), "unchanged", UNCHANGED, KI),
        ("interrupt, then exit in rollback", {3: ("before", KI), 4: ("after", EXIT)},
         ("rename", "corpus", "stage"), "new at stage", {"stage": "new", "old": "old", "index": "old", "tmp": "new"}, KI),
    ]

    def test_interrupt_at_each_step_reports_the_state_on_disk(self):
        for name, faults, op, report, disk, raised_type in self.STEPS:
            with self.subTest(name):
                self._fresh()
                bi, idx, corpus, state = self._interrupt_env()
                faults = {n: (when, exc()) for n, (when, exc) in faults.items()}
                rc, raised, err, calls = self._run_injected(bi, faults)
                self.assertEqual(calls[max(faults) - 1], op, calls)
                self.assertIsInstance(raised, raised_type, err)
                self.assertEqual(self._disk(state), disk, err)
                old, stage = self._paths()
                if report == "unchanged":
                    self.assertIn("previous outputs are unchanged (verified)", err)
                elif report == "published":
                    self.assertIn("published (verified)", err)
                    self.assertNotIn("unchanged", err)
                else:
                    new_at = corpus if report == "new at corpus" else stage
                    self.assertIn(f"inconsistent: previous corpus at {old}, new build at {new_at}, index is old; "
                                  "nothing was deleted; re-run after checking", err)
                    self.assertNotIn("verified", err)

    def _fresh(self):
        """Start a subtest from a new copy of the project."""
        self.tearDown()
        self.setUp()

    def test_interrupt_right_after_a_rename_is_judged_from_the_disk(self):
        # a step counter set after each rename missed this one: the rollback then moved, and named, the wrong folders
        bi, idx, corpus, state = self._interrupt_env()
        rc, raised, err, calls = self._run_injected(bi, {2: ("after", KeyboardInterrupt())})
        self.assertIsInstance(raised, KeyboardInterrupt, err)
        self.assertEqual(calls[2:], [("rename", "corpus", "stage"), ("rename", "old", "corpus")])
        self.assertIn("previous outputs are unchanged (verified)", err)
        self.assertEqual(self._disk(state), self.UNCHANGED)

    def _run_with_unreadable_index(self, bi, idx, fail_replace=None):
        """The index cannot be read once publishing has begun (the first rename or replace arms the fault)."""
        real_sha, real_rename = bi._sha, bi.os.rename
        armed = []

        def sha(path):
            if armed and Path(path).name == idx.name:
                raise PermissionError("injected: index unreadable")
            return real_sha(path)

        def rename(a, b):
            armed.append(1)
            return real_rename(a, b)

        with mock.patch.object(bi, "_sha", sha), mock.patch.object(bi.os, "rename", rename):
            return self._run_failing(bi, fail_replace=fail_replace)

    def test_unreadable_index_during_verification_is_never_verified(self):
        for fail_replace in (None, PermissionError("injected index replace")):
            with self.subTest(fail_replace=fail_replace):
                self._fresh()
                bi, idx, corpus, state = self._interrupt_env()
                rc, err = self._run_with_unreadable_index(bi, idx, fail_replace)
                self.assertEqual(rc, 1, err)
                self.assertNotIn("verified", err)
                old, stage = self._paths()
                self.assertIsNotNone(old)  # the old corpus is still there, under its set-aside name
                self.assertIn(f"inconsistent: previous corpus at {old}, new build at {corpus}, index is unknown; "
                              "nothing was deleted; re-run after checking", err)
                self.assertEqual(sorted(p.name for p in old.iterdir()), state[1])
                self.assertEqual(sorted(p.name for p in corpus.iterdir()), sorted(state[1] + [self.ADDED]))

    def test_first_run_with_nothing_before(self):
        bi = self._load_script()
        rc, raised, err, calls = self._run_injected(bi, {1: ("after", KeyboardInterrupt())})
        self.assertEqual(calls, [("rename", "stage", "corpus"), ("rename", "corpus", "stage")])
        self.assertIsInstance(raised, KeyboardInterrupt, err)
        self.assertIn("previous outputs are unchanged (verified)", err)
        self.assertEqual(list(self.out.iterdir()), [])
        rc, raised, err, calls = self._run_injected(bi, {2: ("before", PermissionError("injected"))})
        self.assertEqual(rc, 1, err)
        self.assertIn("previous outputs are unchanged (verified)", err)
        self.assertEqual(list(self.out.iterdir()), [])
        rc, raised, err, calls = self._run_injected(bi, {})
        self.assertEqual(rc, 0, err)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])


    # --- coverage: the edges around publish (re-review of f79ca7e) ---------------------------------
    def _main(self, bi, *patches):
        """Run main in-process under the given patches. Returns (exit code or None, exception or None, stderr)."""
        err, rc, raised = io.StringIO(), None, None
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stderr(err))
            try:
                rc = bi.main(["--out", str(self.out)])
            except BaseException as e:
                raised = e
        return rc, raised, err.getvalue()

    def test_unreadable_outputs_before_anything_moves(self):
        """Regression (code at f865179, untested until now): if the current index cannot be read before the
        build starts, the script exits 1 saying nothing was changed, and nothing was."""
        bi, idx, corpus, state = self._publish_env()
        real = bi._sha

        def sha(path):
            if Path(path).name == "rag.sqlite":
                raise PermissionError("injected: index unreadable")
            return real(path)

        rc, raised, err = self._main(bi, mock.patch.object(bi, "_sha", sha))
        self.assertIsNone(raised, err)
        self.assertEqual(rc, 1)
        self.assertIn("cannot read the current outputs", err)
        self.assertIn("nothing was changed", err)
        self.assertEqual(self._disk(state), self.UNCHANGED)

    def _leave_new_index_in_tmp(self):
        """A failed run that reports "inconsistent" with the only copy of its new index in .rag.sqlite.tmp."""
        bi, idx, corpus, state = self._interrupt_env()
        rc, err = self._run_failing(bi, fail_rename=[("corpus", "stage")], fail_replace=PermissionError("injected"))
        self.assertIn("inconsistent:", err)
        tmp = self._tmp_index()
        self.assertEqual(self._disk(state).get("tmp"), "new")
        return bi, state, hashlib.sha256(tmp.read_bytes()).hexdigest()

    def test_rerun_keeps_a_leftover_tmp_index_until_verified(self):
        """The temporary index is named for its run, so after an "inconsistent" report a re-run never
        deletes the earlier run's temporary index, which may be the only copy of its new index."""
        bi, state, leftover = self._leave_new_index_in_tmp()
        (self.proj / "tools/rag-lite/rag-lite.json").write_text("{not json")  # the re-run fails after build starts
        self._main(bi)
        kept = [p.name for p in self.out.iterdir() if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == leftover]
        self.assertTrue(kept, "the only copy of the earlier run's new index was deleted")

    class _RcInterrupted(int):
        """An exit code that raises KeyboardInterrupt when compared with !=, i.e. between build and publish."""

        def __ne__(self, other):
            raise KeyboardInterrupt()

    def _window_patches(self, bi, window):
        """Patches that land a KeyboardInterrupt in one of main's unguarded windows."""
        if window == "after mkdtemp":
            real_chmod = bi.os.chmod

            def chmod(path, mode, *a, **kw):
                if Path(path).name.startswith(".corpus-"):
                    raise KeyboardInterrupt()
                return real_chmod(path, mode, *a, **kw)
            return [mock.patch.object(bi.os, "chmod", chmod)]
        if window == "between build and publish":
            real_build = bi.build

            def build(*a):
                rc, staged = real_build(*a)
                return self._RcInterrupted(rc), staged
            return [mock.patch.object(bi, "build", build)]
        # the second read of the index is finish's own inspection
        real_sha, reads = bi._sha, []

        def sha(path):
            if Path(path).name == "rag.sqlite":
                reads.append(path)
                if len(reads) == 2:
                    raise KeyboardInterrupt()
            return real_sha(path)
        patches = [mock.patch.object(bi, "_sha", sha)]
        if window == "build-failure handler":
            patches.append(mock.patch.object(bi, "build", side_effect=PermissionError("injected build")))
        return patches

    WINDOWS = {
        # window: what out/ holds afterwards (nothing deleted)
        "after mkdtemp": {"corpus": "old", "index": "old", "stage": "[]"},
        "between build and publish": {"corpus": "old", "index": "old", "stage": "new", "tmp": "new"},
        "build-failure handler": {"corpus": "old", "index": "old", "stage": "[]"},
        "finish after publish": {"corpus": "new", "old": "old", "index": "new"},
    }

    def _interrupt_window(self, window):
        bi, idx, corpus, state = self._interrupt_env()
        rc, raised, err = self._main(bi, *self._window_patches(bi, window))
        self.assertIsInstance(raised, KeyboardInterrupt, err)
        return state, err

    def test_interrupt_in_an_unguarded_window_deletes_nothing(self):
        """Passing half of the windows gap: whatever is reported, an interrupt there deletes nothing."""
        for window, disk in self.WINDOWS.items():
            with self.subTest(window):
                self._fresh()
                state, err = self._interrupt_window(window)
                self.assertEqual(self._disk(state), disk)

    def _assert_reported(self, window):
        state, err = self._interrupt_window(window)
        self.assertRegex(err, r"unchanged \(verified\)|published \(verified\)|inconsistent:",
                         "the interrupt escaped with no report of the state")

    @unittest.expectedFailure
    def test_interrupt_after_mkdtemp_is_reported(self):
        """Open gap: an interrupt after mkdtemp, before the staging folder is recorded, escapes unreported.
        Wanted: the observed state is reported before the interrupt is re-raised."""
        self._assert_reported("after mkdtemp")

    @unittest.expectedFailure
    def test_interrupt_between_build_and_publish_is_reported(self):
        """Open gap: an interrupt between a finished build and the start of publishing escapes unreported.
        Wanted: the observed state is reported before the interrupt is re-raised."""
        self._assert_reported("between build and publish")

    @unittest.expectedFailure
    def test_interrupt_inside_the_build_failure_handler_is_reported(self):
        """Open gap: an interrupt inside the build-failure handler (in finish's inspection) escapes unreported.
        Wanted: the observed state is reported before the interrupt is re-raised."""
        self._assert_reported("build-failure handler")

    @unittest.expectedFailure
    def test_interrupt_inside_finish_inspection_is_reported(self):
        """Open gap: an interrupt inside finish's own inspection after a publish escapes unreported.
        Wanted: the observed state is reported before the interrupt is re-raised."""
        self._assert_reported("finish after publish")

    def _assert_build_failed_message(self, *patches):
        bi = self._load_script()
        rc, raised, err = self._main(bi, *patches)
        if raised is not None:
            self.fail(f"traceback instead of a message: {raised!r}")
        self.assertEqual(rc, 1)
        self.assertIn("build failed", err)

    @unittest.expectedFailure
    def test_out_folder_that_cannot_be_made_is_a_message(self):
        """Open gap: out.mkdir raising OSError ends in a traceback. Wanted: "build failed: ...", exit 1."""
        real, out = Path.mkdir, self.out.resolve()

        def mkdir(path, *a, **kw):
            if path == out:
                raise PermissionError("injected: cannot make out/")
            return real(path, *a, **kw)
        self._assert_build_failed_message(mock.patch.object(Path, "mkdir", mkdir))

    @unittest.expectedFailure
    def test_staging_folder_that_cannot_be_made_is_a_message(self):
        """Open gap: mkdtemp raising OSError ends in a traceback. Wanted: "build failed: ...", exit 1."""
        self._assert_build_failed_message(mock.patch.object(tempfile, "mkdtemp",
                                                            side_effect=PermissionError("injected: no staging")))

    @unittest.expectedFailure
    def test_cleanup_error_after_a_verified_publish_still_exits_0(self):
        """Open gap: clean_up unlinks the tmp index unguarded, so an OSError there after a verified publish is a
        traceback and exit 1 for a published state. Wanted: exit 0, with the leftover named.
        (Simulated: the index replace copies, leaving the tmp file, and unlinking it fails.)"""
        bi, idx, corpus, state = self._interrupt_env()
        real_unlink = Path.unlink

        def unlink(path, *a, **kw):
            if path.name.startswith(".rag.sqlite.tmp") and (self.out / "rag.sqlite").exists() \
                    and hashlib.sha256((self.out / "rag.sqlite").read_bytes()).hexdigest() != state[0]:
                raise PermissionError("injected: cannot remove tmp index")
            return real_unlink(path, *a, **kw)

        rc, raised, err = self._main(bi, mock.patch.object(bi.os, "replace", lambda a, b: shutil.copy2(a, b)),
                                     mock.patch.object(Path, "unlink", unlink))
        self.assertEqual(self._disk(state).get("corpus"), "new")
        if raised is not None:
            self.fail(f"published, but {raised!r} escaped")
        self.assertEqual(rc, 0, err)
        self.assertIn(".rag.sqlite.tmp", err)

    @unittest.expectedFailure
    def test_cleanup_leftovers_are_named(self):
        """Open gap: rmtree(ignore_errors=True) can leave the set-aside folder behind while the run reports
        success with no mention of it. Wanted: the leftover is named. (Simulated: rmtree removes nothing.)"""
        bi, idx, corpus, state = self._interrupt_env()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc, raised, err = self._main(bi, mock.patch.object(bi.shutil, "rmtree", lambda *a, **kw: None))
        self.assertEqual(rc, 0, err)
        old, stage = self._paths()
        self.assertIsNotNone(old)  # left behind
        self.assertIn(str(old), out.getvalue() + err, "the leftover folder is not named")

    def test_rerun_after_corpus_left_absent_is_a_first_run(self):
        """Pins current behaviour: after an "inconsistent" report that left corpus/ absent and the old corpus
        at its set-aside path, a re-run sees no previous corpus, publishes as a first run, and leaves the
        orphaned set-aside folder alone. A person has to remove it (and the old staging folder) by hand."""
        bi, idx, corpus, state = self._interrupt_env()
        rc, err = self._run_failing(bi, fail_rename=[("stage", "corpus"), ("old", "corpus")])
        self.assertIn("inconsistent:", err)
        self.assertFalse(corpus.exists())
        old, stage = self._paths()
        rc, raised, err = self._main(self._load_script())
        self.assertEqual(rc, 0, err)
        self.assertEqual(sorted(p.name for p in old.iterdir()), state[1])
        self.assertTrue(stage.is_dir())
        self.assertEqual(sorted(p.name for p in corpus.iterdir()), sorted(state[1] + [self.ADDED]))

    def test_unreadable_corpus_in_the_final_check_is_unknown(self):
        """Regression: a read fault inside finish's own inspection (the corpus path cannot be examined) makes
        it "unknown", so the run says "did not read back as published", reports inconsistent, deletes nothing."""
        bi, idx, corpus, state = self._interrupt_env()
        real_identity, armed = bi._identity, []

        def identity(path):
            if armed and Path(path).name == "corpus":
                raise PermissionError("injected: corpus unreadable")
            return real_identity(path)

        real_replace = bi.os.replace

        def replace(a, b):
            real_replace(a, b)
            armed.append(1)

        rc, raised, err = self._main(bi, mock.patch.object(bi, "_identity", identity),
                                     mock.patch.object(bi.os, "replace", replace))
        self.assertIsNone(raised, err)
        self.assertEqual(rc, 1)
        old, stage = self._paths()
        self.assertIn("publishing finished but did not read back as published", err)
        self.assertIn(f"inconsistent: previous corpus at {old}, new build at unknown, index is new; "
                      "nothing was deleted; re-run after checking", err)
        self.assertEqual(self._disk(state), {"corpus": "new", "old": "old", "index": "new"})

    # --- source read errors (adversary at bc6d90e) --------------------------------------------------
    def _unreadable(self, folder):
        folder.chmod(0o000)
        self.addCleanup(lambda: folder.exists() and folder.chmod(0o755))
        if os.access(str(folder), os.R_OK):
            self.skipTest("running with permissions that ignore chmod 000")

    def _assert_build_stopped(self, rc, err, state, path):
        self.assertEqual(rc, 1, err)
        self.assertIn(str(path), err)
        self.assertIn("build failed", err)
        self.assertIn("previous outputs are unchanged (verified)", err)
        self.assertEqual(self._disk(state), self.UNCHANGED)

    def test_unlistable_source_folder_is_skipped_and_publishes_an_empty_build(self):
        """Was test_unlistable_source_folder_keeps_the_outputs (exit 1). Same as the base: the folder that
        cannot be listed is skipped and the exit is 0. Differs from the base: the base kept its stale copies
        in out/corpus and the index over them; this build publishes what it could read, here nothing."""
        bi, idx, corpus, state = self._publish_env()
        src = self.proj / "docs/source"
        self._unreadable(src)
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("0 document(s)", out)

    def test_failed_source_listing_is_skipped_and_the_build_exits_0(self):
        """Was test_failed_source_listing_keeps_the_outputs (exit 1). Same as the base: listing the source
        folder raises, rglob skips it and the exit is 0. Differs from the base: the published corpus and index
        are this build's (without the folder), not the base's stale copies."""
        bi, idx, corpus, state = self._publish_env()
        src, real = (self.proj / "docs/source").resolve(), os.scandir

        def listing(path):
            if not isinstance(path, int) and Path(path).resolve() == src:
                raise PermissionError(f"injected: cannot list {path}")
            return real(path)

        rc, raised, err = self._main(bi, *scandir_patches(listing))
        self.assertIsNone(raised, err)
        self.assertEqual(rc, 0, err)

    def test_directory_classification_error_carries_on_as_rglob_does(self):
        """Was test_directory_classification_error_stops_the_build. A source folder whose type check fails is
        handled as the base's rglob handles it: skipped (3.14, exit 0) or raised (3.9, a failed build that
        leaves the previous outputs unchanged)."""
        bi, idx, corpus, state = self._publish_env()
        sub = (self.proj / "docs/source/sub").resolve()
        sub.mkdir()
        (sub / "extra.md").write_text("Extra policy text.\n")
        real, fault = os.DirEntry.is_dir, [str(sub)]

        def is_dir(entry, *args, **kwargs):
            if fault and entry.path == fault[0]:
                raise OSError(5, "injected: transient I/O error", fault.pop())
            return real(entry, *args, **kwargs)

        rc, raised, err = self._main(bi, mock.patch.object(os.DirEntry, "is_dir", is_dir))
        self.assertIsNone(raised, err)
        if rc != 0:
            self.assertEqual(rc, 1, err)
            self.assertEqual(self._disk(state), self.UNCHANGED)

    @unittest.expectedFailure
    def test_withdrawn_document_not_retrievable_after_two_overlapping_builds(self):
        """Open gap, parked (adversary F2 at db1d321, audit CONFLICT row 14): a build paused just before it
        replaces the index; a second build withdraws retention.md and publishes both outputs; the first then
        puts its older index over the second's. Wanted: after both, retention.md is not retrievable."""
        bi, idx, corpus, state = self._publish_env()
        real_replace, second = os.replace, []

        def replace(src, dst, *args, **kwargs):
            if not second and Path(dst) == idx.resolve():
                (self.proj / "docs/source/retention.md").rename(Path(self.tmp.name) / "retention.md")
                second.append(subprocess.run([sys.executable, "scripts/build_index.py", "--out", str(self.out)],
                                             cwd=str(self.proj), capture_output=True, text=True))
            return real_replace(src, dst, *args, **kwargs)

        rc, raised, err = self._main(bi, mock.patch.object(os, "replace", replace))
        self.assertIsNone(raised, err)
        self.assertTrue(second, "the first build never reached its index replace")
        self.assertEqual(second[0].returncode, 0, second[0].stdout + second[0].stderr)
        self.assertFalse((self.out / "corpus/retention.md").exists())
        p = subprocess.run([sys.executable, "tools/rag-lite/rag_lite.py", "query", "--index", str(idx),
                            "--q", "how long are request records retained", "-k", "3", "--json"],
                           cwd=str(self.proj), capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("retention.md", p.stdout)

    def test_overlapping_failed_build_cannot_strip_the_first_publication(self):
        """A second build on the same out/ that fails cannot remove the first run's temporary index (each run
        names its own), so the first run publishes both outputs with exit 0, or neither."""
        bi = self._load_script()
        other = Path(self.tmp.name) / "proj-b"
        shutil.copytree(str(self.proj), str(other))
        (other / "tools/redact/redact.json").write_text("{not json")
        real_build = bi.build

        def build(*args):
            result = real_build(*args)
            subprocess.run([sys.executable, "scripts/build_index.py", "--out", str(self.out)],
                           cwd=str(other), capture_output=True, text=True)
            return result

        rc, raised, err = self._main(bi, mock.patch.object(bi, "build", build))
        published = {"corpus", "rag.sqlite"} & {p.name for p in self.out.iterdir()}
        self.assertEqual(published, {"corpus", "rag.sqlite"} if rc == 0 else set(), f"exit {rc}: {err}")

    def test_directory_symlink_in_sources_is_not_followed(self):
        """The walk does not follow folder links, as rglob did not, so a linked archive cannot bring
        withdrawn documents back into the corpus."""
        archive = Path(self.tmp.name) / "archive"
        archive.mkdir()
        (archive / "withdrawn.md").write_text("Withdrawn policy text.\n")
        os.symlink(str(archive), str(self.proj / "docs/source/linked"))
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertFalse((self.out / "corpus/linked/withdrawn.md").exists(), "the linked folder was followed")

    def test_no_linked_folder_in_sources_is_followed_but_a_linked_file_is_published(self):
        """The class rule for links in sources: a link to a folder at any depth, including one back to an
        ancestor (which would otherwise loop), contributes nothing; a link to a file is redacted and
        published as before."""
        archive = Path(self.tmp.name) / "archive"
        archive.mkdir()
        (archive / "withdrawn.md").write_text("Withdrawn policy text.\n")
        (archive / "kept.md").write_text("Kept policy text.\n")
        deep = self.proj / "docs/source/a/b"
        deep.mkdir(parents=True)
        os.symlink(str(archive), str(deep / "linked"))
        os.symlink(str(self.proj / "docs/source"), str(deep / "loop"))
        os.symlink(str(archive / "kept.md"), str(self.proj / "docs/source/kept.md"))
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        published = sorted(p.relative_to(self.out / "corpus").as_posix()
                           for p in (self.out / "corpus").rglob("*") if p.is_file())
        self.assertIn("kept.md", published)
        self.assertFalse([p for p in published if "linked" in p or "loop" in p], published)

    def test_each_run_names_its_own_temporary_index(self):
        """No two runs on one out/ share a temporary index path, so no run's build, cleanup or failure can
        remove another's."""
        bi = self._load_script()
        self.assertNotEqual(bi.Run(self.out).tmp_index, bi.Run(self.out).tmp_index)

    def test_indexer_exiting_0_without_an_index_is_a_failed_build(self):
        """A build whose indexer exits 0 but leaves no temporary index has nothing to publish: it is a failed
        build (exit 1, previous outputs unchanged), never "no index before, none now" read as published."""
        bi, idx, corpus, state = self._interrupt_env()
        quiet = bi.subprocess.call

        def call(argv, **kw):
            rc = quiet(argv, **kw)
            if "index" in argv and "--index" in argv:
                Path(argv[argv.index("--index") + 1]).unlink()
            return rc

        rc, raised, err = self._main(bi, mock.patch.object(bi.subprocess, "call", call))
        self.assertIsNone(raised, err)
        self.assertEqual(rc, 1, err)
        self.assertIn("left no index", err)
        self.assertIn("previous outputs are unchanged (verified)", err)
        self.assertEqual(self._disk(state), self.UNCHANGED)

    def test_unreadable_subfolder_at_depth_2_is_skipped_and_its_documents_drop_out(self):
        """Was test_unreadable_subfolder_at_depth_2_stops_the_build (exit 1). Same as the base: the folder is
        skipped and the exit is 0. Differs from the base: the base kept its stale copy of deep.md in
        out/corpus and the index; this build publishes without it."""
        deep = self.proj / "docs/source/a/b"
        deep.mkdir(parents=True)
        (deep / "deep.md").write_text("Deep policy text.\n")
        bi, idx, corpus, state = self._publish_env()
        self._unreadable(deep)
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("3 document(s)", out)
        self.assertFalse((self.out / "corpus/a/b/deep.md").exists())

    def test_file_vanishing_before_redaction_is_named(self):
        """A source file listed and then removed before redact reads it stops the build, naming its path."""
        bi, idx, corpus, state = self._publish_env()
        gone = (self.proj / "docs/source/retention.md").resolve()
        quiet = bi.subprocess.call

        def call(argv, **kw):
            if str(gone) in argv and gone.exists():
                gone.unlink()
            return quiet(argv, **kw)

        rc, raised, err = self._main(bi, mock.patch.object(bi.subprocess, "call", call))
        self.assertIsNone(raised, err)
        self._assert_build_stopped(rc, err, state, gone)

    def test_source_folder_that_cannot_be_examined_is_bad_input(self):
        """A source folder whose type cannot be read (stat fails) is refused as bad input, exit 2, naming it."""
        bi = self._load_script()
        src, real = (self.proj / "docs/source").resolve(), Path.is_dir

        def is_dir(path):
            if path == src:
                raise PermissionError(f"injected: cannot stat {path}")
            return real(path)

        rc, raised, err = self._main(bi, mock.patch.object(Path, "is_dir", is_dir))
        self.assertIsNone(raised, err)
        self.assertEqual(rc, 2)
        self.assertIn(str(src), err)
        self.assertFalse(self.out.exists())

    def test_emptied_source_publishes_an_empty_corpus(self):
        """Pins the chosen behaviour: zero documents where the previous corpus had some is published, but only
        because every source folder was read without error (the tests above cover the error cases)."""
        bi, idx, corpus, state = self._publish_env()
        for p in (self.proj / "docs/source").iterdir():
            p.unlink()
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("0 document(s)", out)
        self.assertEqual(list((self.out / "corpus").iterdir()), [])

    def test_publish_order_puts_the_index_replace_last(self):
        """Pins a ruling (round 4), deviating from the brief's wording ("replace the index, then swap the
        corpus"): the index replace is the only step that cannot be rolled back, so it goes last, which is
        what keeps "unchanged (verified)" reachable after any failure. The cost is a short window in which the
        new corpus is visible with the old index."""
        bi, idx, corpus, state = self._interrupt_env()
        rc, raised, err, calls = self._run_injected(bi, {})
        self.assertEqual(rc, 0, err)
        self.assertEqual(calls, [("rename", "corpus", "old"), ("rename", "stage", "corpus"), ("replace", "tmp", "index")])

if __name__ == "__main__":
    unittest.main()
