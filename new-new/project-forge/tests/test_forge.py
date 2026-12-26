"""forge.py tests: discovery, plan, conflicts, new, verify, upgrade, add. Offline; a fake toolkit in a
temp folder, plus a plan-only pass over every shipped recipe against the real toolkit."""
import contextlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import forge  # noqa: E402

KIT_REGISTRY = forge.find_registry(HERE)
KITPATH = (KIT_REGISTRY.parent / json.loads(KIT_REGISTRY.read_text(encoding="utf-8"))["modules"]["registry"]["path"]
           / "_kitpath.py")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = forge.main([str(a) for a in argv])
    return rc, out.getvalue(), err.getvalue()


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def module(root: Path, name: str, contributes, files, version="0.1.0", category="foundation"):
    for rel, text in files.items():
        write(root / name / rel, text)
    write(root / name / "module.json", json.dumps({
        "name": name, "version": version, "category": category, "purpose": f"{name} for tests",
        "stacks": ["any"], "contributes": contributes, "forge": True}))


class ForgeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-test-"))
        self.kit = self.tmp / "kit"
        module(self.kit, "alpha", [
            {"from": "doc.md", "to": "docs/{{name|snake}}.md"},
            {"from": "runtime.tmpl", "to": "runtime.tmpl", "render": False},
            {"from": "wf.yml", "to": ".github/workflows/ci.yml", "vendor": "github"},
            {"from": "wf.yml", "to": ".gitlab-ci.yml", "vendor": "gitlab"},
            {"from": "only.py", "to": "src/only.py", "stacks": ["python"]},
            {"from": "only.js", "to": "src/only.js", "stacks": ["node"]},
            {"from": "shared.txt", "to": "shared.txt"},
            {"from": "ignore.txt", "to": ".gitignore"},
        ], {"doc.md": "# {{name}}\nowner: {{owner_role}}\n", "runtime.tmpl": "keep {{slot}} for later\n",
            "wf.yml": "group: ci-${{ github.ref }}\nname: {{name}}\n", "only.py": "print('{{name}}')\n",
            "only.js": "console.log(1)\n", "shared.txt": "alpha\n", "ignore.txt": "*.log\n"})
        module(self.kit, "beta", [{"from": "shared.txt", "to": "shared.txt"}], {"shared.txt": "beta\n"}, version="1.2.0")
        module(self.kit, "gamma", [{"from": "extra.txt", "to": "extra/{{name}}.txt"}], {"extra.txt": "added {{name}}\n"})
        module(self.kit, "broken", [{"from": "missing.txt", "to": "x"}], {}, category="not-a-category")
        write(self.kit / "garbage" / "module.json", "{not json")
        self.recipe = self.tmp / "recipe.json"
        self.write_recipe(["alpha"])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_recipe(self, modules, **extra):
        r = {"name": "test-recipe", "version": "0.1.0", "description": "a test recipe", "stack": "python",
             "targets": ["github"], "vars": {"owner_role": {"default": "tech-lead"}, "ticket": {"required": True}},
             "modules": modules,
             "files": [{"from": "templates/common/forge.gitignore", "to": ".gitignore", "merge": "append"}],
             "project": {"purpose": "{{name}} purpose", "components": [{"name": "{{name}}", "owner_role": "{{owner_role}}"}]}}
        r.update(extra)
        self.recipe.write_text(json.dumps(r), encoding="utf-8")

    def registry(self):
        """Register every module folder under the fake kit (rebuilt per call: tests add modules later)."""
        entries = {p.parent.name: {"path": f"kit/{p.parent.name}", "exports": {}, "depends_on": [],
                                   "optional_depends_on": []} for p in sorted(self.kit.glob("*/module.json"))}
        reg = self.tmp / "registry.json"
        reg.write_text(json.dumps({"version": 1, "modules": entries}), encoding="utf-8")
        return reg

    def forge(self, *argv):
        return run("--registry", self.registry(), *argv)

    def new(self, out="proj", *more):
        return self.forge("new", "--recipe", self.recipe, "--name", "my-app", "--var", "ticket=CHG-1",
                          "--out", self.tmp / out, "--apply", *more)


