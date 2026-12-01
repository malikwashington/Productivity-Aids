"""Model transports, and pulling a JSON answer out of a model's reply.

A runner is any callable `runner(prompt: str, *, label: str = "") -> str` that sends
the prompt unchanged and returns the reply text. Everything else (prompt assembly,
parsing, validation, retries, writing results) lives in the caller, so swapping the
Claude CLI for an HTTP API, a local model or a test fake changes nothing else.
`label` names the call for logs and is not part of the prompt.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from typing import Callable, Protocol

__all__ = ["Runner", "RunnerError", "claude_cli", "extract_json"]


class Runner(Protocol):
    def __call__(self, prompt: str, *, label: str = "") -> str: ...


class RunnerError(RuntimeError):
    """The transport failed: the process could not start, exited non-zero, or timed out."""


def claude_cli(model: str | None = None, *, timeout: float = 900,
               executable: str = "claude", extra_args: tuple = (),
               cwd: str | None = None, run: Callable = subprocess.run) -> Runner:
    """A runner that spawns one `claude --print` per call, with the prompt on stdin.

    The judge gets no tools: `--tools ""` removes every built-in tool and
    `--strict-mcp-config` with no `--mcp-config` loads no MCP servers. A model reading
    untrusted text cannot then read files, run commands or reach the network, whatever
    the text asks.

    The process runs in an empty temp directory by default so the calling project's
    CLAUDE.md is not loaded into the judge's context; your user-level CLAUDE.md still
    is. `--bare` would skip that too, but it requires ANTHROPIC_API_KEY auth, so pass
    it through `extra_args` only if you use an API key.

    `run` is the subprocess seam, so tests never reach the real binary."""
    exe = shutil.which(executable) or executable
    argv = [exe, "--print", "--output-format", "text",
            "--tools", "", "--strict-mcp-config"]
    if model:
        argv += ["--model", model]
    argv += list(extra_args)

    def runner(prompt: str, *, label: str = "") -> str:
        workdir = cwd or tempfile.mkdtemp(prefix="llmkit-judge-")
        try:
            proc = run(argv, input=prompt, capture_output=True, text=True,
                       timeout=timeout, cwd=workdir)
        except FileNotFoundError as exc:
            raise RunnerError(f"{label}: cannot start {executable!r}; is it on PATH?") from exc
        except subprocess.TimeoutExpired as exc:
            raise RunnerError(f"{label}: no reply within {timeout}s") from exc
        if proc.returncode != 0:
            raise RunnerError(f"{label}: claude exited {proc.returncode}: "
                              f"{(proc.stderr or '').strip()[:500]}")
        return proc.stdout

    runner.argv = argv                     # for logging what will run
    return runner


def _match_object(text: str, start: int) -> int:
    """Index just past the `}` that closes the object opening at `start`, or -1 if the
    reply was cut off. Braces inside string literals do not count."""
    depth, in_str, esc = 0, False, False
    for j in range(start, len(text)):
        c = text[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j + 1
    return -1


def extract_json(text: str, envelope_key: str | None = None) -> dict | None:
    """The JSON object in a model reply that also contains prose or code fences.

    With `envelope_key`, anchors on `{"<key>"` first, because the first `{` in a reply
    is often an echoed schema or an example; falls back to the first `{`. Returns None
    when there is no complete object or it does not parse. The caller validates the
    shape."""
    if not isinstance(text, str):
        return None
    i = text.find('{"' + envelope_key + '"') if envelope_key else -1
    if i == -1:
        i = text.find("{")
    if i == -1:
        return None
    end = _match_object(text, i)
    if end == -1:
        return None
    try:
        obj = json.loads(text[i:end])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None
