from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from .._retry import retry
from .._timeout import resolve_timeout
from ._env import scrub_env
from ._errors import classify_cli_error, is_retryable
from ._extract import extract_bundle

# Static defense-in-depth deny list applied to the preflight planning run.
# Holds even if a caller passes a broader allowed_tools list.
_PREFLIGHT_SETTINGS: dict = {
    "permissions": {
        "deny": [
            "Read",
            "Write",
            "Edit",
            "NotebookEdit",
            "Bash",
            # File system access
            "WebFetch(file://*)",
            # Localhost (named)
            "WebFetch(http://localhost*)",
            "WebFetch(https://localhost*)",
            # IPv4 loopback (127.0.0.0/8 subnet)
            "WebFetch(http://127.*)",
            "WebFetch(https://127.*)",
            # IPv6 loopback
            "WebFetch(http://[::1]*)",
            "WebFetch(https://[::1]*)",
            "WebFetch(http://::1*)",
            "WebFetch(https://::1*)",
            # IPv6 link-local (fe80::/10)
            "WebFetch(http://[fe80::*)",
            "WebFetch(https://[fe80::*)",
            "WebFetch(http://fe80::*)",
            "WebFetch(https://fe80::*)",
            # IPv6 unique local addresses (fc00::/7)
            "WebFetch(http://[fc00::*)",
            "WebFetch(https://[fc00::*)",
            "WebFetch(http://fc00::*)",
            "WebFetch(https://fc00::*)",
            "WebFetch(http://[fd00::*)",
            "WebFetch(https://[fd00::*)",
            "WebFetch(http://fd00::*)",
            "WebFetch(https://fd00::*)",
            # AWS metadata endpoint (169.254.169.254/32)
            "WebFetch(http://169.254.169.254*)",
            "WebFetch(https://169.254.169.254*)",
            # GCP metadata endpoints
            "WebFetch(http://metadata.google.internal*)",
            "WebFetch(https://metadata.google.internal*)",
            "WebFetch(http://metadata.internal*)",
            "WebFetch(https://metadata.internal*)",
        ],
    },
}


def run(
    prompt: str,
    *,
    allowed_tools: list[str],
    model: str | None = None,
    timeout: int | None = None,
) -> dict:
    # Pipe the prompt via stdin rather than positional argv so that prompts
    # beginning with "-" can never be misinterpreted as CLI flags. The `-p`
    # flag without a value tells claude to read the user message from stdin.
    with tempfile.TemporaryDirectory(prefix="ultra-plan-preflight-") as tmp:
        tmp_path = Path(tmp)
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps(_PREFLIGHT_SETTINGS), encoding="utf-8")

        cmd = [
            "claude",
            "-p",
            "--output-format",
            "json",
            "--settings",
            str(settings_file),
            "--allowedTools",
            ",".join(allowed_tools),
        ]
        if model:
            cmd.extend(["--model", model])

        env = scrub_env(os.environ)

        def _invoke() -> subprocess.CompletedProcess:
            return subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                check=True,
                env=env,
                cwd=tmp_path,
                timeout=resolve_timeout(timeout),
            )

        try:
            proc = retry(
                _invoke,
                is_retryable=lambda exc: isinstance(exc, subprocess.CalledProcessError)
                and is_retryable(exc),
            )
        except FileNotFoundError as e:
            raise RuntimeError(
                "claude CLI not found on PATH - install Claude Code"
            ) from e
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(
                f"claude CLI timed out after {e.timeout:.0f}s during preflight"
            ) from e
        except subprocess.CalledProcessError as e:
            raise classify_cli_error(e, cli_name="claude") from e

        try:
            envelope = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return extract_bundle(proc.stdout)
        text = _extract_assistant_text(envelope)
        return extract_bundle(text)


def _extract_assistant_text(envelope: object) -> str:
    if isinstance(envelope, dict):
        for key in ("result", "response", "text", "output", "content"):
            v = envelope.get(key)
            if isinstance(v, str) and v:
                return v
        if "messages" in envelope and isinstance(envelope["messages"], list):
            chunks: list[str] = []
            for m in envelope["messages"]:
                if isinstance(m, dict):
                    c = m.get("content")
                    if isinstance(c, str):
                        chunks.append(c)
                    elif isinstance(c, list):
                        for part in c:
                            if isinstance(part, dict) and isinstance(part.get("text"), str):
                                chunks.append(part["text"])
            if chunks:
                return "\n".join(chunks)
        keys = sorted(envelope.keys())
        raise RuntimeError(
            "Could not locate assistant text in claude envelope; "
            f"unknown shape with top-level keys: {keys}"
        )
    raise RuntimeError(
        f"Unexpected claude envelope type: {type(envelope).__name__}"
    )
