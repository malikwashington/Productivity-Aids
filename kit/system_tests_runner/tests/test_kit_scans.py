"""Kit-wide hygiene scans: Python 3.9 grammar, pipeline-lint, container-lint, first-party action
pins, README house sections, generic identifier rules and the repo's secrets scanner. Matched secret
values are never printed; a failure names the file, line and rule only."""
import ast
import codecs
import json
import re
import subprocess
import sys
import unittest
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import _find_registry, resolve  # noqa: E402

REGISTRY = _find_registry(HERE)
ROOT = REGISTRY.parent
RUNNER_FOLDER = HERE.parent  # this module's own folder, whatever its registry name
SKIP_MODULES = {"project-forge"}
SKIP_PARTS = {"__pycache__", "node_modules"}
PINS = {  # verified against the upstream tags
    "actions/checkout": ("3d3c42e5aac5ba805825da76410c181273ba90b1", "v7.0.1"),
    "actions/cache": ("1bd1e32a3bdc45362d1e726936510720a7c30a57", "v4.2.0"),
    "actions/setup-python": ("a26af69be951a213d495a4c3e4e4022e16d87065", "v5.6.0"),
    "actions/upload-artifact": ("ea165f8d65b6e75b540449e92b4886f43607fa02", "v4.6.2"),
}
# Sector-specific vocabulary the kit must not contain. Stored rot13 so this list does not itself
# put those words in the kit; decode with codecs.decode(s, "rot13").
INDUSTRY = re.compile(r"\b(" + codecs.decode(r"cunezn\j*|ovbgrpu\j*|pyvavpny\j*|cngvragf?|sqn|tkc|uvcnn|qehtf?|gevnyf?|urnygupner", "rot13") + r")\b", re.I)
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
# reserved or obviously synthetic mail domains (RFC 2606 / 6761) and cloud service-account suffixes
EMAIL_OK = re.compile(r"(^|\.)(example(\.(com|org|net))?|test|invalid|localhost|gserviceaccount\.com)$", re.I)
NOT_EMAIL = re.compile(r"\.(png|jpg|svg|gif)$|@\d", re.I)
ARN_ACCT = re.compile(r"arn:aws[a-z0-9-]*:[a-z0-9-]*:[a-z0-9*-]*:(\d{12}):")


def scanned_modules():
    """Module name -> folder for everything this suite scans, read from registry.json so the scan
    follows modules wherever they live: the kit modules (manifest marked "forge": true) except
    project-forge, plus this integration module. A manifest that cannot be read still counts as a kit
    module, so a broken one cannot drop out of the scan."""
    out = {}
    for name, entry in sorted(json.loads(REGISTRY.read_text(encoding="utf-8"))["modules"].items()):
        folder = ROOT / entry["path"]
        try:
            kit = json.loads((folder / "module.json").read_text(encoding="utf-8")).get("forge") is True
        except (OSError, ValueError, AttributeError):
            kit = True
        if (kit and name not in SKIP_MODULES) or folder.resolve() == RUNNER_FOLDER:
            out[name] = folder
    return out


MODULES = scanned_modules()


def owner(p):
    """(module name, path inside that module) for a scanned file."""
    for name, folder in MODULES.items():
        try:
            return name, p.relative_to(folder)
        except ValueError:
            continue
    raise ValueError("%s is not in a scanned module" % p)


def files(pattern="*"):
    for name, folder in MODULES.items():
        for p in sorted(folder.rglob(pattern)):
            if p.is_file() and not (SKIP_PARTS & set(p.relative_to(folder).parts)):
                yield p


def rel(p):
    """module-name/path-inside-module: the module's name, not its folder, so findings read the same
    wherever the module lives."""
    name, inside = owner(p)
    return "%s/%s" % (name, inside.as_posix())


def is_test_path(p):
    return bool({"tests", "fixtures"} & set(owner(p)[1].parts))


def fake_account(a):
    return len(set(a)) == 1 or a in ("123456789012", "210987654321") or a.startswith("0000")


