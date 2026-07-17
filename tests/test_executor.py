from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.fixtures import valid_bundle
from ultra_plan.executor import (
    _build_claude_argv,
    _build_execute_env,
    _build_execution_prompt,
    _build_opencode_argv,
    _build_tool_list,
    _materialize_agent_config,
    execute_bundle,
)


def test_build_tool_list():
    """Only MCP tools contribute to --allowedTools; cli/lib are install-only."""
    tools = [
        {"name": "postgres-mcp", "kind": "mcp", "enabled": True},
        {"name": "ripgrep", "kind": "cli", "enabled": True},  # install-only, excluded
        {"name": "requests", "kind": "lib", "enabled": True},  # install-only, excluded
        {"name": "disabled-mcp", "kind": "mcp", "enabled": False},
        {"name": "another-mcp", "kind": "mcp"},  # enabled by default
    ]

    result = _build_tool_list(tools)

    assert "mcp__postgres-mcp__*" in result
    assert "mcp__another-mcp__*" in result
    # cli/lib names are not runtime tools and must not pollute the allowlist.
    assert "ripgrep" not in result
    assert "requests" not in result
    assert "mcp__disabled-mcp__*" not in result
    assert len(result) == 2


def test_build_claude_argv_model_passthrough():
    cmd = _build_claude_argv([], None, True, "opus")
    assert cmd[cmd.index("--model") + 1] == "opus"
    # Omitted model adds no flag.
    assert "--model" not in _build_claude_argv([], None, True)


def test_build_opencode_argv_model_passthrough():
    cmd = _build_opencode_argv(False, "anthropic/claude-sonnet-5")
    assert cmd[cmd.index("--model") + 1] == "anthropic/claude-sonnet-5"
    assert "--model" not in _build_opencode_argv(False)


def test_build_execution_prompt():
    """Test that execution prompt is correctly built from bundle."""
    bundle = {
        "task": "Build a REST API",
        "prompt_recommendations": "Use FastAPI framework",
        "expected_outcome": "API with OpenAPI docs",
        "plan_markdown": "## Plan\n1. Setup project\n2. Implement endpoints",
    }

    prompt = _build_execution_prompt(bundle)

    assert "Build a REST API" in prompt
    assert "Use FastAPI framework" in prompt
    assert "API with OpenAPI docs" in prompt
    assert "## Plan" in prompt
    assert "# Instructions" in prompt
    assert "# Expected Outcome" in prompt
    assert "# Task" in prompt


def test_build_execution_prompt_minimal():
    """Test prompt building with only task field."""
    bundle = {"task": "Simple task"}

    prompt = _build_execution_prompt(bundle)

    assert "Simple task" in prompt
    assert "# Task" in prompt


def test_execute_bundle_missing_file(tmp_path: Path):
    """Test that execute_bundle raises error when bundle.json is missing."""
    with pytest.raises(FileNotFoundError, match="No bundle.json found"):
        execute_bundle(tmp_path, agent="claude", yes=True)


def test_execute_bundle_invalid_agent(tmp_path: Path):
    """Test that execute_bundle raises error for unknown agent."""
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(valid_bundle()))

    with pytest.raises(ValueError, match="Unknown agent"):
        execute_bundle(tmp_path, agent="invalid-agent", yes=True)


