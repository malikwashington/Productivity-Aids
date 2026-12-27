"""Packs under packs/: each is {"name", "modules"}, modules sorted, every one in the registry."""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import resolve  # noqa: E402

PACKS = HERE.parents[2] / "packs"  # path-lint: allow packs/ is a data folder, not a module


class AiPack(unittest.TestCase):
    def pack(self):
        return json.loads((PACKS / "ai.json").read_text(encoding="utf-8"))

    def test_ai_pack_lists_the_split(self):
        pack = self.pack()
        self.assertEqual(set(pack), {"name", "modules"})
        self.assertEqual(pack["name"], "ai")
        self.assertEqual(pack["modules"], sorted(pack["modules"]))
        # "agentloop" is a file, not a module: llmkit holds agentloop.py, agent-loop is the module.
        self.assertEqual(pack["modules"], ["agent-loop", "injection-pack", "llm-audit", "llm-client",
                                           "llm-eval", "llmkit", "pricing", "prompt-registry",
                                           "promptcache", "spend", "structured-output"])
        self.assertTrue((resolve("llmkit", start=HERE) / "agentloop.py").is_file())
        for name in pack["modules"]:
            resolve(name, start=HERE)   # every listed module is in the registry


if __name__ == "__main__":
    unittest.main()
