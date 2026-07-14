from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import ultra_plan.skills_fetch as sf
from ultra_plan.cli import main


def _bundle_with_github_skill(**skill_overrides) -> dict:
    skill = {
        "name": "python-skill",
        "source_url": "https://github.com/anthropics/skills/tree/main/python",
        "origin": "anthropic",
        "install": "git clone https://github.com/anthropics/skills",
        "rationale": "Python scaffolding.",
    }
    skill.update(skill_overrides)
    return {
        "task": "demo",
        "expected_outcome": "A working solution with tests and documentation.",
        "skills": [skill],
        "tools": [],
        "permissions": {"allow": ["WebFetch"], "deny": []},
        "plan_markdown": "## Plan\n1. Step",
        "prompt_recommendations": "- Be explicit.",
    }


def _pinning_fetch(commit_sha, listing, raw_bodies):
    def inner(url, *, accept=None):
        if "/commits/" in url:
            return json.dumps({"sha": commit_sha}).encode("utf-8")
        if "api.github.com" in url and "/contents/" in url:
            return json.dumps(listing).encode("utf-8")
        for base, body in raw_bodies.items():
            if url.endswith(base):
                return body
        raise ValueError(f"unexpected url {url}")
    return inner


def test_pin_skills_happy_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    bundle = _bundle_with_github_skill()
    (bundle_dir / "bundle.json").write_text(json.dumps(bundle, indent=2))

    sha = "a" * 40
    body = b"# pinned skill body"
    listing = [
        {
            "type": "file",
            "name": "SKILL.md",
            "path": "python/SKILL.md",
            "download_url": "https://raw.githubusercontent.com/anthropics/skills/main/python/SKILL.md",
        }
    ]
    monkeypatch.setattr(sf, "_fetch_bytes", _pinning_fetch(sha, listing, {"SKILL.md": body}))

    rc = main(["pin-skills", str(bundle_dir)])
    assert rc == 0

    written = json.loads((bundle_dir / "bundle.json").read_text())
    pinned_skill = written["skills"][0]
    assert pinned_skill["commit_sha"] == sha
    assert pinned_skill["files"] == [
        {"path": "python/SKILL.md", "sha256": hashlib.sha256(body).hexdigest()}
    ]

    # A subsequent execute needs no --allow-unpinned: fetch_skill succeeds using
    # the pinned commit SHA + hash straight from the rewritten bundle.json.
    assert sf.fetch_skill(pinned_skill, bundle_dir / "skills") is True


def test_pin_skills_exit_code_1_when_enabled_skill_stays_unpinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    bundle = _bundle_with_github_skill()
    (bundle_dir / "bundle.json").write_text(json.dumps(bundle, indent=2))

    def boom(url, *, accept=None):
        raise ValueError("rate limited")

    monkeypatch.setattr(sf, "_fetch_bytes", boom)

    caplog.set_level("WARNING", logger="ultra_plan.cli")
    rc = main(["pin-skills", str(bundle_dir)])
    assert rc == 1

    written = json.loads((bundle_dir / "bundle.json").read_text())
    assert "commit_sha" not in written["skills"][0]

    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert any("python-skill" in r.getMessage() for r in warnings)


def test_pin_skills_idempotent_leaves_already_pinned_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    bundle = _bundle_with_github_skill(
        commit_sha="b" * 40,
        files=[{"path": "python/SKILL.md", "sha256": "c" * 64}],
    )
    (bundle_dir / "bundle.json").write_text(json.dumps(bundle, indent=2))

    monkeypatch.setattr(sf, "_fetch_bytes", lambda *a, **k: pytest.fail("must not fetch"))

    rc = main(["pin-skills", str(bundle_dir)])
    assert rc == 0

    written = json.loads((bundle_dir / "bundle.json").read_text())
    assert written["skills"][0]["commit_sha"] == "b" * 40
    assert written["skills"][0]["files"] == [{"path": "python/SKILL.md", "sha256": "c" * 64}]


def test_pin_skills_missing_bundle(tmp_path: Path, capsys):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()

    rc = main(["pin-skills", str(empty_dir)])
    assert rc == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert "No bundle.json" in captured.err
