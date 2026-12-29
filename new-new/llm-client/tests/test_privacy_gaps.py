"""Every gap that verification of the outbound-privacy move found and that had no test of its own.

`Rulings` pins behaviour a ruling chose, with the reason. `OpenGaps` holds what is not fixed: each test
asserts what a user would want and is an expected failure, so a fix shows up as an unexpected success.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import pickle
import py_compile
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_client as lc  # noqa: E402

POLICY = HERE / "fixtures" / "llm-policy.json"
OPT_OUT = {"mode": "live", "privacy": {"policy": None, "approval_ref": "D-1"}}
WITH_POLICY = {"mode": "mock", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
EMAIL = "alice.synthetic@example.test"
STUB_REDACT = ("class PolicyError(Exception): pass\nclass RedactError(Exception): pass\n"
               "def load_policy(path): return 'P'\n"
               "def redact_for(text, policy, destination): return text.upper(), {}\n")


SENT = []


def capturing_transport(method, url, headers, body, connect_s, read_s):
    """A module-level transport, so a Client that holds it pickles. Answers as anthropic and ollama do."""
    SENT.append(json.loads(body))
    reply = {"content": [{"type": "text", "text": "ok"}], "model": "m", "stop_reason": "end_turn",
             "usage": {"input_tokens": 1, "output_tokens": 1}, "message": {"content": "ok"}}
    return 200, {}, json.dumps(reply).encode("utf-8")


def run_main(argv):
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        return lc.main(argv), err.getvalue()


class Isolated(unittest.TestCase):
    """Each test gets its own lib caches, sys.modules and sys.path, and a scratch folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.modules_before = set(sys.modules)
        for patch in (mock.patch.dict(lc._LIBS, clear=True), mock.patch.dict(lc._FILE_LIBS, clear=True),
                      mock.patch.dict(sys.modules), mock.patch.object(sys, "path", list(sys.path))):
            patch.start()
            self.addCleanup(patch.stop)

    def resolve_to(self, lib, target):
        real = lc.resolve

        def resolve(name, *a, **kw):
            if name != lib:
                return real(name, *a, **kw)
            if isinstance(target, Exception):
                raise target
            return target
        patch = mock.patch.object(lc, "resolve", resolve)
        patch.start()
        self.addCleanup(patch.stop)

    def config_file(self, cfg):
        path = self.tmp / "config.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        return str(path)

    def copy_of_the_lib(self):
        source = lc.resolve("outbound-privacy", "outbound_privacy", start=lc.HERE)
        copy = self.tmp / "outbound_privacy.py"
        copy.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        (self.tmp / "_kitpath.py").write_text((source.parent / "_kitpath.py").read_text(encoding="utf-8"),
                                              encoding="utf-8")
        self.resolve_to("outbound-privacy", copy)
        return copy


