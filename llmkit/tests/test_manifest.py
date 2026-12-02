import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from llmkit import fsio, manifest, runlog

HAS_GIT = shutil.which("git") is not None


def _git(repo, *args):
    subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", *args],
                   check=True, capture_output=True)


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self._env = mock.patch.dict(os.environ, {runlog.DIR_ENV: self.dir})
        self._env.start()
        self.cfg = os.path.join(self.dir, "config.json")
        with open(self.cfg, "w") as fh:
            fh.write('{"threshold": 70}')

    def tearDown(self):
        self._env.stop()

    def begin(self, rid="r1", **kw):
        kw.setdefault("inputs", {"config": self.cfg})
        kw.setdefault("policy", {"threshold": 70})
        kw.setdefault("repo", self.dir)
        return manifest.begin(rid, **kw)

    def test_begin_records_fingerprint_and_writes(self):
        doc = self.begin(inputs={"config": self.cfg, "prompt": b"Rate this.",
                                 "schema": {"type": "object"}})
        with open(manifest.manifest_path("r1")) as fh:
            self.assertEqual(json.load(fh), doc)
        self.assertEqual(len(doc["inputs"]["config"]["sha256"]), 64)
        self.assertEqual(doc["inputs"]["config"]["path"], self.cfg)
        self.assertEqual(doc["policy"], {"threshold": 70})
        self.assertEqual(doc["stages"], {})
        self.assertTrue(doc["inputs"]["prompt"]["sha256"])
        self.assertTrue(doc["inputs"]["schema"]["sha256"])

    def test_degraded_inputs_are_null_with_error(self):
        doc = self.begin(inputs={"missing": os.path.join(self.dir, "nope.yaml"),
                                 "odd": {"x": object()}})
        self.assertIsNone(doc["inputs"]["missing"]["sha256"])
        self.assertIn("unreadable", doc["inputs"]["missing"]["error"])
        self.assertIsNone(doc["inputs"]["odd"]["sha256"])
        # self.dir is a temp dir, not a git repo
        self.assertIsNone(doc["git"]["rev"])
        self.assertIsNone(doc["git"]["dirty"])
        self.assertTrue(doc["git"]["error"])

    def test_missing_git_binary_degrades(self):
        with mock.patch.object(manifest.subprocess, "run", side_effect=FileNotFoundError("git")):
            info = manifest.git_info(self.dir)
        self.assertEqual((info["rev"], info["dirty"]), (None, None))
        self.assertIn("FileNotFoundError", info["error"])

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_git_rev_and_dirty_flag(self):
        repo = os.path.join(self.dir, "repo")
        os.makedirs(repo)
        _git(repo, "init", "-q")
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("a")
        _git(repo, "add", "a.txt")
        _git(repo, "commit", "-q", "-m", "init")
        clean = manifest.git_info(repo)
        self.assertEqual(len(clean["rev"]), 40)
        self.assertIs(clean["dirty"], False)
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("b")
        dirty = manifest.git_info(repo)
        self.assertEqual(dirty["rev"], clean["rev"])
        self.assertIs(dirty["dirty"], True)

    def test_non_serializable_policy_raises_before_writing(self):
        with self.assertRaises(TypeError):
            self.begin(policy={"f": object()})
        self.assertFalse(os.path.exists(manifest.manifest_path("r1")))

    def test_stage_preserves_started_and_stamps_ended(self):
        self.begin()
        first = manifest.stage("r1", "fetch", "running")
        self.assertIsNone(first["ended"])
        done = manifest.stage("r1", "fetch", "ok", {"pages": 3})
        self.assertEqual(done["started"], first["started"])
        self.assertTrue(done["ended"])
        self.assertEqual(manifest.stage("r1", "fetch", "ok")["counts"], {"pages": 3})

    def test_stage_without_begin_raises_and_leaves_no_lock(self):
        with self.assertRaises(FileNotFoundError) as ctx:
            manifest.stage("never", "fetch", "ok")
        self.assertIn("begin", str(ctx.exception))
        self.assertFalse(os.path.exists(os.path.join(manifest.manifests_dir(), ".write.lock")))

    def test_stage_rejects_bad_arguments(self):
        self.begin()
        for args, exc in [(("r1", "", "ok"), ValueError), (("r1", "fetch", " "), ValueError),
                          (("r1", "fetch", "ok", ["x"]), TypeError),
                          (("../up", "fetch", "ok"), ValueError)]:
            with self.assertRaises(exc, msg=args):
                manifest.stage(*args)

    def test_write_failure_raises(self):
        # Where runlog.event would warn and carry on, a manifest write must not.
        with mock.patch.object(fsio, "atomic_write_json", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.begin()

    def test_begin_again_resets_stages_and_backs_up(self):
        self.begin()
        manifest.stage("r1", "fetch", "ok")
        self.begin()
        self.assertEqual(manifest.read("r1")["stages"], {})
        with open(manifest.manifest_path("r1") + ".bak") as fh:
            self.assertIn("fetch", json.load(fh)["stages"])

    def test_one_lock_file_for_all_runs(self):
        for rid in ("a", "b", "c"):
            self.begin(rid)
            manifest.stage(rid, "fetch", "ok")
        locks = [n for n in os.listdir(manifest.manifests_dir()) if n.endswith(".lock")]
        self.assertEqual(locks, [".write.lock"])

    def test_require_stage(self):
        with self.assertRaises(manifest.StageNotComplete):
            manifest.require_stage("r1", "fetch")
        self.begin()
        with self.assertRaises(manifest.StageNotComplete) as ctx:
            manifest.require_stage("r1", "fetch", hint="make fetch")
        self.assertIn("make fetch", str(ctx.exception))
        manifest.stage("r1", "fetch", "failed")
        with self.assertRaises(manifest.StageNotComplete):
            manifest.require_stage("r1", "fetch")
        manifest.stage("r1", "fetch", "ok", {"pages": 2})
        self.assertEqual(manifest.require_stage("r1", "fetch")["counts"], {"pages": 2})

    def test_require_stage_on_corrupt_manifest(self):
        self.begin()
        with open(manifest.manifest_path("r1"), "w") as fh:
            fh.write("{")
        with self.assertRaises(manifest.StageNotComplete):
            manifest.require_stage("r1", "fetch")

    def test_diff_names_changed_fields(self):
        self.begin("a")
        with open(self.cfg, "w") as fh:
            fh.write('{"threshold": 80}')
        self.begin("b", policy={"threshold": 80, "runs": 3})
        changed = manifest.diff("a", "b")
        self.assertEqual(sorted(changed), ["inputs.config.sha256", "policy.runs",
                                           "policy.threshold"])
        self.assertEqual(changed["policy.threshold"], (70, 80))
        self.assertEqual(changed["policy.runs"], (None, 3))
        self.assertEqual(manifest.diff("a", "a"), {})

    def test_diff_against_current_fingerprint(self):
        self.begin("a")
        now = manifest.fingerprint(inputs={"config": self.cfg}, policy={"threshold": 70},
                                   repo=self.dir)
        self.assertEqual(manifest.diff("a", now), {})


class FileSha256Test(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "data.bin")
        self.write(b"a" * 100)
        manifest._digests.clear()
        self.addCleanup(manifest._digests.clear)

    def write(self, data, mtime_ns=None):
        with open(self.path, "wb") as fh:
            fh.write(data)
        if mtime_ns is not None:
            os.utime(self.path, ns=(mtime_ns, mtime_ns))

    def counted(self):
        real = manifest._sha256_file
        calls = []

        def spy(path):
            calls.append(path)
            return real(path)
        patch = mock.patch.object(manifest, "_sha256_file", side_effect=spy)
        patch.start()
        self.addCleanup(patch.stop)
        return calls

    def test_matches_hashlib_and_reads_in_chunks(self):
        import hashlib
        big = os.urandom(3 * manifest._CHUNK + 17)
        self.write(big)
        self.assertEqual(manifest.file_sha256(self.path, cache=False),
                         hashlib.sha256(big).hexdigest())

    def test_settled_file_is_cached_until_its_stamp_changes(self):
        old = 1_000_000_000 * 10**9
        self.write(b"a" * 100, mtime_ns=old)
        calls = self.counted()
        first = manifest.file_sha256(self.path)
        self.assertEqual(manifest.file_sha256(self.path), first)
        self.assertEqual(len(calls), 1)
        self.write(b"b" * 101, mtime_ns=old)          # size moved
        self.assertNotEqual(manifest.file_sha256(self.path), first)
        self.assertEqual(len(calls), 2)

    def test_recently_written_file_is_not_cached(self):
        # Regression: a same-size rewrite inside one mtime tick (coarse-timestamp
        # filesystems; simulated here by restoring the mtime) used to return the
        # digest of the old bytes.
        now = os.stat(self.path).st_mtime_ns
        first = manifest.file_sha256(self.path)
        self.write(b"b" * 100, mtime_ns=now)
        self.assertNotEqual(manifest.file_sha256(self.path), first)

    def test_file_changing_during_hash_is_not_cached(self):
        old = 1_000_000_000 * 10**9
        self.write(b"a" * 100, mtime_ns=old)
        stamps = iter([(100, old, 1, 1), (100, old + 1, 1, 1)])
        with mock.patch.object(manifest, "_stamp", side_effect=lambda p: next(stamps)):
            manifest.file_sha256(self.path)
        self.assertEqual(manifest._digests, {})

    def test_missing_file_raises_and_forgets(self):
        old = 1_000_000_000 * 10**9
        self.write(b"a", mtime_ns=old)
        manifest.file_sha256(self.path)
        self.assertIn(os.path.abspath(self.path), manifest._digests)
        os.remove(self.path)
        with self.assertRaises(OSError):
            manifest.file_sha256(self.path)
        self.assertEqual(manifest._digests, {})

    def test_hash_inputs_never_uses_the_cache(self):
        old = 1_000_000_000 * 10**9
        self.write(b"a" * 100, mtime_ns=old)
        manifest.file_sha256(self.path)
        self.write(b"b" * 100, mtime_ns=old)     # stamp unchanged on purpose
        self.assertEqual(manifest.hash_inputs({"f": self.path})["f"]["sha256"],
                         manifest.file_sha256(self.path, cache=False))


if __name__ == "__main__":
    unittest.main()
