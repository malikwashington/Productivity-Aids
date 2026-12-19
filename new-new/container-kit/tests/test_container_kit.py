"""Offline tests: every template passes both linters; bad fixtures fail with the expected rules."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import container_lint  # noqa: E402
import k8s_lint  # noqa: E402
import labels  # noqa: E402

FX = os.path.join(HERE, "fixtures")
REG = ["registry.example.com"]


def run(fn, argv):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        code = fn(argv)
    return code, out.getvalue()


def rules(findings):
    return sorted({f[1] for f in findings})


class TestTemplates(unittest.TestCase):
    def test_every_docker_template_is_clean(self):
        for stack in ("python", "node", "dotnet", "java"):
            path = os.path.join(ROOT, "docker", stack, "Dockerfile")
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            got = container_lint.lint_text(text, path, REG, allow_placeholder=True,
                                           dockerignore=container_lint.find_dockerignore(path))
            self.assertEqual(got, [], "%s: %s" % (stack, got))
            # without the template allowance, the placeholder is the ONLY thing reported
            strict = container_lint.lint_text(text, path, REG, False, container_lint.find_dockerignore(path))
            self.assertEqual(rules(strict), ["from-placeholder"], stack)

    def test_cli_on_template_dir(self):
        code, _ = run(container_lint.main, [os.path.join(ROOT, "docker"), "--allowed-registry",
                                            "registry.example.com", "--allow-placeholder-digest"])
        self.assertEqual(code, 0)

    def test_k8s_templates_are_clean(self):
        files = k8s_lint.expand([os.path.join(ROOT, "k8s")])
        self.assertEqual(k8s_lint.lint_files(files, allow_placeholder=True), [])
        self.assertEqual(run(k8s_lint.main, [os.path.join(ROOT, "k8s"), "--allow-placeholder-digest"])[0], 0)

    def test_json_templates_parse(self):
        with open(os.path.join(ROOT, "container-kit.example.json")) as fh:
            json.load(fh)


class TestContainerLintBad(unittest.TestCase):
    def test_bad_fixture(self):
        path = os.path.join(FX, "bad-docker", "Dockerfile")
        with open(path) as fh:
            text = fh.read()
        got = container_lint.lint_text(text, path, REG, False, container_lint.find_dockerignore(path))
        self.assertEqual(rules(got), ["add-remote", "dockerignore", "from-digest", "from-registry", "healthcheck",
                                      "multi-stage", "oci-labels", "pipe-to-shell", "secret-env", "user-root"])
        self.assertEqual(run(container_lint.main, [path])[0], 1)

    def lint(self, text, ignore=".env\n.git\n", **kw):
        return container_lint.lint_text(text, "Dockerfile", kw.get("regs", REG), False, ignore)

    GOOD = ("FROM registry.example.com/x@sha256:%s\n"
            "LABEL org.opencontainers.image.revision=a org.opencontainers.image.source=b "
            "org.opencontainers.image.version=c\nUSER 10001\nHEALTHCHECK CMD true\n") % ("a" * 64)

    def test_good_minimal(self):
        self.assertEqual(self.lint(self.GOOD), [])

    def test_missing_dockerignore_and_healthcheck_none(self):
        got = container_lint.lint_text(self.GOOD.replace("HEALTHCHECK CMD true", "HEALTHCHECK NONE"),
                                       "Dockerfile", REG, False, None)
        self.assertEqual(rules(got), ["dockerignore", "healthcheck"])

    def test_user_inherited_from_named_stage(self):
        text = self.GOOD + "FROM base AS x\n"
        text = text.replace("FROM registry.example.com/x@sha256:%s\n" % ("a" * 64),
                            "FROM registry.example.com/x@sha256:%s AS base\n" % ("a" * 64))
        self.assertEqual(self.lint(text), [])

    def test_docker_hub_default_registry(self):
        got = self.lint(self.GOOD.replace("registry.example.com/x", "python"))
        self.assertIn("from-registry", rules(got))
        self.assertEqual(container_lint.registry_of("library/python:3"), "docker.io")
        self.assertEqual(container_lint.registry_of("localhost:5000/a"), "localhost:5000")

    def test_wget_pipe_bash_and_continuation(self):
        got = self.lint(self.GOOD + "RUN apt-get update && \\\n    wget -qO- https://x.example.com/i | bash\n")
        self.assertEqual(rules(got), ["pipe-to-shell"])

    def test_unknown_ignore_rule_is_bad_input(self):
        self.assertEqual(run(container_lint.main, [os.path.join(FX, "bad-docker"), "--ignore", "nope"])[0], 2)


class TestK8sLintBad(unittest.TestCase):
    def test_bad_fixture(self):
        got = k8s_lint.lint_files(k8s_lint.expand([os.path.join(FX, "bad-k8s")]))
        self.assertEqual(rules([(f[1], f[2]) for f in got]),
                         ["drop-all", "host-namespace", "image-digest", "netpol-default-deny",
                          "privilege-escalation", "privileged", "read-only-rootfs", "run-as-non-root", "seccomp"])
        # the compliant sidecar in the same pod produces no container findings
        self.assertFalse(any("sidecar" in f[3] for f in got))
        self.assertEqual(run(k8s_lint.main, [os.path.join(FX, "bad-k8s")])[0], 1)

    def test_netpol_must_select_all_and_both_types(self):
        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "np.yaml")
            with open(p, "w") as fh:
                fh.write("apiVersion: v1\nkind: Namespace\nmetadata:\n  name: a\n---\n"
                         "kind: NetworkPolicy\nmetadata:\n  name: n\n  namespace: a\nspec:\n"
                         "  podSelector: {}\n  policyTypes: [Ingress]\n")
            self.assertEqual([f[2] for f in k8s_lint.lint_files([p])], ["netpol-default-deny"])
            with open(p, "a") as fh:
                fh.write("---\nkind: NetworkPolicy\nmetadata:\n  name: m\n  namespace: a\nspec:\n"
                         "  podSelector: {}\n  policyTypes:\n    - Ingress\n    - Egress\n")
            self.assertEqual(k8s_lint.lint_files([p]), [])
        finally:
            shutil.rmtree(tmp)

    def test_missing_path_is_bad_input(self):
        self.assertEqual(run(k8s_lint.main, [os.path.join(FX, "nope")])[0], 2)


class TestLabels(unittest.TestCase):
    def test_sanitize_url(self):
        s = labels.sanitize_url
        self.assertEqual(s("https://user:pat@git.example.com/team/app.git"), "https://git.example.com/team/app")
        self.assertEqual(s("git@git.example.com:team/app.git"), "https://git.example.com/team/app")
        self.assertEqual(s("ssh://git@git.example.com:22/team/app.git"), "https://git.example.com/team/app")

    def test_overrides_without_git(self):
        tmp = tempfile.mkdtemp()
        try:
            with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "0"}):
                v = labels.collect(tmp, "1.2.3", "https://git.example.com/a")
            self.assertEqual(v["version"], "1.2.3")
            self.assertEqual(v["created"], "1970-01-01T00:00:00Z")
            self.assertIn("--label org.opencontainers.image.version=1.2.3", labels.render(v, "args"))
            self.assertIn("--build-arg VERSION=1.2.3", labels.render(v, "build-args"))
            self.assertEqual(run(labels.main, ["--repo", tmp])[0], 2)
        finally:
            shutil.rmtree(tmp)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_from_git(self):
        tmp = tempfile.mkdtemp()
        try:
            env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
            g = lambda *a: subprocess.run(["git", "-C", tmp, "-c", "user.name=b", "-c", "user.email=b@example.com",
                                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"] + list(a),
                                          check=True, capture_output=True, env=env)
            g("init", "-q")
            with open(os.path.join(tmp, "f"), "w") as fh:
                fh.write("x")
            g("add", "f")
            g("commit", "-q", "-m", "init")
            g("tag", "v2.0.0")
            g("remote", "add", "origin", "https://u:secret@git.example.com/team/app.git")
            v = labels.collect(tmp)
            self.assertEqual(v["version"], "2.0.0")
            self.assertRegex(v["revision"], r"^[0-9a-f]{40}$")
            self.assertEqual(v["source"], "https://git.example.com/team/app")
            self.assertNotIn("secret", labels.render(v, "json"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
