from __future__ import annotations

"""Fetch skill bodies into a bundle directory after the human review gate.

The static-skill-inlining path (:func:`ultra_plan.agent_setup.build_skills_context`)
reads each enabled skill's body from ``<bundle_dir>/skills/<name>/SKILL.md`` (plus
any sibling ``*.md``). This module is the *producer* for those files: it downloads
them from each skill's ``source_url``.

Security posture: fetching runs only *after* a bundle has been reviewed and
confirmed, so the source URLs are operator-approved. Even so, this fetcher is
deliberately conservative:

  - Only a small GitHub host allowlist is contacted (``github.com``,
    ``raw.githubusercontent.com``, ``api.github.com``) — no arbitrary or
    internal hosts, so a crafted ``source_url`` cannot drive an SSRF.
  - HTTPS only; cross-host redirects to non-allowlisted hosts are refused.
  - Skill and file names are validated against path traversal before any write.
  - Per-file byte and per-skill file-count caps bound resource use.
  - A ``GITHUB_TOKEN``/``GH_TOKEN`` (if set) is sent only to ``api.github.com``.

Failures are best-effort and isolated per skill: a skill that cannot be fetched
is reported in the ``failed`` list and left to the URL-bullet fallback in
``build_skills_context``.
"""

import json
import os
import re
import urllib.error
import urllib.request
from http.client import HTTPMessage
from pathlib import Path
from typing import IO
from urllib.parse import quote, urlsplit

from ._logging import get_logger

log = get_logger(__name__)

_ALLOWED_HOSTS = frozenset({"github.com", "raw.githubusercontent.com", "api.github.com"})
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_GH_PATH_RE = re.compile(
    r"^/(?P<owner>[^/]+)/(?P<repo>[^/]+)/(?P<kind>tree|blob)/(?P<ref>[^/]+)(?:/(?P<path>.*))?$"
)
_MAX_FILE_BYTES = 1 * 1024 * 1024  # 1 MiB per markdown file
_MAX_FILES_PER_SKILL = 50
_HTTP_TIMEOUT = 15  # seconds per request
_USER_AGENT = "ultra-plan-skill-fetch"


def _is_safe_name(name: str) -> bool:
    return bool(name) and name not in (".", "..") and _SAFE_NAME_RE.match(name) is not None


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that leave the GitHub host allowlist."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        host = (urlsplit(newurl).hostname or "").lower()
        if host not in _ALLOWED_HOSTS:
            raise urllib.error.HTTPError(
                newurl, code, f"redirect to disallowed host {host!r}", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirectHandler())


