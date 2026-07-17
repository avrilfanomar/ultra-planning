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

# Strict preflight config. opencode discovers config in the working dir / git
# root, so we drop this into the sandbox tempdir and run from there.
# `allowed_tools` from the caller is enforced via this materialized policy
# rather than per-invocation CLI flags (opencode has no equivalent of
# claude's --allowedTools).
#
# SECURITY LIMITATION: Unlike Claude's settings.json which supports URL-pattern
# deny lists (e.g., "WebFetch(http://localhost*)"), opencode.json only supports
# broad categorical permissions (allow/deny/ask). This means we cannot implement
# granular SSRF protections (blocking localhost, 127.0.0.0/8, ::1, link-local
# IPv6, AWS/GCP metadata endpoints, etc.) at the opencode config level.
#
# The webfetch permission must remain "allow" for preflight planning to function,
# but users should be aware that SSRF protections are weaker when using opencode
# as the preflight agent compared to claude. Environment isolation (scrubbed env,
# sandboxed tempdir) and denial of file system tools (read/write/edit/bash) remain
# in effect.
_PREFLIGHT_CONFIG: dict = {
    "$schema": "https://opencode.ai/config.json",
    "permission": {
        "*": "deny",
        "read": "deny",
        "edit": "deny",
        "write": "deny",
        "bash": "deny",
        "webfetch": "allow",  # No URL-pattern filtering available in opencode
        "websearch": "allow",
        "external_directory": "deny",
    },
}


def run(
    prompt: str,
    *,
    allowed_tools: list[str],
    model: str | None = None,
    timeout: int | None = None,
) -> dict:
    # `allowed_tools` is enforced via the materialized opencode.json policy,
    # not via CLI flags. Accepted for interface parity with the claude agent.
    del allowed_tools
    with tempfile.TemporaryDirectory(prefix="ultra-plan-preflight-") as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "opencode.json").write_text(json.dumps(_PREFLIGHT_CONFIG), encoding="utf-8")

        cmd = ["opencode", "run"]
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
                "opencode CLI not found on PATH - install opencode"
            ) from e
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(
                f"opencode CLI timed out after {e.timeout:.0f}s during preflight"
            ) from e
        except subprocess.CalledProcessError as e:
            raise classify_cli_error(e, cli_name="opencode") from e
        return extract_bundle(proc.stdout)