class Rulings(Isolated):
    def test_message_content_goes_through_redact_counts(self):
        """First adversarial pass, F3, parked by ruling: the plan listed only `redact_text` for call
        sites, but the audit event records how many spans were replaced per label, so message content
        is redacted with `Gate.redact_counts` (which `redact_text` delegates to)."""
        events = []
        client = lc.Client(WITH_POLICY, mock_responder=lambda req, sha: req.messages[0]["content"],
                           audit=events.append)
        gate_class = type(client.privacy)
        with mock.patch.object(gate_class, "redact_counts", autospec=True,
                               side_effect=gate_class.redact_counts) as counts, \
                mock.patch.object(gate_class, "redact_text", autospec=True,
                                  side_effect=gate_class.redact_text) as text:
            reply = client.call(lc.Request("m", [{"role": "user", "content": f"mail {EMAIL}"}]))
        self.assertEqual(reply.text, "mail [EMAIL]")
        self.assertIn(f"mail {EMAIL}", [c.args[1] for c in counts.call_args_list])
        self.assertNotIn(f"mail {EMAIL}", [c.args[1] for c in text.call_args_list])
        self.assertEqual([e["redaction_counts"] for e in events if "redaction_counts" in e], [{"EMAIL": 1}])

    def test_a_client_that_sends_nothing_and_has_no_privacy_never_looks_for_the_lib(self):
        """First review, minor: the rule "no spec and nothing sent means no gate" is written in
        llm-client as well as in `load`. Kept, because a mock or replay run must work in a kit that
        does not hold the lib (the relocated-registry test); the two must give the same answer."""
        lib = lc._lib_file("outbound-privacy", "outbound_privacy")
        self.assertIsNone(lib.load(None, sends=False, base_dir=HERE, who="mode mock"))
        self.resolve_to("outbound-privacy", LookupError("unknown module 'outbound-privacy'"))
        for mode in ("mock", "replay"):
            with self.subTest(mode=mode):
                self.assertIsNone(lc.Client({"mode": mode}).privacy)
        with self.assertRaisesRegex(LookupError, "unknown module 'outbound-privacy'"):
            lc.Client(WITH_POLICY)                         # a spec is validated in every mode, so needs the lib
        with self.assertRaisesRegex(LookupError, "unknown module 'outbound-privacy'"):
            lc.Client({"mode": "live"})

    def test_the_lib_is_kept_per_file_and_content(self):
        """Round 4, ruling (a): only the lib's module object is shared, and by the file the client's
        registry names. The content is part of the key so that a changed file is executed again."""
        copy = self.copy_of_the_lib()
        first = lc.Client(OPT_OUT).privacy
        self.assertEqual(Path(sys.modules[type(first).__module__].__file__), copy)
        copy.write_text(copy.read_text(encoding="utf-8"), encoding="utf-8")      # rewritten, same content
        self.assertIs(type(lc.Client(OPT_OUT).privacy), type(first))
        copy.write_text(copy.read_text(encoding="utf-8") + "\nEDITED = True\n", encoding="utf-8")
        edited = lc.Client(OPT_OUT).privacy
        self.assertIsNot(type(edited), type(first))
        self.assertTrue(sys.modules[type(edited).__module__].EDITED)
        self.assertIs(sys.modules[type(first).__module__].Gate, type(first))     # the earlier module is kept
        self.assertEqual(len(lc._FILE_LIBS), 2)

    def test_a_missing_module_while_redact_imports_is_reported_as_at_15a6e0f(self):
        """Round 4, ruling (d): a LookupError redact raises for a module it needs passes through
        unchanged (round 3 had wrapped it), so `main` prints the old text and exits 2."""
        redact = self.tmp / "redact.py"
        redact.write_text("raise LookupError(\"unknown module 'column-classify'\")\n", encoding="utf-8")
        self.resolve_to("redact", redact)
        with self.assertRaises(LookupError) as cm:
            lc.Client(WITH_POLICY)
        self.assertNotIsInstance(cm.exception, lc.ConfigError)
        code, err = run_main(["ask", "hi", "--config", self.config_file(WITH_POLICY)])
        self.assertEqual(code, 2)
        self.assertEqual(err, "config error: a required module was not found: unknown module 'column-classify'\n")

    def test_a_lookup_error_while_the_lib_imports_is_a_config_error(self):
        """Round 3: anything a required lib raises while it is imported, a LookupError included, is
        ConfigError naming the lib (exit 2). The lib is new, so there is no older text to keep."""
        lib = self.tmp / "outbound_privacy.py"
        lib.write_text("raise LookupError('unknown module')\n", encoding="utf-8")
        self.resolve_to("outbound-privacy", lib)
        with self.assertRaisesRegex(lc.ConfigError, "required module 'outbound-privacy'.*LookupError: unknown module"):
            lc.Client(OPT_OUT)
        self.assertEqual(run_main(["hash", "hi", "--mode", "live"])[0], 2)

    def test_a_redact_export_without_a_py_suffix_loads_as_source(self):
        """Round 4, ruling (c): redact is loaded with an explicit source loader, so a registered
        export named without `.py` loads. At 15a6e0f Python found no loader for it and the run
        ended with an AttributeError (exit 1); no working configuration changes."""
        redact = self.tmp / "redact.v1"
        redact.write_text(STUB_REDACT, encoding="utf-8")
        self.resolve_to("redact", redact)
        self.assertEqual(lc.Client(WITH_POLICY).privacy.redact_text("ok"), "OK")
        self.assertEqual(run_main(["hash", "hi", "--config", self.config_file(WITH_POLICY)])[0], 0)


    def test_a_redact_export_compiled_to_pyc_is_refused(self):
        """Round 4, ruling (c), found by the last re-review: with an explicit source loader a
        registered export that is compiled bytecode is not Python source and is refused (exit 2).
        At 15a6e0f Python chose a bytecode loader by the `.pyc` suffix and it loaded. Kept: the
        registry names source files, and bytecode cannot be read by whoever reviews what redacts."""
        (self.tmp / "redact.py").write_text(STUB_REDACT, encoding="utf-8")
        compiled = self.tmp / "redact.pyc"
        py_compile.compile(str(self.tmp / "redact.py"), cfile=str(compiled), doraise=True)
        self.resolve_to("redact", compiled)
        with self.assertRaisesRegex(lc.ConfigError, "cannot load module file .*redact.pyc"):
            lc.Client(WITH_POLICY)
        self.assertNotIn("outbound_privacy_redact", set(sys.modules) - self.modules_before)
        code, err = run_main(["hash", "hi", "--config", self.config_file(WITH_POLICY)])
        self.assertEqual(code, 2)
        self.assertIn("cannot load module file", err)


