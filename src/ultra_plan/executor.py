from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ._io import atomic_write_text
from ._logging import get_logger
from ._timeout import resolve_timeout
from .agent_setup import (
    build_claude_mcp_config,
    build_claude_settings,
    build_opencode_config,
    build_skills_context,
)
from .agents._env import scrub_env
from .agents._errors import classify_cli_error
from .skills_fetch import fetch_skills as fetch_skill_bodies

log = get_logger(__name__)


def _build_tool_list(tools: list[dict]) -> list[str]:
    """Build the ``--allowedTools`` patterns from the bundle tools list.

    Only ``kind == "mcp"`` tools contribute, as the ``mcp__<name>__*`` wildcard.
    ``cli``/``lib`` tools are install-only resources, not runtime agent tools:
    a bare binary name is not a valid Claude tool (a CLI is reached via
    ``Bash(<cmd>:*)``), so emitting it would only pollute the allowlist with
    no-ops. Auto-approval of built-in tools is driven by ``permissions.allow``
    in the materialized settings, not by this list.
    """
    tool_names = []
    for tool in tools:
        if tool.get("enabled", True) is False:
            continue
        if tool.get("kind") != "mcp":
            continue
        name = tool.get("name", "")
        if name:
            tool_names.append(f"mcp__{name}__*")

    return tool_names


def _build_execution_prompt(bundle: dict, bundle_dir: Path | None = None) -> str:
    """Build the execution prompt from bundle components."""
    task = bundle.get("task", "")
    prompt_recs = bundle.get("prompt_recommendations", "")
    expected_outcome = bundle.get("expected_outcome", "")
    plan = bundle.get("plan_markdown", "")

    parts = []

    # Inline skills content statically when bundle_dir/skills/<name>/SKILL.md exists.
    skills_ctx, missing_skills = build_skills_context(bundle, bundle_dir)
    if missing_skills:
        log.warning(
            "skill content not found on disk, falling back to URL bullets for: %s",
            ", ".join(missing_skills),
        )
    if skills_ctx:
        parts.append(skills_ctx)
        parts.append("\n")

    if prompt_recs:
        parts.append("# Instructions\n")
        parts.append(prompt_recs)
        parts.append("\n")

    if expected_outcome:
        parts.append("# Expected Outcome\n")
        parts.append(expected_outcome)
        parts.append("\n")

    if plan:
        parts.append("# Plan\n")
        parts.append(plan)
        parts.append("\n")

    parts.append("# Task\n")
    parts.append(task)

    return "\n".join(parts)


def _materialize_agent_config(bundle: dict, bundle_dir: Path, agent: str) -> Path | None:
    """Write agent configuration into *bundle_dir* and return a written path.

    For claude this may write up to two files: ``settings.json`` (permissions)
    and ``mcp-servers.json`` (the ``--mcp-config`` payload — MCP servers are not
    read from ``settings.json`` by Claude Code). Returns one of the written
    paths, or None when nothing was written.
    """
    if agent == "claude":
        settings, _ = build_claude_settings(bundle)
        mcp_cfg, skipped = build_claude_mcp_config(bundle)
        if skipped:
            log.warning("MCP tools missing transport, skipped: %s", ", ".join(skipped))
        written: Path | None = None
        if settings:
            dest = bundle_dir / "settings.json"
            atomic_write_text(dest, json.dumps(settings, indent=2))
            written = dest
        if mcp_cfg.get("mcpServers"):
            mcp_dest = bundle_dir / "mcp-servers.json"
            atomic_write_text(mcp_dest, json.dumps(mcp_cfg, indent=2))
            written = written or mcp_dest
        return written
    elif agent == "opencode":
        cfg, skipped, unmapped = build_opencode_config(bundle)
        if skipped:
            log.warning("MCP tools missing transport, skipped: %s", ", ".join(skipped))
        if unmapped:
            log.warning(
                "Permissions with no opencode equivalent (not enforced): %s",
                ", ".join(unmapped),
            )
        # Only write when there is content beyond the bare $schema key
        if not any(k != "$schema" for k in cfg):
            return None
        dest = bundle_dir / "opencode.json"
        atomic_write_text(dest, json.dumps(cfg, indent=2))
        return dest
    return None