class KitScans(unittest.TestCase):
    def test_scan_covers_every_registered_kit_module(self):
        self.assertIn(RUNNER_FOLDER, [f.resolve() for f in MODULES.values()])
        self.assertGreater(len(MODULES), 60)  # 69 kit modules - project-forge + integration today
        missing = [name for name, folder in MODULES.items() if not folder.is_dir()]
        self.assertEqual(missing, [], "registered but missing: the scan would shrink silently")

    def test_python_39_grammar(self):
        bad = []
        for p in files("*.py"):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ast.parse(p.read_text(encoding="utf-8"), filename=rel(p), feature_version=(3, 9))
            except SyntaxError as e:
                bad.append(f"{rel(p)}:{e.lineno} {e.msg}")
        self.assertEqual(bad, [])

    def test_pipeline_lint(self):
        lint = resolve("pipeline-lint", start=HERE) / "pipeline_lint.py"
        pipes = [p for p in files() if not is_test_path(p)
                 and (re.search(r"\.ya?ml$", p.name) or p.name.startswith("Jenkinsfile"))
                 and not {"k8s", "compose", "ISSUE_TEMPLATE"} & set(p.parts)]
        steps = [p for p in pipes if p.name == "record-step.yml"]  # step templates, no trigger block
        out = subprocess.run([sys.executable, "-B", str(lint), "--format", "json"]
                             + [str(p) for p in pipes if p not in steps],
                             capture_output=True, text=True, cwd=str(ROOT))
        findings = json.loads(out.stdout or "[]")
        for p in steps:
            kind = p.parent.name
            o = subprocess.run([sys.executable, "-B", str(lint), "--format", "json", "--kind", kind, str(p)],
                               capture_output=True, text=True, cwd=str(ROOT))
            findings += json.loads(o.stdout or "[]")
        # The only accepted finding: an image pinned to a digest PLACEHOLDER that each estate fills in.
        left = [f for f in findings if not (f["rule"] == "GL002" and ("__PIN_DIGEST__" in f["message"]
                                                                       or "<digest>" in f["message"]))]
        self.assertEqual(left, [], "\n".join(f"{f['path']}:{f['line']} {f['rule']} {f['message']}" for f in left))

    def test_container_lint(self):
        lint = resolve("container-kit", start=HERE) / "container_lint.py"
        dockerfiles = [str(p) for p in files("Dockerfile*") if not is_test_path(p) and p.suffix != ".dockerignore"]
        self.assertTrue(dockerfiles)
        out = subprocess.run([sys.executable, "-B", str(lint), "--allow-placeholder-digest"] + dockerfiles,
                             capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_action_pins(self):
        uses = re.compile(r"""uses:\s*['"]?(actions/[\w.-]+)@([^\s'"]+)(?:\s*#\s*(\S+))?""")
        for p in files():
            if is_test_path(p) or p.suffix not in (".yml", ".yaml", ".py"):
                continue
            for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for m in uses.finditer(line):
                    with self.subTest(file=rel(p), line=n):
                        self.assertIn(m.group(1), PINS, f"{m.group(1)} has no verified pin; flag it, do not guess")
                        self.assertEqual((m.group(2), m.group(3)), PINS[m.group(1)])

    def test_readme_house_sections(self):
        for name, d in MODULES.items():
            if d.resolve() == RUNNER_FOLDER:
                continue
            with self.subTest(module=name):
                text = (d / "README.md").read_text(encoding="utf-8")
                heads = [h.strip().lower() for h in re.findall(r"^#{2,3}\s+(.+)$", text, re.M)]
                for s in ("why", "usage", "inputs", "output", "notes"):
                    self.assertTrue(any(h.startswith(s) for h in heads), f"README lacks '## {s}'")
                self.assertIn("**Technology:**", text)

    def test_generic_identifiers(self):
        problems = []
        for p in files():
            if p.suffix in (".zip", ".tar", ".png", ".gz", ".pyc"):
                continue
            raw = p.read_bytes()
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", errors="replace")
            for m in INDUSTRY.finditer(text):
                problems.append(f"{rel(p)}: industry term")
            for m in EMAIL.finditer(text):
                if not EMAIL_OK.search(m.group(1)) and not NOT_EMAIL.search(m.group(0)):
                    problems.append(f"{rel(p)}: email domain {m.group(1)}")
            for a in ARN_ACCT.findall(text):
                if not fake_account(a):
                    problems.append(f"{rel(p)}: non-test AWS account id in an ARN")
        self.assertEqual(sorted(set(problems)), [])

    def test_secrets_scan_only_fake_fixtures(self):
        scanner = resolve("secrets-scan", start=HERE) / "secrets_scan.py"
        out = subprocess.run([sys.executable, "-B", str(scanner), "--scan"]
                             + [str(folder) for folder in MODULES.values()],
                             capture_output=True, text=True, cwd=str(ROOT))
        allowed = re.compile(r"(^|/)(tests|fixtures|example)/|\.example\.json$|(^|/)(README|SCHEMA)\.md$"
                             r"|^redact/redact\.py$|^secret-adapter/secret_adapter\.py$")
        bad = []
        for line in out.stdout.splitlines() + out.stderr.splitlines():
            m = re.match(r"(.+?):(\d+): secret \[([^\]]+)\]", line.strip())
            if not m:
                continue
            path = Path(m.group(1))
            if not path.is_absolute():
                path = (Path.cwd() / path).resolve()
            try:
                r = rel(path.resolve())
            except ValueError:
                continue
            if m.group(3) == "aws-account-in-arn":
                textline = path.read_text(encoding="utf-8", errors="replace").splitlines()[int(m.group(2)) - 1]
                if all(fake_account(a) for a in ARN_ACCT.findall(textline)):
                    continue
            elif allowed.search(r):
                continue
            bad.append(f"{r}:{m.group(2)} [{m.group(3)}]")  # rule label only, never the value
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
