"""Opt-in live smoke tests against the real `claude` CLI.

Every other test in this suite mocks ``subprocess.run`` for the agent
subprocess, so drift between ultra-plan's assumptions (argv shape, stdin
piping, ``--output-format json`` envelope shape, ``settings.json``/
``--mcp-config`` acceptance) and the real Claude Code CLI would never be
caught by the default suite. These two tests make a small number of real API
calls to catch exactly that drift; they are not part of the default gate.

Skipped unless both:
- ``ULTRA_PLAN_LIVE=1`` is set, and
- the ``claude`` CLI is found on PATH.

Run explicitly with: ``ULTRA_PLAN_LIVE=1 pytest -m live``
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from ultra_plan.agents import claude as claude_agent
from ultra_plan.cli import main
from ultra_plan.prompts import render_prompt
from ultra_plan.validate import validate_bundle_friendly

pytestmark = pytest.mark.live

_EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples" / "sample-bundle"


def _live_ready() -> bool:
    return os.environ.get("ULTRA_PLAN_LIVE") == "1" and shutil.which("claude") is not None


skip_unless_live = pytest.mark.skipif(
    not _live_ready(),
    reason="requires ULTRA_PLAN_LIVE=1 and the `claude` CLI on PATH",
)


@skip_unless_live
def test_planning_round_trip_produces_valid_bundle():
    """Real `claude` CLI, minimal prompt, validated bundle.

    Mirrors ``orchestrator.run_plan``: render the system prompt with no
    source blocks enabled (so no web research is required) and hand it to
    ``agents.claude.run`` with no extra allowed tools. Exercises stdin
    piping, ``--output-format json``, preflight ``settings.json``
    acceptance, and the envelope-extraction logic in ``agents/_extract.py``
    against the real CLI's actual output shape, then validates the result
    against the same schema `run` uses.
    """
    task = (
        "Reply with a minimal bundle: expected_outcome 'Say hello.', an "
        "empty skills list, an empty tools list, permissions with empty "
        "allow/deny arrays, a one-line plan_markdown, and an empty string "
        "for prompt_recommendations. Do not use any tools or search the web."
    )
    prompt = render_prompt(task, sources=[])
    bundle = claude_agent.run(prompt, allowed_tools=[])
    # Mirror orchestrator.run_plan, which backfills `task` before validating
    # rather than relying on the model to echo it verbatim.
    bundle.setdefault("task", task)
    validate_bundle_friendly(bundle)


@skip_unless_live
def test_execute_round_trip_runs_headless(tmp_path: Path):
    """Real `claude` CLI via `execute --headless`, no MCP tools or skills.

    Copies examples/sample-bundle, strips it to a trivial task/plan with no
    MCP tools and no skills, then runs it through
    ``execute --headless --yes --no-fetch-skills``. Exercises argv
    construction, ``settings.json`` materialization, and headless
    stdout/stderr capture against the real CLI.
    """
    bundle_dir = tmp_path / "sample-bundle"
    shutil.copytree(_EXAMPLES_DIR, bundle_dir)

    bundle = json.loads((bundle_dir / "bundle.json").read_text())
    bundle["task"] = "Reply with exactly the single word: ok"
    bundle["expected_outcome"] = "The agent replies with the word 'ok'."
    bundle["plan_markdown"] = "## Plan\n1. Reply with 'ok'."
    bundle["prompt_recommendations"] = ""
    bundle["skills"] = []
    bundle["tools"] = []
    bundle["permissions"] = {"allow": [], "deny": ["Write", "Edit", "Bash"]}
    (bundle_dir / "bundle.json").write_text(json.dumps(bundle, indent=2))

    result = main(
        [
            "execute",
            str(bundle_dir),
            "--headless",
            "--yes",
            "--no-fetch-skills",
            "--timeout",
            "300",
        ]
    )

    assert result == 0