class Discovery(ForgeTestCase):
    def test_bad_manifests_are_reported_not_fatal(self):
        modules, bad = forge.discover(self.registry())
        self.assertEqual(sorted(modules), ["alpha", "beta", "gamma"])
        names = dict(bad)
        self.assertIn("category", " ".join(names["broken"]))
        self.assertIn("'from' not found", " ".join(names["broken"]))
        self.assertIn("invalid JSON", " ".join(names["garbage"]))
        rc, out, _ = self.forge("list")
        self.assertEqual(rc, 0)
        self.assertIn("invalid module.json (2)", out)

    def test_recipe_naming_a_broken_module_fails_closed(self):
        self.write_recipe(["broken"])
        rc, _, err = self.forge("plan", "--recipe", self.recipe, "--name", "my-app", "--var", "ticket=x")
        self.assertEqual(rc, 2)
        self.assertIn("module.json is invalid", err)


class Plan(ForgeTestCase):
    def plan(self, *more):
        return self.forge("plan", "--recipe", self.recipe, "--name", "my-app", "--var", "ticket=CHG-1", *more)

    def test_tree_sources_filters_and_templated_names(self):
        rc, out, err = self.plan()
        self.assertEqual(rc, 0, err)
        self.assertIn("docs/my_app.md", out)
        self.assertIn("<- alpha:doc.md", out)
        self.assertIn(".github/workflows/ci.yml", out)
        self.assertNotIn(".gitlab-ci.yml", out)          # vendor not targeted
        self.assertIn("src/only.py", out)
        self.assertNotIn("src/only.js", out)             # other stack
        self.assertIn("alpha:ignore.txt + project-forge:templates/common/forge.gitignore", out)  # merge append
        self.assertIn("project.json", out)

    def test_conflict_is_an_error(self):
        self.write_recipe(["alpha", "beta"])
        rc, _, err = self.plan()
        self.assertEqual(rc, 2)
        self.assertIn("conflict: shared.txt is written by alpha:shared.txt and beta:shared.txt", err)

    def test_conflict_resolved_by_override(self):
        self.write_recipe(["alpha", {"module": "beta", "files": [{"from": "shared.txt", "to": "shared.txt", "merge": "append"}]}])
        self.assertEqual(self.plan()[0], 0)
        self.write_recipe(["alpha", {"module": "beta", "exclude": ["shared.txt"]}])
        self.assertEqual(self.plan()[0], 0)

    def test_project_json_collision_is_a_conflict(self):
        module(self.kit, "delta", [{"from": "p.json", "to": "project.json"}], {"p.json": "{}"})
        self.write_recipe(["alpha", "delta"])
        rc, _, err = self.plan()
        self.assertEqual(rc, 2)
        self.assertIn("conflict: project.json", err)

    def test_missing_required_and_undeclared_vars(self):
        rc, _, err = self.forge("plan", "--recipe", self.recipe, "--name", "my-app")
        self.assertEqual(rc, 2)
        self.assertIn("'ticket' is required", err)
        rc, _, err = self.plan("--var", "nope=1")
        self.assertEqual(rc, 2)
        self.assertIn("--var nope", err)

    def test_bad_name(self):
        rc, _, err = self.forge("plan", "--recipe", self.recipe, "--name", "My App", "--var", "ticket=x")
        self.assertEqual(rc, 2)

    def test_unknown_variable_in_a_module_file_writes_nothing(self):
        write(self.kit / "alpha" / "doc.md", "{{name}} {{undeclared_thing}}\n")
        rc, _, err = self.new()
        self.assertEqual(rc, 2)
        self.assertIn("undeclared_thing", err)
        self.assertFalse((self.tmp / "proj").exists())


