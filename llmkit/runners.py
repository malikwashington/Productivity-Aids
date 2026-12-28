"""Model transports.

A runner is any callable `runner(prompt: str, *, label: str = "") -> str` that sends
the prompt and returns the reply text. Everything else (prompt assembly,
parsing, validation, retries, writing results) lives in the caller, so swapping the
Claude CLI for an HTTP API, a local model or a test fake changes nothing else.
`label` names the call for logs and is not part of the prompt.

Privacy: `gated(runner, privacy=..., who=...)` is the one place a runner gets its privacy
rule. It loads the outbound-privacy decision (a redaction policy, or an explicit opt-out
with an approval_ref) when it wraps, so a missing decision raises before any prompt is
sent, and the returned runner redacts every prompt through it. A runner that leaves this
module is returned only through `gated(...)`; any runner added later (codex, agy, kimi) must
be too. The raw builders are private.

The gate's pass over the finished prompt is a backstop, not the mechanism. A caller that
embeds text in JSON or any other escaped format redacts the values first, with `.redact`
on the gated runner, and only then serializes: inside an escape such as `\\n` the
detectors' boundaries shift, so a value can slip through, or a replacement can cut an
escape in half and leave the document invalid.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from typing import Callable, Protocol

from ._kit import load_privacy

__all__ = ["Runner", "RunnerError", "claude_cli", "gated"]


class Runner(Protocol):
    def __call__(self, prompt: str, *, label: str = "") -> str: ...


class RunnerError(RuntimeError):
    """The transport failed: the process could not start, exited non-zero, or timed out."""


def gated(runner: Runner, *, privacy: dict | None, who: str) -> Runner:
    """`runner` behind the privacy gate: each prompt is redacted by the loaded decision
    before it reaches `runner`. `privacy` is `{"policy": <file or None>, "approval_ref": id}`;
    None, or a blank approval_ref, raises here, at wrap time. The result carries `.argv` when
    `runner` has one, plus `.approval_ref` and `.privacy_profile` for logs, and `.redact`, the
    gate's text rewrite.

    Redacting the finished prompt is a backstop. A caller that embeds text in JSON or another
    escaped format must call `.redact` on each value BEFORE serializing; after serializing,
    detector boundaries inside escapes shift and values leak or the document breaks."""
    gate = load_privacy(privacy, who=who)

    def gated_runner(prompt: str, *, label: str = "") -> str:
        return runner(gate.redact_text(prompt), label=label)

    if hasattr(runner, "argv"):
        gated_runner.argv = runner.argv
    gated_runner.redact = gate.redact_text
    gated_runner.approval_ref = gate.approval_ref
    gated_runner.privacy_profile = gate.profile()
    return gated_runner


def claude_cli(model: str | None = None, *, privacy: dict | None, timeout: float = 900,
               executable: str = "claude", extra_args: tuple = (),
               cwd: str | None = None, run: Callable = subprocess.run) -> Runner:
    """A runner that spawns one `claude --print` per call, with the prompt on stdin, behind
    `gated(..., privacy=privacy)`: it needs a privacy decision and sends the redacted prompt.

    The judge gets no tools: `--tools ""` removes every built-in tool and
    `--strict-mcp-config` with no `--mcp-config` loads no MCP servers. A model reading
    untrusted text cannot then read files, run commands or reach the network, whatever
    the text asks.

    The process runs in an empty temp directory by default so the calling project's
    CLAUDE.md is not loaded into the judge's context; your user-level CLAUDE.md still
    is. `--bare` would skip that too, but it requires ANTHROPIC_API_KEY auth, so pass
    it through `extra_args` only if you use an API key.

    `run` is the subprocess seam, so tests never reach the real binary."""
    raw = _claude_cli_raw(model, timeout=timeout, executable=executable,
                          extra_args=extra_args, cwd=cwd, run=run)
    return gated(raw, privacy=privacy, who="claude_cli")


def _claude_cli_raw(model, *, timeout, executable, extra_args, cwd, run) -> Runner:
    """The ungated `claude --print` runner; private so no public path skips the gate."""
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