def test_execute_bundle_creates_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test that execute_bundle prepares the correct prompt and pipes it via stdin in headless mode."""
    bundle_file = tmp_path / "bundle.json"
    bundle = valid_bundle()
    bundle_file.write_text(json.dumps(bundle))

    # Track subprocess calls
    calls = []

    def mock_run(*args, **kwargs):
        calls.append((args, kwargs))

        class MockProc:
            returncode = 0
            stdout = ""
            stderr = ""

        return MockProc()

    monkeypatch.setattr("subprocess.run", mock_run)

    execute_bundle(tmp_path, agent="claude", interactive=False, yes=True)

    assert len(calls) == 1
    args, kwargs = calls[0]
    cmd = args[0]

    # Headless claude uses -p (read prompt from stdin), not --print + positional prompt.
    assert cmd[0] == "claude"
    assert "-p" in cmd
    assert "--output-format" in cmd
    assert "json" in cmd
    assert "--allowedTools" in cmd

    tool_arg_idx = cmd.index("--allowedTools")
    tools_str = cmd[tool_arg_idx + 1]
    assert "mcp__postgres-mcp__*" in tools_str

    # Prompt must be piped via stdin in headless mode, NOT appended to argv.
    prompt_input = kwargs.get("input")
    assert prompt_input is not None
    assert bundle["task"] in prompt_input
    assert bundle["prompt_recommendations"] in prompt_input
    assert bundle["task"] not in cmd  # prompt must not be in argv

    # settings.json should be written into the bundle directory (not a temp dir)
    settings_file = tmp_path / "settings.json"
    assert settings_file.exists()
    settings = json.loads(settings_file.read_text())
    assert "permissions" in settings


def test_materialize_agent_config_claude(tmp_path: Path):
    """_materialize_agent_config writes settings.json for claude."""
    bundle = valid_bundle()
    result = _materialize_agent_config(bundle, tmp_path, "claude")
    assert result is not None
    assert result == tmp_path / "settings.json"
    assert result.exists()
    data = json.loads(result.read_text())
    assert "permissions" in data


def test_materialize_agent_config_opencode(tmp_path: Path):
    """_materialize_agent_config writes opencode.json for opencode."""
    bundle = valid_bundle()
    result = _materialize_agent_config(bundle, tmp_path, "opencode")
    assert result is not None
    assert result == tmp_path / "opencode.json"
    assert result.exists()
    data = json.loads(result.read_text())
    assert "$schema" in data


def test_materialize_agent_config_no_content_returns_none(tmp_path: Path):
    """When bundle has no permissions/mcp, no file is written for claude."""
    bundle = {"task": "x"}
    result = _materialize_agent_config(bundle, tmp_path, "claude")
    assert result is None
    assert not (tmp_path / "settings.json").exists()


def test_headless_requires_yes(tmp_path: Path):
    """Headless mode without --yes refuses to launch."""
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(valid_bundle()))

    with pytest.raises(RuntimeError, match="--yes"):
        execute_bundle(tmp_path, agent="claude", interactive=False, yes=False)


def test_execute_bundle_dry_run_claude_no_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    """--dry-run materializes config, writes execution-prompt.md, prints the argv, launches nothing."""
    bundle_file = tmp_path / "bundle.json"
    bundle = valid_bundle()
    bundle_file.write_text(json.dumps(bundle))

    def mock_run(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called during --dry-run")

    monkeypatch.setattr("subprocess.run", mock_run)

    # interactive=True and yes=False: a real run would hit the input() confirmation
    # gate; dry-run must skip it entirely (input() is unmocked, so hitting it here
    # would raise OSError under pytest's captured stdin).
    result = execute_bundle(tmp_path, agent="claude", interactive=True, yes=False, dry_run=True)

    assert result is None

    prompt_file = tmp_path / "execution-prompt.md"
    assert prompt_file.exists()
    assert bundle["task"] in prompt_file.read_text()

    settings_file = tmp_path / "settings.json"
    assert settings_file.exists()

    captured = capsys.readouterr()
    assert "argv: claude" in captured.out
    assert "--allowedTools" in captured.out
    assert "mcp__postgres-mcp__*" in captured.out
    assert str(settings_file) in captured.out
    assert str(prompt_file) in captured.out


def test_execute_bundle_dry_run_headless_skips_yes_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    """Headless --dry-run needs no --yes, since nothing unattended is launched."""
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(valid_bundle()))

    def mock_run(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called during --dry-run")

    monkeypatch.setattr("subprocess.run", mock_run)

    result = execute_bundle(tmp_path, agent="claude", interactive=False, yes=False, dry_run=True)

    assert result is None
    captured = capsys.readouterr()
    assert "argv: claude -p --output-format json" in captured.out


def test_execute_bundle_dry_run_opencode_interactive_shows_dashdash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    """Interactive opencode --dry-run's argv includes the `--` separator execute_opencode
    actually appends before the prompt (`interactive_cmd = list(cmd) + ["--", prompt]`),
    so the printed argv doesn't understate what would be passed to the CLI."""
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(valid_bundle()))

    def mock_run(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called during --dry-run")

    monkeypatch.setattr("subprocess.run", mock_run)

    result = execute_bundle(tmp_path, agent="opencode", interactive=True, yes=True, dry_run=True)

    assert result is None
    opencode_file = tmp_path / "opencode.json"
    assert opencode_file.exists()
    assert (tmp_path / "execution-prompt.md").exists()

    captured = capsys.readouterr()
    assert "argv: opencode run --" in captured.out
    assert str(opencode_file) in captured.out


def test_execute_bundle_dry_run_opencode_headless_no_dashdash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    """Headless opencode --dry-run's argv has no `--` (the real headless path pipes stdin, no `--`)."""
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(valid_bundle()))

    def mock_run(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called during --dry-run")

    monkeypatch.setattr("subprocess.run", mock_run)

    result = execute_bundle(tmp_path, agent="opencode", interactive=False, yes=True, dry_run=True)

    assert result is None
    captured = capsys.readouterr()
    argv_line = next(line for line in captured.out.splitlines() if line.strip().startswith("argv:"))
    assert argv_line.strip() == "argv: opencode run --dangerously-skip-permissions --format json"


def test_build_execute_env_scrubs_secrets(monkeypatch: pytest.MonkeyPatch):
    """Default env passed to execute drops secrets and keeps allowlist."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-secret")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "aws-secret")
    monkeypatch.setenv("PATH", "/usr/bin")

    env = _build_execute_env(None)

    assert "PATH" in env
    assert "ANTHROPIC_API_KEY" not in env
    assert "GITHUB_TOKEN" not in env
    assert "AWS_ACCESS_KEY_ID" not in env


def test_build_execute_env_pass_env_opts_in(monkeypatch: pytest.MonkeyPatch):
    """--pass-env entries are forwarded even when normally scrubbed."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-secret")
    monkeypatch.setenv("PATH", "/usr/bin")

    env = _build_execute_env(["ANTHROPIC_API_KEY"])

    assert env.get("ANTHROPIC_API_KEY") == "sk-secret"
    # Vars not listed remain scrubbed
    assert "GITHUB_TOKEN" not in env


