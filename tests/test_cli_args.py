from __future__ import annotations

import pytest

from ultra_plan.cli import _build_parser, _normalize_argv


def test_default_subcommand_inserted():
    assert _normalize_argv(["my task"]) == ["run", "my task"]


def test_explicit_subcommand_kept():
    assert _normalize_argv(["run", "x"]) == ["run", "x"]
    assert _normalize_argv(["review", "./dir"]) == ["review", "./dir"]


def test_run_parses_defaults():
    p = _build_parser()
    ns = p.parse_args(_normalize_argv(["build a thing"]))
    assert ns.command == "run"
    assert ns.task == "build a thing"
    assert ns.agent == "claude"
    assert ns.preset == "wide"
    assert ns.sources is None
    assert ns.port == 7777
    assert ns.no_browser is False
    assert ns.out is None


def test_run_parses_flags():
    p = _build_parser()
    ns = p.parse_args(_normalize_argv([
        "task", "--agent", "opencode",
        "--sources", "github,web",
        "--preset", "wide",
        "--out", "/tmp/x",
        "--port", "8000",
        "--no-browser",
    ]))
    assert ns.agent == "opencode"
    assert ns.sources == "github,web"
    assert ns.out == "/tmp/x"
    assert ns.port == 8000
    assert ns.no_browser is True


def test_invalid_agent_rejected():
    p = _build_parser()
    with pytest.raises(SystemExit):
        p.parse_args(_normalize_argv(["task", "--agent", "bogus"]))


def test_review_subcommand():
    p = _build_parser()
    ns = p.parse_args(["review", "./out"])
    assert ns.command == "review"
    assert ns.dir == "./out"


def test_fetch_skills_subcommand():
    p = _build_parser()
    ns = p.parse_args(["fetch-skills", "./out"])
    assert ns.command == "fetch-skills"
    assert ns.dir == "./out"
    assert ns.force is False
    # The subcommand is recognized and not rewritten into a `run` task.
    assert _normalize_argv(["fetch-skills", "./out"]) == ["fetch-skills", "./out"]


def test_execute_no_fetch_skills_flag():
    p = _build_parser()
    ns = p.parse_args(["execute", "./out", "--no-fetch-skills"])
    assert ns.no_fetch_skills is True
    # Default is to fetch.
    ns2 = p.parse_args(["execute", "./out"])
    assert ns2.no_fetch_skills is False


def test_allow_unpinned_flag():
    p = _build_parser()
    # execute
    assert p.parse_args(["execute", "./out"]).allow_unpinned is False
    assert p.parse_args(["execute", "./out", "--allow-unpinned"]).allow_unpinned is True
    # fetch-skills
    assert p.parse_args(["fetch-skills", "./out"]).allow_unpinned is False
    assert p.parse_args(["fetch-skills", "./out", "--allow-unpinned"]).allow_unpinned is True


def test_model_defaults_to_none():
    p = _build_parser()
    assert p.parse_args(_normalize_argv(["task"])).model is None
    assert p.parse_args(["review", "./out"]).model is None
    assert p.parse_args(["execute", "./out"]).model is None


def test_model_parsed_on_run_review_execute():
    p = _build_parser()
    assert p.parse_args(_normalize_argv(["task", "--model", "opus"])).model == "opus"
    assert p.parse_args(["review", "./out", "--model", "sonnet"]).model == "sonnet"
    ns = p.parse_args(["execute", "./out", "--model", "anthropic/claude-sonnet-5"])
    assert ns.model == "anthropic/claude-sonnet-5"


def test_run_timeout_flag():
    p = _build_parser()
    assert p.parse_args(_normalize_argv(["task"])).timeout is None
    assert p.parse_args(_normalize_argv(["task", "--timeout", "900"])).timeout == 900


def test_run_preset_choices_enforced():
    p = _build_parser()
    assert p.parse_args(_normalize_argv(["task", "--preset", "local-only"])).preset == "local-only"
    with pytest.raises(SystemExit):
        p.parse_args(_normalize_argv(["task", "--preset", "bogus"]))


def test_pin_skills_subcommand():
    p = _build_parser()
    ns = p.parse_args(["pin-skills", "./out"])
    assert ns.command == "pin-skills"
    assert ns.dir == "./out"
    # The subcommand is recognized and not rewritten into a `run` task.
    assert _normalize_argv(["pin-skills", "./out"]) == ["pin-skills", "./out"]