def _build_claude_argv(
    tool_list: list[str],
    bundle_dir: Path | None,
    interactive: bool,
    model: str | None = None,
) -> list[str]:
    """Build the claude CLI argv (excluding the prompt itself).

    Shared by ``execute_claude`` (which appends/pipes the prompt) and the
    ``--dry-run`` path (which never launches a subprocess), so the printed
    argv can never drift from what actually runs.
    """
    cmd = ["claude"]
    if not interactive:
        cmd.append("-p")
        cmd.extend(["--output-format", "json"])
    if model:
        cmd.extend(["--model", model])
    if tool_list:
        cmd.extend(["--allowedTools", ",".join(tool_list)])
    if bundle_dir is not None:
        settings_file = bundle_dir / "settings.json"
        if settings_file.exists():
            cmd.extend(["--settings", str(settings_file)])
        mcp_file = bundle_dir / "mcp-servers.json"
        if mcp_file.exists():
            cmd.extend(["--mcp-config", str(mcp_file), "--strict-mcp-config"])
    return cmd


def _build_opencode_argv(interactive: bool, model: str | None = None) -> list[str]:
    """Build the opencode CLI argv (excluding the prompt itself). See ``_build_claude_argv``."""
    cmd = ["opencode", "run"]
    if model:
        cmd.extend(["--model", model])
    if not interactive:
        cmd.append("--dangerously-skip-permissions")
        cmd.extend(["--format", "json"])
    return cmd


def _build_execute_env(pass_env: list[str] | None) -> dict[str, str]:
    """Build a scrubbed environment for execute, plus opt-in passthroughs.

    Reuses the preflight allowlist via ``scrub_env`` and additionally keeps
    any variable named in ``pass_env`` (when present in the parent env).
    """
    base = scrub_env(os.environ)
    if pass_env:
        for var in pass_env:
            if var in os.environ:
                base[var] = os.environ[var]
    return base


def _write_headless_capture(bundle_dir: Path, proc: subprocess.CompletedProcess) -> Path:
    """Persist captured stdout/stderr from a headless run into bundle_dir.

    Stdout is written as ``execute-result.json`` when valid JSON, otherwise
    ``execute-result.txt``. Stderr (when present) is written to
    ``execute-stderr.log``. Returns the result file path.
    """
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""

    try:
        json.loads(stdout)
        result_path = bundle_dir / "execute-result.json"
    except (json.JSONDecodeError, ValueError):
        result_path = bundle_dir / "execute-result.txt"
    atomic_write_text(result_path, stdout)

    if stderr:
        atomic_write_text(bundle_dir / "execute-stderr.log", stderr)

    return result_path