def test_build_execute_env_pass_env_unset_is_ignored(monkeypatch: pytest.MonkeyPatch):
    """Naming a var via --pass-env that isn't set is harmless."""
    monkeypatch.delenv("DOES_NOT_EXIST", raising=False)
    env = _build_execute_env(["DOES_NOT_EXIST"])
    assert "DOES_NOT_EXIST" not in env


def test_execute_bundle_writes_capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Headless run persists stdout/stderr into bundle_dir."""
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(valid_bundle()))

    captured_stdout = '{"ok": true}'
    captured_stderr = "warn: something"

    def mock_run(*args, **kwargs):
        class MockProc:
            returncode = 0
            stdout = captured_stdout
            stderr = captured_stderr

        return MockProc()

    monkeypatch.setattr("subprocess.run", mock_run)

    execute_bundle(tmp_path, agent="claude", interactive=False, yes=True)

    result_path = tmp_path / "execute-result.json"
    assert result_path.exists()
    assert result_path.read_text() == captured_stdout

    stderr_path = tmp_path / "execute-stderr.log"
    assert stderr_path.exists()
    assert stderr_path.read_text() == captured_stderr


def test_execute_bundle_capture_non_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Non-JSON stdout is captured to execute-result.txt."""
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(valid_bundle()))

    def mock_run(*args, **kwargs):
        class MockProc:
            returncode = 0
            stdout = "plain text output"
            stderr = ""

        return MockProc()

    monkeypatch.setattr("subprocess.run", mock_run)

    execute_bundle(tmp_path, agent="claude", interactive=False, yes=True)

    assert (tmp_path / "execute-result.txt").exists()
    assert not (tmp_path / "execute-result.json").exists()


def test_execute_claude_passes_mcp_config_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """When MCP servers have transport, execute passes --mcp-config + --strict-mcp-config."""
    bundle = valid_bundle()
    bundle["tools"][0]["command"] = ["npx", "-y", "@modelcontextprotocol/server-postgres"]
    (tmp_path / "bundle.json").write_text(json.dumps(bundle))

    calls = []

    def mock_run(*args, **kwargs):
        calls.append((args, kwargs))

        class MockProc:
            returncode = 0
            stdout = ""
            stderr = ""

        return MockProc()

    monkeypatch.setattr("subprocess.run", mock_run)
    execute_bundle(tmp_path, agent="claude", interactive=False, yes=True)

    cmd = calls[0][0][0]
    assert "--mcp-config" in cmd
    assert str(tmp_path / "mcp-servers.json") in cmd
    assert "--strict-mcp-config" in cmd
    # MCP config must NOT be passed via --settings.
    settings_idx = cmd.index("--settings")
    assert cmd[settings_idx + 1].endswith("settings.json")


