"""Tests for bundle extraction and prompt_recommendations normalization."""

from __future__ import annotations

import json

import pytest

from ultra_plan.agents._extract import BundleExtractionError, extract_bundle


def _payload(**overrides: object) -> str:
    bundle: dict = {
        "task": "x",
        "skills": [],
        "tools": [],
        "permissions": {"allow": [], "deny": []},
        "plan_markdown": "x",
        "prompt_recommendations": "x",
    }
    bundle.update(overrides)
    return f"===BUNDLE-BEGIN===\n{json.dumps(bundle)}\n===BUNDLE-END==="


def test_string_recommendations_pass_through():
    result = extract_bundle(_payload(prompt_recommendations="just do it"))
    assert result["prompt_recommendations"] == "just do it"


def test_empty_list_becomes_empty_string():
    result = extract_bundle(_payload(prompt_recommendations=[]))
    assert result["prompt_recommendations"] == ""


def test_list_of_strings_becomes_bullets():
    result = extract_bundle(
        _payload(prompt_recommendations=["first", "- second"])
    )
    assert result["prompt_recommendations"] == "- first\n- second"


def test_non_string_list_items_do_not_raise():
    """Non-str entries (numbers, nested objects) are coerced, not crashed on."""
    result = extract_bundle(
        _payload(prompt_recommendations=[42, {"k": "v"}, "- keep"])
    )
    lines = result["prompt_recommendations"].split("\n")
    assert lines[0] == "- 42"
    assert lines[1].startswith("- {")
    assert lines[2] == "- keep"


def test_invalid_json_raises():
    with pytest.raises(BundleExtractionError):
        extract_bundle("===BUNDLE-BEGIN===\nnot json at all\n===BUNDLE-END===")


def test_missing_delimiters_raises():
    with pytest.raises(BundleExtractionError):
        extract_bundle("no delimiters here")