def _fetch_bytes(url: str, *, accept: str | None = None) -> bytes:
    """Fetch *url* (HTTPS + GitHub-allowlisted host only), capped at the size limit."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ValueError(f"refusing non-https URL: {url}")
    host = (parts.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise ValueError(f"refusing host outside GitHub allowlist: {host or '(none)'}")

    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    if accept:
        req.add_header("Accept", accept)
    # Only attach credentials to the GitHub API host; never to raw/redirect targets.
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and host == "api.github.com":
        req.add_header("Authorization", f"Bearer {token}")

    with _opener.open(req, timeout=_HTTP_TIMEOUT) as resp:
        data: bytes = resp.read(_MAX_FILE_BYTES + 1)
    if len(data) > _MAX_FILE_BYTES:
        raise ValueError(f"file exceeds {_MAX_FILE_BYTES}-byte cap: {url}")
    return data


def _parse_github_url(source_url: str) -> tuple[str, str, str, str, str] | None:
    """Parse a github.com tree/blob URL into ``(kind, owner, repo, ref, path)``.

    Returns None for any URL that is not a github.com tree/blob URL.
    """
    parts = urlsplit(source_url)
    if (parts.hostname or "").lower() != "github.com":
        return None
    m = _GH_PATH_RE.match(parts.path)
    if not m:
        return None
    return (
        m.group("kind"),
        m.group("owner"),
        m.group("repo"),
        m.group("ref"),
        (m.group("path") or "").strip("/"),
    )


def _github_md_files(owner: str, repo: str, ref: str, path: str) -> list[tuple[str, str]]:
    """Return ``(filename, download_url)`` for each ``*.md`` at the given GitHub path.

    Uses the contents API, which returns a JSON array for a directory or a JSON
    object for a single file. Capped at ``_MAX_FILES_PER_SKILL`` markdown files.
    """
    api = (
        f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}"
        f"/contents/{quote(path, safe='/')}?ref={quote(ref, safe='')}"
    )
    payload = json.loads(_fetch_bytes(api, accept="application/vnd.github+json").decode("utf-8"))
    items = payload if isinstance(payload, list) else [payload]

    out: list[tuple[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "file":
            continue
        fname = item.get("name", "")
        download_url = item.get("download_url")
        if not isinstance(fname, str) or not fname.lower().endswith(".md"):
            continue
        if not isinstance(download_url, str) or not download_url:
            continue
        out.append((fname, download_url))
        if len(out) >= _MAX_FILES_PER_SKILL:
            break
    return out


def fetch_skill(skill: dict, skills_root: Path) -> bool:
    """Fetch one skill's markdown files into ``skills_root/<name>/``.

    Returns True when at least one ``*.md`` file was written. Returns False
    (logging a warning) when the skill name is unsafe, the ``source_url`` is not
    a fetchable GitHub URL, or no markdown content could be retrieved.
    """
    name = skill.get("name", "")
    if not _is_safe_name(name):
        log.warning("skill %r: unsafe name, skipping fetch", name)
        return False

    source_url = skill.get("source_url", "")
    parsed = _parse_github_url(source_url)
    if parsed is None:
        log.warning(
            "skill %s: source_url is not a fetchable GitHub tree/blob URL (%s); skipping",
            name,
            source_url or "(none)",
        )
        return False

    _kind, owner, repo, ref, path = parsed
    try:
        # ValueError covers json.JSONDecodeError (its subclass) from a bad API body.
        md_files = _github_md_files(owner, repo, ref, path)
    except (urllib.error.URLError, ValueError, OSError) as e:
        log.warning("skill %s: failed to list markdown at %s (%s)", name, source_url, e)
        return False

    if not md_files:
        log.warning("skill %s: no .md files found at %s", name, source_url)
        return False

    dest_dir = skills_root / name
    written = 0
    for fname, download_url in md_files:
        if not _is_safe_name(fname) or not fname.lower().endswith(".md"):
            continue
        try:
            body = _fetch_bytes(download_url)
        except (urllib.error.URLError, ValueError, OSError) as e:
            log.warning("skill %s: failed to download %s (%s)", name, fname, e)
            continue
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / fname).write_bytes(body)
        written += 1

    if written == 0:
        log.warning("skill %s: no markdown files could be downloaded", name)
        return False
    return True


def fetch_skills(
    bundle: dict, bundle_dir: Path, *, force: bool = False
) -> tuple[list[str], list[str]]:
    """Fetch bodies for every enabled skill in *bundle* into ``bundle_dir/skills/``.

    Skills whose directory already contains markdown are skipped unless *force*
    is set. Returns a ``(fetched, failed)`` tuple of skill names. Skipped
    (already-present) skills appear in neither list.
    """
    skills_root = Path(bundle_dir) / "skills"
    fetched: list[str] = []
    failed: list[str] = []

    for skill in bundle.get("skills", []):
        if skill.get("enabled", True) is False:
            continue
        name = skill.get("name", "")
        dest = skills_root / name if _is_safe_name(name) else None
        if not force and dest is not None and dest.is_dir() and any(dest.glob("*.md")):
            continue  # already populated; leave it
        if fetch_skill(skill, skills_root):
            fetched.append(name)
        else:
            failed.append(name)

    return fetched, failed