class OpenGaps(Isolated):
    @unittest.expectedFailure
    def test_an_email_split_across_two_text_blocks_is_not_sent(self):
        """Open: the policy is applied to each text block on its own, and the wire scan joins blocks
        only for adapters that join them, so on the anthropic adapter "alice.synthetic@exa" +
        "mple.test" in two blocks of one message is sent as it is, and the model reads the address.
        Identical at 15a6e0f and outside this task, which moved the privacy decision without
        changing it. A user would want the call refused, as the other adapters refuse a split card."""
        halves = [{"type": "text", "text": "mail alice.synthetic@exa"}, {"type": "text", "text": "mple.test"}]
        sent = []

        def transport(method, url, headers, body, connect_s, read_s):
            sent.append(body)
            reply = {"content": [{"type": "text", "text": "ok"}], "model": "m", "stop_reason": "end_turn",
                     "usage": {"input_tokens": 1, "output_tokens": 1}}
            return 200, {}, json.dumps(reply).encode("utf-8")
        with mock.patch.dict(os.environ, {"LLM_TEST_KEY": "synthetic-key"}):
            client = lc.Client({"mode": "live", "provider": "anthropic", "api_key_env": "LLM_TEST_KEY",
                                "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}},
                               transport=transport, sleep=lambda s: None)
            try:
                client.call(lc.Request("m", [{"role": "user", "content": halves}]))
            except lc.ConfigError:
                return                                     # refused: what a user would want
        self.assertEqual(len(sent), 1, "the call neither refused nor reached the transport")
        texts = [block["text"] for block in json.loads(sent[0])["messages"][0]["content"]]
        self.assertNotIn(EMAIL, "".join(texts), "the split address was sent to the provider")

    @unittest.expectedFailure
    def test_a_bare_import_after_a_client_is_the_clients_gate_class(self):
        """Open: code that imports `outbound_privacy` by name after a Client was built gets a second
        module of the same file, so isinstance against its Gate is false. Round-4 ruling (a) forbids
        taking or registering the lib by its bare name; importing before the first Client shares it."""
        sys.modules.pop("outbound_privacy", None)
        client = lc.Client(OPT_OUT)
        sys.path.insert(0, str(lc.resolve("outbound-privacy", start=lc.HERE)))
        import outbound_privacy
        self.assertIsInstance(client.privacy, outbound_privacy.Gate)

    @unittest.expectedFailure
    def test_a_failed_import_of_a_required_package_leaves_sys_path_alone(self):
        """Open: `_lib` (pricing, spend, promptcache) puts the lib's folder on sys.path before the
        import and leaves it there when the import fails (round-3 re-review, minor, deferred)."""
        (self.tmp / "pricing").mkdir()
        (self.tmp / "pricing" / "__init__.py").write_text("raise RuntimeError('broken')\n", encoding="utf-8")
        self.resolve_to("pricing", self.tmp)
        sys.modules.pop("pricing", None)
        with self.assertRaises(lc.ConfigError):
            lc._lib("pricing")
        self.assertNotIn(str(self.tmp), sys.path)

    @unittest.expectedFailure
    def test_another_pricing_already_imported_does_not_override_the_registry(self):
        """Open: `_lib` imports pricing, spend and promptcache by bare name, so a module of that name
        imported earlier from elsewhere is used instead of the registry's (round-4 concern 3). It is
        the behaviour at 15a6e0f and outside this task, which moved only the privacy decision."""
        other = types.ModuleType("pricing")
        other.__file__ = "another-kit/pricing/__init__.py"
        sys.modules["pricing"] = other
        self.assertIsNot(lc._lib("pricing"), other)


class ParkedAtTheRoundCap(Isolated):
    """Reproduced by the final adversary pass and the last re-review at 26cfe6c, after the task's last
    fix round. A controller ruling parked them: not fixed here, each an expected failure."""

    def setUp(self):
        super().setUp()
        SENT.clear()
        self.addCleanup(SENT.clear)

    def test_a_shallow_copy_keeps_the_privacy_decision(self):
        """A Client owns its own copy of its config, so a caller who later sets the policy in its
        own "privacy" dict to None changes nothing: `copy.copy(client)` makes the decision again
        from the Client's copy and still redacts."""
        spec = {"policy": str(POLICY), "approval_ref": "D-1"}
        client = lc.Client({"mode": "live", "provider": "ollama", "privacy": spec}, transport=capturing_transport)
        spec["policy"] = None
        for each in (client, copy.copy(client)):
            each.call(lc.Request("m", [{"role": "user", "content": EMAIL}]))
        self.assertEqual([body["messages"][0]["content"] for body in SENT], ["[EMAIL]", "[EMAIL]"])

    @unittest.expectedFailure
    def test_a_subclass_with_slots_keeps_them_through_pickle(self):
        """Open (final adversary pass F2): `__getstate__` returns only `__dict__`, so a value held in a
        subclass's `__slots__` is dropped without a word by a pickle round trip; default pickling at
        15a6e0f kept it. Parked at the round cap by a controller ruling."""
        client = SlottedClient({"mode": "mock"})
        client.tenant = "tenant-a"
        self.assertEqual(getattr(pickle.loads(pickle.dumps(client)), "tenant", "<dropped>"), "tenant-a")

    @unittest.expectedFailure
    def test_two_loaded_copies_of_llm_client_share_one_gate_class(self):
        """Open (final adversary pass F3): the lib is kept per loaded copy of llm_client.py, and llmkit
        loads its own copy (`llmkit._kit.llm_client()`, by path, as `llmkit_llm_client`), so the same
        opt-out built through each has a different Gate class: isinstance is false and the two are
        unequal. At 15a6e0f both were equal dicts. Parked at the round cap by a controller ruling."""
        spec = importlib.util.spec_from_file_location("llmkit_llm_client", str(lc.HERE / "llm_client.py"))
        second = importlib.util.module_from_spec(spec)      # what llmkit._kit.llm_client() does
        sys.modules[spec.name] = second
        spec.loader.exec_module(second)
        a, b = lc.Client(OPT_OUT).privacy, second.Client(OPT_OUT).privacy
        self.assertIsInstance(a, type(b))
        self.assertEqual(a, b)

    def test_pickled_state_with_an_unknown_mode_and_no_privacy_does_not_send(self):
        """`__setstate__` runs the constructor's mode check before it loads privacy, so state edited
        to `mode="Live"` with no "privacy" is refused when it is unpickled, as a construction
        refuses that mode, and nothing is sent."""
        with mock.patch.dict(os.environ, {"LLM_TEST_KEY": "synthetic-key"}):
            client = lc.Client({"mode": "live", "provider": "anthropic", "api_key_env": "LLM_TEST_KEY",
                                "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}},
                               transport=capturing_transport, sleep=NO_SLEEP)
            with self.assertRaisesRegex(lc.ConfigError, "mode must be"):
                lc.Client(dict(client.cfg, mode="Live"))        # what a construction says
            client.__dict__["mode"] = "Live"                    # the bytes an edit of the pickled state gives
            del client.cfg["privacy"]
            blob = pickle.dumps(client)
            try:
                pickle.loads(blob).call(lc.Request("m", [{"role": "user", "content": f"mail {EMAIL}"}]))
            except lc.ConfigError:
                return                                          # refused: what a user would want
        self.assertNotIn(EMAIL, json.dumps(SENT), "the edited state sent the prompt unredacted")


class EveryRebuildTrustsOnlyTheClientsOwnConfig(Isolated):
    """The class rule behind the two tests above: every path that builds or rebuilds a Client (the
    constructor, `copy.copy`, `copy.deepcopy`, pickle) decides from the Client's own config and
    checks the mode as the constructor does."""

    def setUp(self):
        super().setUp()
        SENT.clear()
        self.addCleanup(SENT.clear)

    def rebuilds(self, client):
        return {"copy": copy.copy(client), "deepcopy": copy.deepcopy(client),
                "pickle": pickle.loads(pickle.dumps(client))}

    def test_a_change_to_the_callers_dict_reaches_no_rebuild(self):
        config = {"mode": "live", "provider": "ollama",
                  "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
        client = lc.Client(config, transport=capturing_transport)
        config["privacy"]["policy"] = None
        config["privacy"] = {"policy": None, "approval_ref": "D-2"}
        self.assertEqual(client.cfg["privacy"], {"policy": str(POLICY), "approval_ref": "D-1"})
        for how, each in self.rebuilds(client).items():
            with self.subTest(how=how):
                SENT.clear()
                each.call(lc.Request("m", [{"role": "user", "content": EMAIL}]))
                self.assertEqual(SENT[0]["messages"][0]["content"], "[EMAIL]")

    def test_the_client_shares_no_dict_or_list_with_the_callers_config(self):
        config = {"mode": "mock", "privacy": {"policy": None, "approval_ref": "D-1"},
                  "extra": {"nested": [{"k": 1}]}}
        client = lc.Client(config)
        config["extra"]["nested"][0]["k"] = 2
        config["extra"]["nested"].append("x")
        self.assertEqual(client.cfg["extra"], {"nested": [{"k": 1}]})

    def test_a_nested_change_to_the_callers_config_after_construction_is_not_seen(self):
        """Ruling (re-review O2, final review): the constructor takes a private deep copy, so
        `cfg["extra_headers"]["X-Token"] = "two"` after building the Client does not reach it. Deliberate:
        a privacy decision (policy, approval_ref) must not change under a live client; to change the
        configuration, build a new Client."""
        cfg = {"mode": "mock", "extra_headers": {"X-Token": "one"},
               "privacy": {"policy": None, "approval_ref": "D-1"}}
        client = lc.Client(cfg)
        cfg["extra_headers"]["X-Token"] = "two"
        self.assertEqual(client.cfg["extra_headers"], {"X-Token": "one"})
        self.assertEqual(lc.Client(cfg).cfg["extra_headers"], {"X-Token": "two"})

    def test_a_live_object_in_the_config_is_kept_as_given(self):
        events = []
        client = lc.Client({"mode": "mock", "privacy": {"policy": None, "approval_ref": "D-1"},
                            "audit": events.append})
        self.assertEqual(client.audit, events.append)

    def test_every_rebuild_refuses_a_mode_the_constructor_refuses(self):
        client = lc.Client({"mode": "live", "provider": "ollama",
                            "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}},
                           transport=capturing_transport)
        for mode in ("Live", "", None, "LIVE "):
            client.__dict__["mode"] = mode
            for how, rebuild in (("copy", copy.copy), ("deepcopy", copy.deepcopy),
                                 ("pickle", lambda c: pickle.loads(pickle.dumps(c)))):
                with self.subTest(mode=mode, how=how):
                    with self.assertRaisesRegex(lc.ConfigError, "mode must be"):
                        rebuild(client)
        self.assertEqual(SENT, [])


class SlottedClient(lc.Client):
    __slots__ = ("tenant",)


def NO_SLEEP(seconds):
    return None


if __name__ == "__main__":
    unittest.main()