class NewVerifyUpgradeAdd(ForgeTestCase):
    def test_preview_writes_nothing(self):
        rc, out, _ = self.forge("new", "--recipe", self.recipe, "--name", "my-app", "--var", "ticket=x", "--out", self.tmp / "p")
        self.assertEqual(rc, 0)
        self.assertIn("preview only", out)
        self.assertFalse((self.tmp / "p").exists())

    def test_new_writes_files_manifest_and_project_json(self):
        rc, _, err = self.new()
        self.assertEqual(rc, 0, err)
        p = self.tmp / "proj"
        self.assertEqual((p / "runtime.tmpl").read_bytes(), b"keep {{slot}} for later\n")    # render: false
        self.assertEqual((p / ".github/workflows/ci.yml").read_text(), "group: ci-${{ github.ref }}\nname: my-app\n")
        self.assertEqual((p / ".gitignore").read_text().splitlines()[0], "*.log")
        m = json.loads((p / ".forge/manifest.json").read_text())
        self.assertEqual(m["recipe"]["name"], "test-recipe")
        self.assertEqual(m["toolkit"]["modules"], {"alpha": "0.1.0"})
        self.assertEqual(len(m["files"]["docs/my_app.md"]["sha256"]), 64)
        proj = json.loads((p / "project.json").read_text())
        self.assertEqual((proj["name"], proj["stack"]), ("my-app", "python"))
        self.assertEqual(proj["modules"], [{"name": "alpha", "version": "0.1.0"}])
        self.assertEqual(proj["components"][0]["owner_role"], "tech-lead")
        rc, _, err = self.new()
        self.assertEqual(rc, 2)                                    # non-empty out without --force
        self.assertIn("not empty", err)
        self.assertEqual(self.new("proj", "--force")[0], 0)

    def test_verify_clean_then_hand_edit_and_missing(self):
        self.new()
        p = self.tmp / "proj"
        rc, out, _ = self.forge("verify", "--project", p)
        self.assertEqual(rc, 0, out)
        self.assertIn("verify: clean", out)
        (p / "docs/my_app.md").write_text("edited\n")
        (p / "shared.txt").unlink()
        rc, out, _ = self.forge("verify", "--project", p)
        self.assertEqual(rc, 1)
        self.assertIn("hand-edited       docs/my_app.md", out)
        self.assertIn("missing           shared.txt", out)

    def test_upgrade_refreshes_only_untouched_files(self):
        self.new()
        p = self.tmp / "proj"
        (p / "src/only.py").write_text("# mine\n")                             # hand edit
        write(self.kit / "alpha" / "only.py", "print('v2 {{name}}')\n")         # toolkit changes both
        write(self.kit / "alpha" / "doc.md", "# {{name}} v2\n")
        rc, out, _ = self.forge("verify", "--project", p)
        self.assertEqual(rc, 1)
        self.assertIn("upstream-changed  docs/my_app.md", out)
        self.assertIn("hand-edited       src/only.py", out)
        rc, out, _ = self.forge("upgrade", "--project", p)
        self.assertIn("preview only", out)
        self.assertEqual((p / "docs/my_app.md").read_text(), "# my-app\nowner: tech-lead\n")
        rc, out, _ = self.forge("upgrade", "--project", p, "--apply")
        self.assertEqual(rc, 0)
        self.assertIn("update", out)
        self.assertIn("skip (hand-edited; toolkit also changed)", out)
        self.assertEqual((p / "docs/my_app.md").read_text(), "# my-app v2\n")
        self.assertEqual((p / "src/only.py").read_text(), "# mine\n")
        rc, out, _ = self.forge("verify", "--project", p)
        self.assertNotIn("docs/my_app.md", out)
        self.assertIn("hand-edited       src/only.py", out)

    def test_upgrade_creates_new_upstream_files(self):
        self.new()
        p = self.tmp / "proj"
        self.write_recipe(["alpha", "gamma"])
        self.assertEqual(self.forge("verify", "--project", p)[0], 0)   # the stored copy is the default
        _, out, _ = self.forge("verify", "--project", p, "--recipe", self.recipe)
        self.assertIn("new-upstream", out)
        self.forge("upgrade", "--project", p, "--recipe", self.recipe, "--apply")
        self.assertTrue((p / "extra/my-app.txt").is_file())
        self.assertEqual(self.forge("verify", "--project", p)[0], 0)   # the stored copy was refreshed

    def test_add_module(self):
        self.new()
        p = self.tmp / "proj"
        rc, out, _ = self.forge("add", "gamma", "--project", p)
        self.assertIn("preview only", out)
        self.assertFalse((p / "extra/my-app.txt").exists())
        rc, out, err = self.forge("add", "gamma", "--project", p, "--apply")
        self.assertEqual(rc, 0, err)
        self.assertEqual((p / "extra/my-app.txt").read_text(), "added my-app\n")
        proj = json.loads((p / "project.json").read_text())
        self.assertIn({"name": "gamma", "version": "0.1.0"}, proj["modules"])
        m = json.loads((p / ".forge/manifest.json").read_text())
        self.assertEqual(m["added_modules"], ["gamma"])
        self.assertEqual(self.forge("verify", "--project", p)[0], 0)
        self.assertEqual(self.forge("add", "gamma", "--project", p, "--apply")[0], 2)   # already there

    def test_add_conflicting_module_is_refused(self):
        self.new()
        rc, _, err = self.forge("add", "beta", "--project", self.tmp / "proj", "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("conflict: shared.txt", err)

    def test_not_a_forge_project(self):
        (self.tmp / "plain").mkdir()
        rc, _, err = self.forge("verify", "--project", self.tmp / "plain")
        self.assertEqual(rc, 2)


class ProjectRegistry(ForgeTestCase):
    """forge writes registry.json at the project root from where each module's files land."""

    def setUp(self):
        super().setUp()
        kitpath = KITPATH.read_text(encoding="utf-8")
        module(self.kit, "flat", [{"from": "flat.py", "to": "tools/flat.py"},
                                  {"from": "flat.json", "to": "tools/flat.json"}],
               {"flat.py": "from _kitpath import resolve\n", "flat.json": "{}\n", "_kitpath.py": kitpath})
        module(self.kit, "nested", [{"from": "nested.py", "to": "tools/nested/nested.py"},
                                    {"from": "doc.md", "to": "docs/nested.md"}],
               {"nested.py": "import _kitpath\n", "doc.md": "# nested\n", "_kitpath.py": kitpath})
        self.deps = {"flat": {"depends_on": ["nested", "absent"], "optional_depends_on": ["gone"],
                              "exports": {"cli": "flat.py", "cfg": "flat.json"}},
                     "nested": {"depends_on": [], "optional_depends_on": ["flat", "missing"],
                                "exports": {"cli": "nested.py", "docs": "doc.md"}}}

    def registry(self):
        reg = super().registry()
        data = json.loads(reg.read_text(encoding="utf-8"))
        for name, extra in self.deps.items():
            data["modules"][name].update(extra)
        reg.write_text(json.dumps(data), encoding="utf-8")
        return reg

    def test_registry_follows_where_files_land(self):
        self.write_recipe(["flat", "nested"])
        rc, _, err = self.new()
        self.assertEqual(rc, 0, err)
        p = self.tmp / "proj"
        text = (p / "registry.json").read_text(encoding="utf-8")
        reg = json.loads(text)
        self.assertEqual(text, json.dumps(reg, indent=2, sort_keys=True) + "\n")
        self.assertEqual(reg["version"], 1)
        self.assertEqual(reg["modules"]["flat"], {
            "path": "tools", "exports": {"cli": "flat.py", "cfg": "flat.json"},
            "depends_on": ["nested"], "optional_depends_on": []})
        self.assertEqual(reg["modules"]["nested"], {
            "path": "tools/nested", "exports": {"cli": "nested.py"},
            "depends_on": [], "optional_depends_on": ["flat"]})
        m = json.loads((p / ".forge/manifest.json").read_text())
        self.assertIn("registry.json", m["files"])
        self.assertEqual(self.forge("verify", "--project", p)[0], 0)

    def test_kitpath_is_copied_next_to_each_importer(self):
        self.write_recipe(["flat", "nested"])
        self.assertEqual(self.new()[0], 0)
        p = self.tmp / "proj"
        for folder in ("tools", "tools/nested"):
            self.assertEqual((p / folder / "_kitpath.py").read_bytes(),
                             KITPATH.read_bytes())
        self.assertFalse((p / "docs" / "_kitpath.py").exists())

    def test_generated_module_resolves_its_sibling_in_the_project(self):
        self.write_recipe(["flat", "nested"])
        self.assertEqual(self.new()[0], 0)
        p = self.tmp / "proj"
        sys.path.insert(0, str(p / "tools"))
        self.addCleanup(sys.path.remove, str(p / "tools"))
        spec = importlib.util.spec_from_file_location("proj_kitpath", str(p / "tools" / "_kitpath.py"))
        kp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(kp)
        self.assertEqual(kp.resolve("nested", "cli", start=p / "tools"), (p / "tools/nested/nested.py").resolve())
        self.assertEqual(kp.resolve("flat", start=p / "tools/nested"), (p / "tools").resolve())

    def test_add_brings_its_dependencies_and_registers_them(self):
        self.write_recipe(["gamma"])
        self.assertEqual(self.new()[0], 0)
        p = self.tmp / "proj"
        self.assertNotIn("flat", json.loads((p / "registry.json").read_text())["modules"])
        rc, _, err = self.forge("add", "flat", "--project", p, "--apply")
        self.assertEqual(rc, 0, err)
        reg = json.loads((p / "registry.json").read_text())["modules"]
        self.assertEqual(reg["flat"]["depends_on"], ["nested"])
        self.assertEqual(reg["nested"]["path"], "tools/nested")
        self.assertTrue((p / "tools/flat.py").is_file())
        self.assertTrue((p / "tools/nested/nested.py").is_file())      # the dependency's files, on disk
        self.assertEqual(self.forge("verify", "--project", p)[0], 0)

    def test_add_updates_the_registry(self):
        self.write_recipe(["nested"])
        self.assertEqual(self.new()[0], 0)
        p = self.tmp / "proj"
        # nested optionally depends on flat, so flat is copied whole as a dependency, not recipe-named
        reg = json.loads((p / "registry.json").read_text())["modules"]
        self.assertEqual(reg["flat"]["path"], "tools/flat")
        self.assertEqual(reg["nested"]["optional_depends_on"], ["flat"])
        rc, _, err = self.forge("add", "gamma", "--project", p, "--apply")
        self.assertEqual(rc, 0, err)
        reg = json.loads((p / "registry.json").read_text())["modules"]
        self.assertEqual(reg["nested"]["path"], "tools/nested")
        self.assertIn("flat", reg)
        self.assertEqual(self.forge("verify", "--project", p)[0], 0)


class ShippedRecipes(unittest.TestCase):
    """Every shipped recipe validates and renders against the real toolkit (plan only, nothing written)."""

    def test_every_recipe_plans_cleanly(self):
        names = sorted(p.stem for p in (HERE / "recipes").glob("*.json"))
        self.assertEqual(names, ["agent-tool-mcp", "api-node", "api-python", "data-pipeline", "rag-app", "static-docs"])
        for name in names:
            rc, out, err = run("plan", "--recipe", name, "--name", "demo-app")
            self.assertEqual(rc, 0, f"{name}: {err}")
            self.assertIn("conflicts: 0", out)

    def test_custom_recipe_example_plans(self):
        rc, out, err = run("plan", "--recipe", HERE / "project-forge.example.json", "--name", "demo-app")
        self.assertEqual(rc, 0, err)


if __name__ == "__main__":
    unittest.main()
