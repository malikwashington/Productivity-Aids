"""Kit-wide manifest contract: every module.json is valid, its paths exist, its contributes render
with project-forge's strict engine, no two entries collide, and contributed CI files only call
scripts that some module also contributes."""
import json
import re
import shlex
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import _find_registry, resolve  # noqa: E402
REQUIRED = ("name", "version", "category", "purpose", "entrypoints", "tests")
CATEGORIES = {"foundation", "security", "iac", "deploy", "data-quality", "data-sanitation",
              "data-segregation", "data-platform", "app", "ai", "workflow"}
ENTRY_STACKS = {"any", "python", "node", "dotnet", "java", "sql", "sh", "powershell", "terraform",
                "kubernetes", "docker", "airflow", "dbt", "linux", "windows", "github", "azure-devops",
                "gitlab", "jenkins", "aws", "azure", "gcp", "postgres", "snowflake", "databricks", "redshift"}
SCRIPT = re.compile(r"\.(py|ps1|sh|js|mjs)$")
# a project-relative script path inside a contributed file, e.g. tools/release-version/release.py
REF = re.compile(r"(?<![\w/.$-])((?:tools|ops|deploy|intake|ingest)/[\w.-]+(?:/[\w.-]+)*\.(?:py|ps1|sh|js))\b")
# references that are knowingly outside the kit (documented in the module README)
EXTERNAL_REFS = {"tools/github-issues/create_github_issues.py"}


def modules():
    """Every registered module marked `"forge": true`."""
    registry = _find_registry(HERE)
    entries = json.loads(registry.read_text(encoding="utf-8"))["modules"]
    out = []
    for name in sorted(entries):
        d = registry.parent / entries[name]["path"]
        manifest = json.loads((d / "module.json").read_text(encoding="utf-8"))
        if manifest.get("forge") is True:
            out.append(d)
    return out


def load(d):
    return json.loads((d / "module.json").read_text(encoding="utf-8"))


def expand(d, c):
    src = d / c["from"]
    if src.is_dir():
        return [(p, c["to"].rstrip("/") + "/" + p.relative_to(src).as_posix())
                for p in sorted(src.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    return [(src, c["to"])]


class ManifestTests(unittest.TestCase):
    def test_required_keys_name_category(self):
        for d in modules():
            with self.subTest(module=d.name):
                m = load(d)
                for k in REQUIRED:
                    self.assertIn(k, m, f"{d.name}: missing {k}")
                self.assertEqual(m["name"], d.name)
                self.assertIn(m["category"], CATEGORIES)
                self.assertRegex(m["version"], r"^\d+\.\d+\.\d+")

    def test_paths_exist(self):
        for d in modules():
            if d.name == "project-forge":
                continue
            m = load(d)
            for c in m.get("contributes", []):
                with self.subTest(module=d.name, src=c["from"]):
                    self.assertTrue((d / c["from"]).exists(), c["from"])
                    for s in c.get("stacks", ["any"]):
                        self.assertIn(s, ENTRY_STACKS, f"{d.name}: unknown entry stack {s}")
            for key, cmd in (m.get("entrypoints") or {}).items():
                with self.subTest(module=d.name, entrypoint=key):
                    scripts = [t for t in shlex.split(cmd) if SCRIPT.search(t)]
                    self.assertTrue(scripts, f"{d.name}.{key}: no script in {cmd!r}")
                    self.assertTrue((d / scripts[0]).is_file(), f"{d.name}.{key}: {scripts[0]} missing")

    def test_no_to_collisions(self):
        seen = {}
        for d in modules():
            for c in load(d).get("contributes", []):
                stacks = set(c.get("stacks", ["any"]))
                for _, to in expand(d, c):
                    for other_mod, other_stacks in seen.get(to, []):
                        clash = "any" in stacks or "any" in other_stacks or stacks & other_stacks
                        self.assertFalse(clash, f"{to}: {other_mod} and {d.name} both write it")
                    seen.setdefault(to, []).append((d.name, stacks))

    def test_contributed_script_refs_resolve(self):
        tos = set()
        for d in modules():
            for c in load(d).get("contributes", []):
                tos.update(to for _, to in expand(d, c))
        for d in modules():
            for c in load(d).get("contributes", []):
                for src, to in expand(d, c):
                    if not re.search(r"(\.ya?ml|Jenkinsfile[\w.]*|\.timer|\.service|crontab\.txt)$", to):
                        continue
                    text = src.read_text(encoding="utf-8", errors="replace")
                    for ref in set(REF.findall(text)) - EXTERNAL_REFS:
                        with self.subTest(module=d.name, file=to, ref=ref):
                            self.assertIn(ref, tos, f"{to} calls {ref}, which no module contributes")

    def test_renderable_contributes_parse(self):
        forge = resolve("project-forge", start=HERE) / "_template.py"
        sys.path.insert(0, str(forge.parent))
        try:
            import _template as T
        finally:
            sys.path.pop(0)

        def names(nodes, acc):
            for n in nodes:
                if isinstance(n, tuple):
                    acc.add(n[1].split(".")[0])
                elif isinstance(n, list):
                    acc.add(n[1].split(".")[0])
                    names(n[2], acc)
                    names(n[3], acc)
            return acc

        for d in modules():
            m = load(d)
            declared = set(m.get("vars") or {}) | {"this"}
            for c in m.get("contributes", []):
                with self.subTest(module=d.name, to=c["to"]):
                    used = names(T.parse(c["to"]), set())
                    self.assertFalse(used - declared, f"undeclared vars in to path: {used - declared}")
                if c.get("render") is False:
                    continue
                for src, _ in expand(d, c):
                    with self.subTest(module=d.name, file=src.relative_to(d).as_posix()):
                        text = src.read_text(encoding="utf-8")
                        used = {u for u in names(T.parse(text), set()) if not u.startswith("@")}
                        self.assertFalse(used - declared,
                                         f"{sorted(used - declared)} are not in vars; declare them or add render:false")

    def test_only_reasoned_drift_groups(self):
        """Each remaining byte-identical copy group has a reason in its owner's README or FORMAT.md."""
        cfg = json.loads((HERE.parent / "golden-drift.json").read_text(encoding="utf-8"))
        names = {g["name"] for g in cfg["drift"]["groups"]}
        self.assertEqual(names, {"kitpath", "libpath", "service-dockerignore"})
        for group in cfg["drift"]["groups"]:
            owner = group["canonical"].split(":", 1)[0]
            folder = resolve(owner, start=HERE)
            docs = "".join(p.read_text(encoding="utf-8") for p in (folder / "README.md", folder / "FORMAT.md")
                           if p.is_file())
            with self.subTest(group=group["name"], owner=owner):
                self.assertTrue(f"drift group `{group['name']}`" in docs,
                              f"{owner}'s README.md or FORMAT.md must say why the copies in drift group "
                              f"`{group['name']}` exist: add a sentence naming the group and its reason")


if __name__ == "__main__":
    unittest.main()