def test_execute_claude_no_mcp_config_when_no_transport(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Without MCP transport, no mcp-servers.json is written and --mcp-config is absent."""
    bundle = valid_bundle()  # fixture MCP tool has no command/url
    (tmp_path / "bundle.json").write_text(json.dumps(bundle))

    calls = []

    def mock_run(*args, **kwargs):
        calls.append((args, kwargs))

        class MockProc:
            returncode = 0
            stdout = ""
            stderr = ""

        return MockProc()

    monkeypatch.setattr("subprocess.run", mock_run)
    execute_bundle(tmp_path, agent="claude", interactive=False, yes=True)

    cmd = calls[0][0][0]
    assert "--mcp-config" not in cmd
    assert not (tmp_path / "mcp-servers.json").exists()


def _bundle_with_mcp_transport() -> dict:
    """valid_bundle() with command/url added so the MCP tool survives materialization."""
    bundle = valid_bundle()
    bundle["tools"][0]["command"] = ["npx", "-y", "@modelcontextprotocol/server-postgres"]
    bundle["tools"].append(
        {
            "name": "remote-mcp",
            "kind": "mcp",
            "source_url": "https://example.com",
            "install": "remote",
            "rationale": "Remote MCP",
            "url": "https://mcp.example.com",
        }
    )
    bundle["permissions"] = {
        "allow": ["WebFetch", "Write", "Bash(git:*)"],
        "deny": ["Bash(rm:*)"],
        "ask": ["Edit"],
    }
    return bundle


class TestMaterializedConfigMatchesBundle:
    """The on-disk settings.json / opencode.json must faithfully reflect bundle.json.

    With the standalone permissions.json artifact dropped, these materialized files
    are the only post-bundle representations of permission and MCP state — drift
    between them and bundle.json would silently change what the executing agent sees.
    """

    def _write_bundle(self, tmp_path: Path, bundle: dict) -> dict:
        (tmp_path / "bundle.json").write_text(json.dumps(bundle, indent=2))
        return json.loads((tmp_path / "bundle.json").read_text())

    def test_claude_settings_permissions_match_bundle(self, tmp_path: Path):
        bundle = self._write_bundle(tmp_path, _bundle_with_mcp_transport())
        _materialize_agent_config(bundle, tmp_path, "claude")

        settings = json.loads((tmp_path / "settings.json").read_text())
        assert settings["permissions"]["allow"] == bundle["permissions"]["allow"]
        assert settings["permissions"]["deny"] == bundle["permissions"]["deny"]
        assert settings["permissions"]["ask"] == bundle["permissions"]["ask"]

    def test_claude_mcp_servers_written_to_mcp_config_not_settings(self, tmp_path: Path):
        bundle = self._write_bundle(tmp_path, _bundle_with_mcp_transport())
        _materialize_agent_config(bundle, tmp_path, "claude")

        # MCP servers go to mcp-servers.json (the --mcp-config payload), NOT
        # settings.json (Claude does not read mcpServers from settings.json).
        settings = json.loads((tmp_path / "settings.json").read_text())
        assert "mcpServers" not in settings

        mcp_cfg = json.loads((tmp_path / "mcp-servers.json").read_text())
        servers = mcp_cfg["mcpServers"]

        bundle_mcp_names = {
            t["name"] for t in bundle["tools"]
            if t.get("kind") == "mcp" and t.get("enabled", True) is not False
        }
        assert set(servers.keys()) == bundle_mcp_names

        # Local MCP: command/args round-trip from bundle's command list.
        cmd = bundle["tools"][0]["command"]
        assert servers["postgres-mcp"]["command"] == cmd[0]
        assert servers["postgres-mcp"]["args"] == cmd[1:]

        # Remote MCP: url round-trip.
        assert servers["remote-mcp"]["url"] == bundle["tools"][1]["url"]

    def test_claude_mcp_config_omits_disabled_mcp(self, tmp_path: Path):
        bundle = _bundle_with_mcp_transport()
        bundle["tools"][0]["enabled"] = False
        bundle = self._write_bundle(tmp_path, bundle)
        _materialize_agent_config(bundle, tmp_path, "claude")

        mcp_cfg = json.loads((tmp_path / "mcp-servers.json").read_text())
        assert "postgres-mcp" not in mcp_cfg.get("mcpServers", {})

    def test_opencode_config_permissions_reflect_bundle(self, tmp_path: Path):
        bundle = self._write_bundle(tmp_path, _bundle_with_mcp_transport())
        _materialize_agent_config(bundle, tmp_path, "opencode")

        cfg = json.loads((tmp_path / "opencode.json").read_text())
        perm = cfg["permission"]
        assert "write" not in perm  # opencode has no "write" key
        # allow "Write" → edit=allow, but ask "Edit" overrides → edit=ask.
        assert perm["edit"] == "ask"
        # allow "WebFetch" → webfetch=allow.
        assert perm["webfetch"] == "allow"
        # Bundle allow has "Bash(git:*)" but deny has "Bash(rm:*)" → bash=ask (deny wins).
        assert perm["bash"] == "ask"

    def test_opencode_config_mcp_match_bundle(self, tmp_path: Path):
        bundle = self._write_bundle(tmp_path, _bundle_with_mcp_transport())
        _materialize_agent_config(bundle, tmp_path, "opencode")

        cfg = json.loads((tmp_path / "opencode.json").read_text())
        mcp = cfg["mcp"]

        bundle_mcp_names = {
            t["name"] for t in bundle["tools"]
            if t.get("kind") == "mcp" and t.get("enabled", True) is not False
        }
        assert set(mcp.keys()) == bundle_mcp_names

        # Local MCP: command is normalised to a list matching bundle.
        assert mcp["postgres-mcp"]["type"] == "local"
        assert mcp["postgres-mcp"]["command"] == bundle["tools"][0]["command"]

        # Remote MCP: url round-trip.
        assert mcp["remote-mcp"]["type"] == "remote"
        assert mcp["remote-mcp"]["url"] == bundle["tools"][1]["url"]

    def test_execute_bundle_writes_settings_matching_bundle_on_disk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Full path: bundle.json on disk → execute_bundle → settings.json matches."""
        bundle = _bundle_with_mcp_transport()
        (tmp_path / "bundle.json").write_text(json.dumps(bundle, indent=2))

        def mock_run(*args, **kwargs):
            class MockProc:
                returncode = 0
                stdout = ""
                stderr = ""
            return MockProc()

        monkeypatch.setattr("subprocess.run", mock_run)
        execute_bundle(tmp_path, agent="claude", interactive=False, yes=True)

        on_disk_bundle = json.loads((tmp_path / "bundle.json").read_text())
        settings = json.loads((tmp_path / "settings.json").read_text())
        assert settings["permissions"]["allow"] == on_disk_bundle["permissions"]["allow"]
        assert settings["permissions"]["deny"] == on_disk_bundle["permissions"]["deny"]
        # MCP servers materialize into the separate --mcp-config payload.
        mcp_cfg = json.loads((tmp_path / "mcp-servers.json").read_text())
        assert "postgres-mcp" in mcp_cfg["mcpServers"]
        assert "remote-mcp" in mcp_cfg["mcpServers"]

    def test_execute_bundle_writes_opencode_matching_bundle_on_disk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        bundle = _bundle_with_mcp_transport()
        (tmp_path / "bundle.json").write_text(json.dumps(bundle, indent=2))

        def mock_run(*args, **kwargs):
            class MockProc:
                returncode = 0
                stdout = ""
                stderr = ""
            return MockProc()

        monkeypatch.setattr("subprocess.run", mock_run)
        execute_bundle(tmp_path, agent="opencode", interactive=False, yes=True)

        cfg = json.loads((tmp_path / "opencode.json").read_text())
        # "Write" → edit=allow, overridden by ask "Edit" → edit=ask.
        assert cfg["permission"]["edit"] == "ask"
        assert cfg["permission"]["bash"] == "ask"
        assert set(cfg["mcp"].keys()) == {"postgres-mcp", "remote-mcp"}


def test_execute_opencode_pipes_stdin_headless(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """opencode headless mode pipes prompt via stdin (no positional prompt argv)."""
    bundle_file = tmp_path / "bundle.json"
    bundle = valid_bundle()
    bundle_file.write_text(json.dumps(bundle))

    calls = []

    def mock_run(*args, **kwargs):
        calls.append((args, kwargs))

        class MockProc:
            returncode = 0
            stdout = ""
            stderr = ""

        return MockProc()

    monkeypatch.setattr("subprocess.run", mock_run)

    execute_bundle(tmp_path, agent="opencode", interactive=False, yes=True)

    args, kwargs = calls[0]
    cmd = args[0]
    assert cmd[0] == "opencode"
    assert "run" in cmd
    # No `--` separator nor positional prompt in argv
    assert "--" not in cmd
    assert bundle["task"] not in cmd
    # Prompt arrives via stdin
    assert kwargs.get("input") is not None
    assert bundle["task"] in kwargs["input"]