def execute_claude(
    bundle: dict,
    *,
    interactive: bool = True,
    cwd: Path | None = None,
    bundle_dir: Path | None = None,
    pass_env: list[str] | None = None,
    timeout: int | None = None,
    model: str | None = None,
) -> subprocess.CompletedProcess:
    """Execute a task using the Claude CLI with bundle configuration.

    Args:
        bundle: The ultra-plan bundle containing task, tools, permissions, etc.
        interactive: If True, run interactively. If False, run headless with --print and --output-format json.
        cwd: Working directory for the execution (defaults to current directory).
        bundle_dir: Bundle directory; used to discover a materialized settings.json
            and to write captured headless stdout/stderr.
        pass_env: Optional list of environment variable names to pass through
            in addition to the scrubbed allowlist.
        model: Optional model passed through to the agent CLI as ``--model``.

    Returns:
        The completed subprocess result.
    """
    # Build the execution prompt
    prompt = _build_execution_prompt(bundle, bundle_dir)

    # Build tool allowlist
    tools = bundle.get("tools", [])
    tool_list = _build_tool_list(tools)

    # Build base command. In headless mode use `-p` (read prompt from stdin);
    # in interactive mode we keep positional argv because piping stdin would
    # steal the user's TTY. Uses materialized settings.json/mcp-servers.json
    # from bundle_dir if available. --strict-mcp-config makes the reviewed
    # bundle the only MCP source, ignoring the user's ambient ~/.claude.json/.mcp.json.
    cmd = _build_claude_argv(tool_list, bundle_dir, interactive, model)

    # Prepare environment (scrubbed + opt-in passthrough)
    env = _build_execute_env(pass_env)

    log.info("Executing with %d allowed tools", len(tool_list))

    try:
        if interactive:
            # Interactive sessions need a real TTY: stdin is reserved for the
            # user, so we pass the prompt as a positional argument instead.
            log.info("Command: %s <prompt>", " ".join(cmd))
            cmd.append(prompt)
            proc = subprocess.run(
                cmd,
                text=True,
                check=True,
                env=env,
                cwd=cwd,
            )
            return proc
        # Headless mode: feed prompt via stdin so it can never be mistaken for
        # a CLI flag, even if it begins with "-".
        log.info("Command: %s (prompt via stdin)", " ".join(cmd))
        effective_timeout = resolve_timeout(timeout)
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=cwd,
            timeout=effective_timeout,
        )
        if bundle_dir is not None:
            result_path = _write_headless_capture(bundle_dir, proc)
            log.info("Wrote execute output to %s", result_path)
        return proc
    except FileNotFoundError as e:
        raise RuntimeError("claude CLI not found on PATH - install Claude Code") from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"claude CLI timed out after {e.timeout:.0f}s") from e
    except subprocess.CalledProcessError as e:
        # Best-effort: still persist any captured output for post-mortem.
        if bundle_dir is not None and not interactive:
            try:
                _write_headless_capture(bundle_dir, e)  # type: ignore[arg-type]
            except Exception:
                pass
        raise classify_cli_error(e, cli_name="claude") from e


def execute_opencode(
    bundle: dict,
    *,
    interactive: bool = True,
    cwd: Path | None = None,
    bundle_dir: Path | None = None,
    pass_env: list[str] | None = None,
    timeout: int | None = None,
    model: str | None = None,
) -> subprocess.CompletedProcess:
    """Execute a task using the opencode CLI with bundle configuration.

    Args:
        bundle: The ultra-plan bundle containing task, tools, permissions, etc.
        interactive: If True, run interactively. If False, run headless with --dangerously-skip-permissions.
        cwd: Working directory for the execution (defaults to current directory).
        bundle_dir: Bundle directory; when set, persists captured headless output here.
        pass_env: Optional list of environment variable names to pass through
            in addition to the scrubbed allowlist.
        model: Optional model passed through to the agent CLI as ``--model``
            (opencode expects ``provider/model``).

    Returns:
        The completed subprocess result.
    """
    # Build the execution prompt
    prompt = _build_execution_prompt(bundle, bundle_dir)

    cmd = _build_opencode_argv(interactive, model)

    # Determine effective cwd and ensure opencode.json is discoverable.
    # When no explicit cwd is given, run from bundle_dir so opencode picks up
    # opencode.json via its "current dir → git root" lookup.
    # When an explicit cwd is given, copy opencode.json there first.
    effective_cwd = cwd
    if bundle_dir is not None:
        opencode_cfg = bundle_dir / "opencode.json"
        if opencode_cfg.exists():
            if cwd is None:
                effective_cwd = bundle_dir
            elif cwd.resolve() != bundle_dir.resolve():
                dest = cwd / "opencode.json"
                src_bytes = opencode_cfg.read_bytes()
                if dest.exists():
                    try:
                        dest_bytes = dest.read_bytes()
                    except OSError:
                        dest_bytes = b""
                    if dest_bytes != src_bytes:
                        ts = time.strftime("%Y%m%d-%H%M%S")
                        backup = cwd / f"opencode.json.bak.{ts}"
                        shutil.copy(str(dest), str(backup))
                        log.warning(
                            "existing opencode.json at %s backed up to %s before overwrite",
                            dest,
                            backup,
                        )
                shutil.copy(str(opencode_cfg), str(dest))

    env = _build_execute_env(pass_env)

    log.info("Executing with opencode")

    try:
        if interactive:
            # Interactive sessions need a TTY; pass the prompt positionally
            # using `--` so it can't be parsed as a flag.
            log.info("Command: opencode run -- <prompt>")
            interactive_cmd = list(cmd) + ["--", prompt]
            proc = subprocess.run(
                interactive_cmd,
                text=True,
                check=True,
                env=env,
                cwd=effective_cwd,
            )
            return proc
        # Headless: feed prompt via stdin (parity with claude headless).
        log.info("Command: %s (prompt via stdin)", " ".join(cmd))
        effective_timeout = resolve_timeout(timeout)
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=effective_cwd,
            timeout=effective_timeout,
        )
        if bundle_dir is not None:
            result_path = _write_headless_capture(bundle_dir, proc)
            log.info("Wrote execute output to %s", result_path)
        return proc
    except FileNotFoundError as e:
        raise RuntimeError("opencode CLI not found on PATH - install opencode") from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"opencode CLI timed out after {e.timeout:.0f}s") from e
    except subprocess.CalledProcessError as e:
        if bundle_dir is not None and not interactive:
            try:
                _write_headless_capture(bundle_dir, e)  # type: ignore[arg-type]
            except Exception:
                pass
        raise classify_cli_error(e, cli_name="opencode") from e


