"""Offline tests for release.py: commits-file mode and a real temporary git repository."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import release  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "commits.json")


def read_file(path, **kw):
    with open(path, **kw) as fh:
        return fh.read()


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = release.main(argv)
    return code, out.getvalue(), err.getvalue()


def commits_file(tmp, commits, last_tag="v1.0.0", tags=None):
    p = os.path.join(tmp, "c.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"last_tag": last_tag, "tags": tags or ([last_tag] if last_tag else []),
                   "commits": [{"sha": "%040d" % i, "subject": s, "body": b} for i, (s, b) in enumerate(commits)]},
                  fh)
    return p


class TestBumpRules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def nxt(self, commits, *extra, **kw):
        return run(["next", "--commits-file", commits_file(self.tmp, commits, **kw)] + list(extra))[1].strip()

    def test_levels(self):
        self.assertEqual(self.nxt([("fix: a", "")]), "1.0.1")
        self.assertEqual(self.nxt([("perf: a", "")]), "1.0.1")
        self.assertEqual(self.nxt([("fix: a", ""), ("feat(x): b", "")]), "1.1.0")
        self.assertEqual(self.nxt([("feat!: drop v1 api", "")]), "2.0.0")
        self.assertEqual(self.nxt([("refactor(core)!: rename", "")]), "2.0.0")
        self.assertEqual(self.nxt([("fix: a", "BREAKING CHANGE: config key renamed")]), "2.0.0")
        self.assertEqual(self.nxt([("docs: a", ""), ("chore: b", "")]), "1.0.0")

    def test_no_tag_starts_at_zero(self):
        self.assertEqual(self.nxt([("feat: first", "")], last_tag=None), "0.1.0")

    def test_zero_major_option(self):
        cfg = os.path.join(self.tmp, "cfg.json")
        with open(cfg, "w") as fh:
            json.dump({"zero_major_minor": True}, fh)
        self.assertEqual(self.nxt([("feat!: x", "")], "--config", cfg, last_tag="v0.3.1"), "0.4.0")
        self.assertEqual(self.nxt([("feat!: x", "")], last_tag="v0.3.1"), "1.0.0")

    def test_require_release(self):
        code, _, _ = run(["next", "--require-release", "--commits-file", commits_file(self.tmp, [("docs: x", "")])])
        self.assertEqual(code, 1)

    def test_prerelease_counter(self):
        self.assertEqual(run(["next", "--pre", "rc", "--commits-file", FIX])[1].strip(), "1.5.0-rc.3")
        self.assertEqual(run(["next", "--pre", "beta", "--commits-file", FIX])[1].strip(), "1.5.0-beta.1")
        self.assertEqual(run(["next", "--pre", "bad.id", "--commits-file", FIX])[0], 2)

    def test_newest_stable_ignores_prerelease(self):
        self.assertEqual(release.newest_stable(["v1.2.0", "v1.10.0", "v2.0.0-rc.1", "vx"], "v"), "v1.10.0")
        self.assertGreater(release.version_key("1.0.0"), release.version_key("1.0.0-rc.10"))
        self.assertGreater(release.version_key("1.0.0-rc.10"), release.version_key("1.0.0-rc.9"))


class TestCheckAndChangelog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_check(self):
        code, out, _ = run(["check", "--commits-file", FIX])
        self.assertEqual(code, 1)
        self.assertIn("updated stuff", out)
        self.assertNotIn("Merge branch", out)
        ok = commits_file(self.tmp, [("feat: a", ""), ("fix(x): b", "")])
        self.assertEqual(run(["check", "--commits-file", ok])[0], 0)
        self.assertEqual(run(["check", "--commits-file", commits_file(self.tmp, [("wip: a", "")])])[0], 1)

    def test_changelog_prepends_grouped_section(self):
        cl = os.path.join(self.tmp, "CHANGELOG.md")
        with open(cl, "w", encoding="utf-8") as fh:
            fh.write("# Changelog\n\nIntro.\n\n## [1.4.2] - 2026-01-01\n\n### Bug Fixes\n\n- old (abc1234)\n")
        f = commits_file(self.tmp, [("feat(api): add x", ""), ("fix!: drop y", "BREAKING CHANGE: y is gone"),
                                    ("docs: z", "")], last_tag="v1.4.2")
        code, _, _ = run(["changelog", "--version", "2.0.0", "--file", cl, "--date", "2026-12-18",
                          "--commits-file", f])
        self.assertEqual(code, 0)
        text = read_file(cl, encoding="utf-8")
        self.assertTrue(text.startswith("# Changelog\n\nIntro.\n\n## [2.0.0] - 2026-12-18"))
        self.assertLess(text.index("## [2.0.0]"), text.index("## [1.4.2]"))
        self.assertIn("### Breaking Changes\n\n- y is gone", text)
        self.assertIn("- **api:** add x (0000000)", text)
        self.assertNotIn("docs: z", text)

    def test_changelog_new_file_and_dry_run(self):
        cl = os.path.join(self.tmp, "NEW.md")
        code, out, _ = run(["changelog", "--version", "1.0.1", "--file", cl, "--dry-run", "--commits-file",
                            commits_file(self.tmp, [("fix: a", "")])])
        self.assertFalse(os.path.exists(cl))
        self.assertIn("### Bug Fixes", out)
        run(["changelog", "--version", "1.0.1", "--file", cl, "--commits-file", commits_file(self.tmp, [("fix: a", "")])])
        self.assertTrue(read_file(cl).startswith("# Changelog"))


class TestBumpFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return p

    def test_files(self):
        py = self.write("pyproject.toml", '[build-system]\nrequires = ["x"]\n\n[project]\nname = "a"\n'
                                          'version = "1.0.0"\n\n[tool.other]\nversion = "9.9.9"\n')
        pj = self.write("package.json", '{\n  "name": "a",\n  "version": "1.0.0",\n  "dependencies": '
                                        '{"b": {"version": "3.0.0"}}\n}\n')
        vf = self.write("VERSION", "1.0.0\n")
        init = self.write("__init__.py", '"""pkg."""\n__version__ = "1.0.0"\n')
        code, out, _ = run(["bump", "--version", "1.1.0", "--version-file", py, "--version-file", pj,
                            "--version-file", vf, "--version-file", init])
        self.assertEqual(code, 0, out)
        self.assertIn('version = "1.1.0"', read_file(py))
        self.assertIn('version = "9.9.9"', read_file(py))
        self.assertIn('"version": "1.1.0"', read_file(pj))
        self.assertIn('"version": "3.0.0"', read_file(pj))
        self.assertEqual(read_file(vf), "1.1.0\n")
        self.assertIn('__version__ = "1.1.0"', read_file(init))

    def test_dry_run_and_errors(self):
        vf = self.write("VERSION", "1.0.0\n")
        run(["bump", "--version", "2.0.0", "--version-file", vf, "--dry-run"])
        self.assertEqual(read_file(vf), "1.0.0\n")
        self.assertEqual(run(["bump", "--version", "not-semver", "--version-file", vf])[0], 2)
        bad = self.write("setup.cfg", "[metadata]\n")
        self.assertEqual(run(["bump", "--version", "2.0.0", "--version-file", bad])[0], 2)


@unittest.skipUnless(shutil.which("git"), "git not installed")
class TestGitRepo(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q")
        for k, v in (("user.name", "r"), ("user.email", "r@example.com"), ("tag.gpgsign", "false"),
                     ("commit.gpgsign", "false")):
            self.git("config", k, v)  # release.py runs git without the test env

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def git(self, *a):
        return subprocess.run(["git", "-C", self.repo, "-c", "user.name=r", "-c", "user.email=r@example.com",
                               "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"] + list(a),
                              check=True, capture_output=True, text=True, env=self.env).stdout

    def commit(self, msg):
        self.git("commit", "-q", "--allow-empty", "-m", msg)

    def test_end_to_end(self):
        self.commit("feat: initial")
        self.git("tag", "-a", "v1.0.0", "-m", "v1.0.0")
        self.commit("fix: one")
        self.commit("feat(ui): two\n\nBody text.")
        self.assertEqual(run(["next", "--repo", self.repo])[1].strip(), "1.1.0")
        self.assertEqual(run(["check", "--repo", self.repo])[0], 0)
        code, out, _ = run(["tag", "--repo", self.repo, "--version", "1.1.0"])
        self.assertIn("PREVIEW", out)
        self.assertNotIn("v1.1.0", self.git("tag", "--list"))
        self.assertEqual(run(["tag", "--repo", self.repo, "--version", "1.1.0", "--apply"])[0], 0)
        self.assertIn("v1.1.0", self.git("tag", "--list"))
        self.assertEqual(self.git("cat-file", "-t", "v1.1.0").strip(), "tag")  # annotated
        self.assertEqual(run(["tag", "--repo", self.repo, "--version", "1.1.0"])[0], 2)  # exists
        self.commit("bad message")
        self.assertEqual(run(["check", "--repo", self.repo])[0], 1)
        self.commit("perf!: rewrite")
        self.assertEqual(run(["next", "--repo", self.repo])[1].strip(), "2.0.0")

    def test_empty_repo(self):
        code, out, _ = run(["next", "--repo", self.repo])
        self.assertEqual((code, out.strip()), (0, "0.0.0"))


if __name__ == "__main__":
    unittest.main()
