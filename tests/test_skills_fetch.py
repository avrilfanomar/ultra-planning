from __future__ import annotations

import hashlib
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
        {"type": "file", "name": "SKILL.md", "path": "p/SKILL.md",
         "download_url": "https://raw.githubusercontent.com/o/r/main/p/SKILL.md"},
        {"type": "file", "name": "extra.md", "path": "p/extra.md",
         "download_url": "https://raw.githubusercontent.com/o/r/main/p/extra.md"},
        {"type": "file", "name": "ignore.txt", "path": "p/ignore.txt",
         "download_url": "https://raw.githubusercontent.com/o/r/main/p/ignore.txt"},
        {"type": "dir", "name": "sub", "download_url": None},
    ]
    monkeypatch.setattr(sf, "_fetch_bytes", _fake_fetch(api, {"SKILL.md": "# body", "extra.md": "extra"}))

    # Unpinned skill: only fetched under the explicit allow-unpinned escape hatch.
    skill = {"name": "my-skill", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.fetch_skill(skill, tmp_path, allow_unpinned=True) is True
    assert (tmp_path / "my-skill" / "SKILL.md").read_text() == "# body"
    assert (tmp_path / "my-skill" / "extra.md").read_text() == "extra"
    assert not (tmp_path / "my-skill" / "ignore.txt").exists()


def test_fetch_skill_blob_single_file(tmp_path, monkeypatch):
    api = {"type": "file", "name": "SKILL.md", "path": "p/SKILL.md",
           "download_url": "https://raw.githubusercontent.com/o/r/main/p/SKILL.md"}
    monkeypatch.setattr(sf, "_fetch_bytes", _fake_fetch(api, {"SKILL.md": "blob body"}))

    skill = {"name": "blobby", "source_url": "https://github.com/o/r/blob/main/p/SKILL.md"}
    assert sf.fetch_skill(skill, tmp_path, allow_unpinned=True) is True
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
    api = [{"type": "file", "name": "readme.txt", "path": "p/readme.txt",
            "download_url": "https://raw.githubusercontent.com/o/r/main/p/readme.txt"}]
    monkeypatch.setattr(sf, "_fetch_bytes", _fake_fetch(api, {}))
    skill = {"name": "empty", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.fetch_skill(skill, tmp_path, allow_unpinned=True) is False


def test_fetch_skills_skips_present_and_disabled(tmp_path, monkeypatch):
    present = tmp_path / "skills" / "present"
    present.mkdir(parents=True)
    (present / "SKILL.md").write_text("already here")

    calls = []

    def fake_skill(skill, root, **kwargs):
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
    monkeypatch.setattr(sf, "fetch_skill", lambda skill, root, **kw: calls.append(skill["name"]) or True)

    bundle = {"skills": [{"name": "present", "source_url": "https://github.com/o/r/tree/main/a"}]}
    fetched, failed = sf.fetch_skills(bundle, tmp_path, force=True)
    assert calls == ["present"]
    assert fetched == ["present"]


def test_fetch_skills_reports_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "fetch_skill", lambda skill, root, **kw: False)
    bundle = {"skills": [{"name": "nope", "source_url": "https://example.com/x"}]}
    fetched, failed = sf.fetch_skills(bundle, tmp_path)
    assert fetched == []
    assert failed == ["nope"]


def test_fetch_skills_threads_allow_unpinned(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        sf, "fetch_skill",
        lambda skill, root, allow_unpinned=False: seen.setdefault(skill["name"], allow_unpinned) or True,
    )
    bundle = {"skills": [{"name": "s", "source_url": "https://github.com/o/r/tree/main/a"}]}
    sf.fetch_skills(bundle, tmp_path, allow_unpinned=True)
    assert seen == {"s": True}


# ---------------------------------------------------------------------------
# Pinning + verification (network mocked at _fetch_bytes)
# ---------------------------------------------------------------------------

def _pinning_fetch(commit_sha, listing, raw_bodies):
    """Mock _fetch_bytes for the pinning flow.

    - api commits endpoint -> {"sha": commit_sha}
    - api contents endpoint -> the directory listing (list of dicts)
    - raw.githubusercontent.com/<sha>/<path> -> bytes keyed by basename
    """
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


def test_pin_skill_records_sha_and_hashes(monkeypatch):
    body = b"# pinned skill body"
    sha = "a" * 40
    listing = [{"type": "file", "name": "SKILL.md", "path": "p/SKILL.md",
                "download_url": "https://raw.githubusercontent.com/o/r/main/p/SKILL.md"}]
    monkeypatch.setattr(sf, "_fetch_bytes", _pinning_fetch(sha, listing, {"SKILL.md": body}))

    skill = {"name": "s", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.pin_skill(skill) is True
    assert skill["commit_sha"] == sha
    assert skill["files"] == [
        {"path": "p/SKILL.md", "sha256": hashlib.sha256(body).hexdigest()}
    ]


def test_pin_skill_already_pinned_is_idempotent(monkeypatch):
    monkeypatch.setattr(sf, "_fetch_bytes", lambda *a, **k: pytest.fail("must not fetch"))
    skill = {"name": "s", "source_url": "https://github.com/o/r/tree/main/p",
             "commit_sha": "b" * 40, "files": [{"path": "p/SKILL.md", "sha256": "c" * 64}]}
    assert sf.pin_skill(skill) is True


def test_pin_skill_non_github_returns_false(monkeypatch):
    monkeypatch.setattr(sf, "_fetch_bytes", lambda *a, **k: pytest.fail("must not fetch"))
    skill = {"name": "s", "source_url": "https://example.com/x"}
    assert sf.pin_skill(skill) is False
    assert "commit_sha" not in skill


def test_pin_skill_network_failure_leaves_unpinned(monkeypatch):
    def boom(url, *, accept=None):
        raise ValueError("rate limited")
    monkeypatch.setattr(sf, "_fetch_bytes", boom)
    skill = {"name": "s", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.pin_skill(skill) is False
    assert "commit_sha" not in skill and "files" not in skill


def test_pin_skills_reports_pinned_and_unpinned(monkeypatch):
    sha = "d" * 40
    listing = [{"type": "file", "name": "SKILL.md", "path": "SKILL.md",
                "download_url": "https://raw.githubusercontent.com/o/r/main/SKILL.md"}]

    def fetch(url, *, accept=None):
        # github skill resolves; the non-github skill never reaches here
        if "/commits/" in url:
            return json.dumps({"sha": sha}).encode("utf-8")
        if "/contents/" in url:
            return json.dumps(listing).encode("utf-8")
        return b"body"

    monkeypatch.setattr(sf, "_fetch_bytes", fetch)
    bundle = {"skills": [
        {"name": "gh", "source_url": "https://github.com/o/r/tree/main"},
        {"name": "local", "source_url": "https://example.com/x"},
        {"name": "off", "source_url": "https://github.com/o/r/tree/main", "enabled": False},
    ]}
    pinned, unpinned = sf.pin_skills(bundle)
    assert pinned == ["gh"]
    assert unpinned == ["local"]  # disabled skill skipped entirely


def test_fetch_pinned_verifies_and_writes(tmp_path, monkeypatch):
    body = b"# verified body"
    skill = {
        "name": "s", "source_url": "https://github.com/o/r/tree/main/p",
        "commit_sha": "e" * 40,
        "files": [{"path": "p/SKILL.md", "sha256": hashlib.sha256(body).hexdigest()}],
    }
    monkeypatch.setattr(sf, "_fetch_bytes", lambda url, *, accept=None: body)
    # Pinned skills are fetched even without allow_unpinned.
    assert sf.fetch_skill(skill, tmp_path) is True
    assert (tmp_path / "s" / "SKILL.md").read_bytes() == body


def test_fetch_pinned_refuses_on_sha256_mismatch(tmp_path, monkeypatch):
    skill = {
        "name": "s", "source_url": "https://github.com/o/r/tree/main/p",
        "commit_sha": "e" * 40,
        "files": [{"path": "p/SKILL.md", "sha256": hashlib.sha256(b"original").hexdigest()}],
    }
    # Server returns tampered bytes that don't match the recorded hash.
    monkeypatch.setattr(sf, "_fetch_bytes", lambda url, *, accept=None: b"TAMPERED")
    assert sf.fetch_skill(skill, tmp_path) is False
    assert not (tmp_path / "s" / "SKILL.md").exists()


def test_fetch_unpinned_refused_without_flag(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(sf, "_fetch_bytes", lambda *a, **k: called.append(1) or b"")
    skill = {"name": "s", "source_url": "https://github.com/o/r/tree/main/p"}
    assert sf.fetch_skill(skill, tmp_path) is False
    assert called == []  # refused before any network call