def _confirmation_summary(
    bundle: dict, *, agent: str, cwd: Path | None, model: str | None = None
) -> str:
    """Render a human-readable summary of what `execute` is about to run."""
    tools = bundle.get("tools", [])
    tool_list = _build_tool_list(tools)
    mcp_names = [t.get("name", "") for t in tools if t.get("kind") == "mcp" and t.get("enabled", True) is not False]

    lines = [
        "[ultra-plan] About to execute:",
        f"  agent: {agent}",
        f"  model: {model if model else '(agent default)'}",
        f"  cwd: {cwd if cwd is not None else os.getcwd()}",
        f"  allowed tools ({len(tool_list)}): {', '.join(tool_list[:10])}"
        + (" ..." if len(tool_list) > 10 else ""),
        f"  MCP servers: {', '.join(mcp_names) if mcp_names else '(none)'}",
    ]
    return "\n".join(lines)


def _dry_run_report(
    bundle: dict,
    bundle_dir: Path,
    *,
    agent: str,
    interactive: bool,
    cwd: Path,
    model: str | None = None,
) -> None:
    """Write the execution prompt and print what `execute` would launch, without launching it.

    Called after config materialization and skill fetch have already run
    (mirroring the real path exactly up to the point of subprocess launch),
    so the argv printed here can never drift from what a non-dry-run
    invocation would actually pass to the agent CLI.
    """
    prompt = _build_execution_prompt(bundle, bundle_dir)
    prompt_path = bundle_dir / "execution-prompt.md"
    atomic_write_text(prompt_path, prompt)

    tool_list = _build_tool_list(bundle.get("tools", []))
    if agent == "claude":
        cmd = _build_claude_argv(tool_list, bundle_dir, interactive, model)
        config_candidates = [bundle_dir / "settings.json", bundle_dir / "mcp-servers.json"]
        prompt_note = "prompt appended as a positional argument" if interactive else "prompt piped via stdin"
    elif agent == "opencode":
        cmd = _build_opencode_argv(interactive, model)
        config_candidates = [bundle_dir / "opencode.json"]
        if interactive:
            # execute_opencode's interactive path appends `-- <prompt>` (the
            # `--` keeps the prompt from being parsed as a flag); mirror that
            # here so the printed argv matches exactly what would launch.
            cmd = cmd + ["--"]
            prompt_note = "prompt appended after the `--` separator above"
        else:
            prompt_note = "prompt piped via stdin"
    else:
        raise ValueError(f"Unknown agent: {agent}")

    written = [p for p in (*config_candidates, prompt_path) if p.exists()]

    print("[ultra-plan] Dry run: execute would launch:")
    print(f"  agent: {agent}")
    print(f"  cwd: {cwd}")
    print(f"  argv: {' '.join(cmd)}")
    print(f"  + {prompt_note} (written to {prompt_path})")
    print(f"  files written ({len(written)}):")
    for p in written:
        print(f"    {p}")
    log.info("dry run complete; %d file(s) written, no subprocess launched", len(written))


