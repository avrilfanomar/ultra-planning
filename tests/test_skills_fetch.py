from __future__ import annotations

import json

import pytest

import ultra_plan.skills_fetch as sf

# ---------------------------------------------------------------------------
# URL parsing + name safety
# ---------------------------------------------------------------------------

def test_parse_github_tree():
    assert sf._parse_github_url("https://github.com/o/r/tree/main/src/p") == (
        "tree", "o", "r", "main", "src/p"
    )


def test_parse_github_blob():
    assert sf._parse_github_url("https://github.com/o/r/blob/v1.2/SKILL.md") == (
        "blob", "o", "r", "v1.2", "SKILL.md"
    )


def test_parse_github_root_tree():
    assert sf._parse_github_url("https://github.com/o/r/tree/main") == (
        "tree", "o", "r", "main", ""
    )


def test_parse_non_github_returns_none():
    assert sf._parse_github_url("https://gitlab.com/o/r/tree/main") is None
    # github.com but no tree/blob segment
    assert sf._parse_github_url("https://github.com/o/r") is None


@pytest.mark.parametrize("name,ok", [
    ("my-skill", True),
    ("SKILL.md", True),
    ("a_b.c-1", True),
    ("..", False),
    (".", False),
    ("../evil", False),
    ("a/b", False),
    ("", False),
])
def test_is_safe_name(name, ok):
    assert sf._is_safe_name(name) is ok


# ---------------------------------------------------------------------------
# _fetch_bytes guards (no network: these reject before opening a connection)
# ---------------------------------------------------------------------------

def test_fetch_bytes_rejects_non_https():
    with pytest.raises(ValueError, match="non-https"):
        sf._fetch_bytes("http://github.com/o/r")


def test_fetch_bytes_rejects_disallowed_host():
    with pytest.raises(ValueError, match="allowlist"):
        sf._fetch_bytes("https://evil.example.com/x")


# ---------------------------------------------------------------------------
# fetch_skill / fetch_skills (network mocked at _fetch_bytes)
# ---------------------------------------------------------------------------

def _fake_fetch(api_payload, files):
    def inner(url, *, accept=None):
        if "api.github.com" in url:
            return json.dumps(api_payload).encode("utf-8")
        for fname, body in files.items():
            if url.endswith(fname):
                return body.encode("utf-8")
        raise ValueError(f"unexpected url {url}")
    return inner


def test_fetch_skill_downloads_md_files(tmp_path, monkeypatch):
    api = [
        {"type": "file", "name": "SKILL.md",
         "download_url": "https://raw.githubusercontent.com/o/r/main/p/SKILL.md"},
        {"type": "file", "name": "extra.md",
         "download_url": "https://raw.githubusercontent.com/o/r/main/p/extra.md"},
        {"type": "file", "name": "ignore.txt",
         "download_url": "https://raw.githubusercontent.com/o/r/main/p/ignore.txt"},
        {"type": "dir", "name": "sub", "download_url": None},
    ]
    monkeypatch.setattr(sf, "_fetch_bytes", _fake_fetch(api, {"SKILL.md": "# body", "extra.md": "extra"}))

    skill = {"name": "my-skill", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.fetch_skill(skill, tmp_path) is True
    assert (tmp_path / "my-skill" / "SKILL.md").read_text() == "# body"
    assert (tmp_path / "my-skill" / "extra.md").read_text() == "extra"
    assert not (tmp_path / "my-skill" / "ignore.txt").exists()


def test_fetch_skill_blob_single_file(tmp_path, monkeypatch):
    api = {"type": "file", "name": "SKILL.md",
           "download_url": "https://raw.githubusercontent.com/o/r/main/p/SKILL.md"}
    monkeypatch.setattr(sf, "_fetch_bytes", _fake_fetch(api, {"SKILL.md": "blob body"}))

    skill = {"name": "blobby", "source_url": "https://github.com/o/r/blob/main/p/SKILL.md"}
    assert sf.fetch_skill(skill, tmp_path) is True
    assert (tmp_path / "blobby" / "SKILL.md").read_text() == "blob body"


def test_fetch_skill_non_github_skipped_without_network(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(sf, "_fetch_bytes", lambda *a, **k: called.append(1))
    skill = {"name": "x", "source_url": "https://example.com/skill"}
    assert sf.fetch_skill(skill, tmp_path) is False
    assert called == []


def test_fetch_skill_unsafe_name_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "_fetch_bytes", lambda *a, **k: pytest.fail("must not fetch"))
    skill = {"name": "../evil", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.fetch_skill(skill, tmp_path) is False


def test_fetch_skill_no_md_returns_false(tmp_path, monkeypatch):
    api = [{"type": "file", "name": "readme.txt",
            "download_url": "https://raw.githubusercontent.com/o/r/main/p/readme.txt"}]
    monkeypatch.setattr(sf, "_fetch_bytes", _fake_fetch(api, {}))
    skill = {"name": "empty", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.fetch_skill(skill, tmp_path) is False


def test_fetch_skills_skips_present_and_disabled(tmp_path, monkeypatch):
    present = tmp_path / "skills" / "present"
    present.mkdir(parents=True)
    (present / "SKILL.md").write_text("already here")

    calls = []

    def fake_skill(skill, root):
        calls.append(skill["name"])
        return True

    monkeypatch.setattr(sf, "fetch_skill", fake_skill)

    bundle = {
        "skills": [
            {"name": "present", "source_url": "https://github.com/o/r/tree/main/a", "enabled": True},
            {"name": "absent", "source_url": "https://github.com/o/r/tree/main/b", "enabled": True},
            {"name": "off", "source_url": "https://github.com/o/r/tree/main/c", "enabled": False},
        ]
    }
    fetched, failed = sf.fetch_skills(bundle, tmp_path)

    assert "present" not in calls  # already populated → skipped
    assert "off" not in calls  # disabled → skipped
    assert calls == ["absent"]
    assert fetched == ["absent"]
    assert failed == []


def test_fetch_skills_force_refetches_present(tmp_path, monkeypatch):
    present = tmp_path / "skills" / "present"
    present.mkdir(parents=True)
    (present / "SKILL.md").write_text("already here")

    calls = []
    monkeypatch.setattr(sf, "fetch_skill", lambda skill, root: calls.append(skill["name"]) or True)

    bundle = {"skills": [{"name": "present", "source_url": "https://github.com/o/r/tree/main/a"}]}
    fetched, failed = sf.fetch_skills(bundle, tmp_path, force=True)
    assert calls == ["present"]
    assert fetched == ["present"]


def test_fetch_skills_reports_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "fetch_skill", lambda skill, root: False)
    bundle = {"skills": [{"name": "nope", "source_url": "https://example.com/x"}]}
    fetched, failed = sf.fetch_skills(bundle, tmp_path)
    assert fetched == []
    assert failed == ["nope"]