def execute_bundle(
    bundle_dir: Path,
    *,
    agent: str = "claude",
    interactive: bool = True,
    cwd: Path | None = None,
    pass_env: list[str] | None = None,
    yes: bool = False,
    timeout: int | None = None,
    fetch_skills: bool = True,
    allow_unpinned: bool = False,
    dry_run: bool = False,
    model: str | None = None,
) -> subprocess.CompletedProcess | None:
    """Execute a bundle using the specified agent.

    Args:
        bundle_dir: Directory containing bundle.json and derived artifacts.
        agent: Agent to use ('claude' or 'opencode').
        interactive: If True, run interactively. If False, run headless.
        cwd: Working directory for the execution (defaults to bundle_dir).
        pass_env: Optional list of environment variable names to pass through
            to the executing agent in addition to the scrubbed default set.
        yes: If True, skip the interactive confirmation prompt. Required in
            headless mode. Ignored when ``dry_run`` is True.
        fetch_skills: If True (default), download enabled skills' bodies into
            ``bundle_dir/skills/`` so they can be inlined into the prompt. This
            runs after the confirmation gate (post-review) and is best-effort:
            failures fall back to URL bullets.
        allow_unpinned: If True, fetch skills that were never pinned (no
            ``commit_sha``) by resolving their current ref, with no integrity
            check. Default False refuses unpinned skills.
        model: Optional model passed through to the agent CLI as ``--model``
            (a name/alias for claude, ``provider/model`` for opencode).
        dry_run: If True, perform config materialization, skill fetch, and
            prompt assembly exactly as a real run, then write the assembled
            prompt to ``execution-prompt.md`` and print the exact agent argv
            and the files written, without prompting for confirmation or
            launching the agent subprocess. Returns None.

    Returns:
        The completed subprocess result, or None when ``dry_run`` is True.
    """
    bundle_file = bundle_dir / "bundle.json"
    if not bundle_file.exists():
        raise FileNotFoundError(f"No bundle.json found at {bundle_dir}")

    bundle = json.loads(bundle_file.read_text(encoding="utf-8"))

    # Materialize agent-specific config files into bundle_dir before launching.
    _materialize_agent_config(bundle, bundle_dir, agent)

    # Default to bundle directory as working directory
    if cwd is None:
        cwd = bundle_dir

    if not dry_run:
        # Headless runs must be explicitly approved up-front.
        if not interactive and not yes:
            raise RuntimeError(
                "headless execute requires --yes to confirm; refusing to launch "
                "an agent unattended without explicit approval"
            )

        # Interactive confirmation gate.
        if interactive and not yes:
            print(_confirmation_summary(bundle, agent=agent, cwd=cwd, model=model))
            try:
                answer = input("Proceed? [y/N] ").strip()
            except EOFError:
                answer = ""
            if answer not in {"y", "Y"}:
                print("[ultra-plan] Aborted by user.", file=sys.stderr)
                raise RuntimeError("execute aborted by user")

    # Populate skills/<name>/ from each enabled skill's source_url so the bodies
    # can be inlined into the prompt. Post-review and best-effort: never block
    # execution on a fetch failure.
    if fetch_skills:
        try:
            fetched, failed = fetch_skill_bodies(bundle, bundle_dir, allow_unpinned=allow_unpinned)
            if fetched:
                log.info("fetched %d skill(s) into %s/skills", len(fetched), bundle_dir)
            if failed:
                log.warning(
                    "could not fetch skill content for: %s (will fall back to URL bullets)",
                    ", ".join(failed),
                )
        except Exception as e:  # noqa: BLE001 - never let a fetch failure block execute
            log.warning("skill fetch step failed (%s); continuing without inlined skills", e)

    if dry_run:
        _dry_run_report(
            bundle, bundle_dir, agent=agent, interactive=interactive, cwd=cwd, model=model
        )
        return None

    if agent == "claude":
        return execute_claude(
            bundle,
            interactive=interactive,
            cwd=cwd,
            bundle_dir=bundle_dir,
            pass_env=pass_env,
            timeout=timeout,
            model=model,
        )
    elif agent == "opencode":
        return execute_opencode(
            bundle,
            interactive=interactive,
            cwd=cwd,
            bundle_dir=bundle_dir,
            pass_env=pass_env,
            timeout=timeout,
            model=model,
        )
    else:
        raise ValueError(f"Unknown agent: {agent}")
