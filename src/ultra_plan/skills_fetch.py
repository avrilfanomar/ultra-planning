from __future__ import annotations

"""Fetch skill bodies into a bundle directory after the human review gate.

The static-skill-inlining path (:func:`ultra_plan.agent_setup.build_skills_context`)
reads each enabled skill's body from ``<bundle_dir>/skills/<name>/SKILL.md`` (plus
any sibling ``*.md``). This module is the *producer* for those files: it downloads
them from each skill's ``source_url``.

Integrity: :func:`pin_skills` (run during ``run_plan``, after validation and
before the review UI) resolves each GitHub skill's ref to an immutable commit
SHA and records a SHA-256 for every ``*.md`` file. :func:`fetch_skill` then
downloads pinned skills *by commit SHA* and verifies those hashes, refusing any
skill whose bytes don't match — so the content reviewed is the content
executed. Skills without a pin are refused unless the caller opts in with
``allow_unpinned``.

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

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from http.client import HTTPMessage
from pathlib import Path, PurePosixPath
from typing import IO
from urllib.parse import quote, urlsplit

from ._logging import get_logger

log = get_logger(__name__)

_ALLOWED_HOSTS = frozenset({"github.com", "raw.githubusercontent.com", "api.github.com"})
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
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


def _resolve_commit_sha(owner: str, repo: str, ref: str) -> str:
    """Resolve a branch/tag/ref to its immutable 40-hex commit SHA via the API.

    Uses ``GET /repos/{owner}/{repo}/commits/{ref}``; the response ``sha`` is the
    commit SHA-1 (a content-addressed identifier — pinning to it neutralizes a
    later force-push or branch move). Raises ``ValueError`` if no valid SHA is
    returned.
    """
    api = (
        f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}"
        f"/commits/{quote(ref, safe='')}"
    )
    payload = json.loads(_fetch_bytes(api, accept="application/vnd.github+json").decode("utf-8"))
    sha = payload.get("sha") if isinstance(payload, dict) else None
    if not isinstance(sha, str) or not _SHA1_RE.match(sha):
        raise ValueError(f"could not resolve commit sha for {owner}/{repo}@{ref}")
    return sha


def _raw_url(owner: str, repo: str, sha: str, repo_path: str) -> str:
    """Build a ``raw.githubusercontent.com`` URL pinned to *sha*.

    The URL is constructed locally (each path segment quoted) rather than taken
    from the contents API's ``download_url``, whose ref is not guaranteed to
    embed *sha* — trusting it could silently defeat the pin.
    """
    quoted = "/".join(quote(seg, safe="") for seg in repo_path.split("/"))
    return f"https://raw.githubusercontent.com/{quote(owner)}/{quote(repo)}/{sha}/{quoted}"


def _github_md_files(owner: str, repo: str, ref: str, path: str) -> list[tuple[str, str, str]]:
    """Return ``(filename, repo_path, download_url)`` for each ``*.md`` at *path*.

    Uses the contents API, which returns a JSON array for a directory or a JSON
    object for a single file. Capped at ``_MAX_FILES_PER_SKILL`` markdown files.
    ``repo_path`` is the file's repo-relative path (used to build pinned raw
    URLs); ``download_url`` is only used on the unpinned fallback path.
    """
    api = (
        f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}"
        f"/contents/{quote(path, safe='/')}?ref={quote(ref, safe='')}"
    )
    payload = json.loads(_fetch_bytes(api, accept="application/vnd.github+json").decode("utf-8"))
    items = payload if isinstance(payload, list) else [payload]

    out: list[tuple[str, str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "file":
            continue
        fname = item.get("name", "")
        repo_path = item.get("path", "")
        download_url = item.get("download_url")
        if not isinstance(fname, str) or not fname.lower().endswith(".md"):
            continue
        if not isinstance(repo_path, str) or not repo_path:
            continue
        if not isinstance(download_url, str) or not download_url:
            continue
        out.append((fname, repo_path, download_url))
        if len(out) >= _MAX_FILES_PER_SKILL:
            break
    return out


def pin_skill(skill: dict) -> bool:
    """Pin one GitHub *skill* to an immutable commit SHA + per-file sha256.

    Mutates *skill* in place, adding ``commit_sha`` and a ``files`` list of
    ``{path, sha256}`` for every ``*.md`` file at the resolved commit. Returns
    True when the skill is pinned (already-pinned skills are left untouched and
    also return True), and False — logging a warning — when it cannot be pinned
    (unsafe name, non-GitHub ``source_url``, or a network/parse failure). This
    is best-effort: callers keep going and let the execute-time gate refuse an
    unpinned skill unless ``--allow-unpinned`` is given.
    """
    if skill.get("commit_sha") and skill.get("files"):
        return True  # already pinned; idempotent

    name = skill.get("name", "")
    if not _is_safe_name(name):
        log.warning("skill %r: unsafe name, cannot pin", name)
        return False

    source_url = skill.get("source_url", "")
    parsed = _parse_github_url(source_url)
    if parsed is None:
        log.warning("skill %s: source_url is not a GitHub tree/blob URL (%s); cannot pin",
                    name, source_url or "(none)")
        return False

    _kind, owner, repo, ref, path = parsed
    try:
        # ValueError covers json.JSONDecodeError (its subclass) from a bad API body.
        sha = _resolve_commit_sha(owner, repo, ref)
        listing = _github_md_files(owner, repo, sha, path)
        files: list[dict] = []
        for _fname, repo_path, _dl in listing:
            body = _fetch_bytes(_raw_url(owner, repo, sha, repo_path))
            files.append({"path": repo_path, "sha256": hashlib.sha256(body).hexdigest()})
    except (urllib.error.URLError, ValueError, OSError) as e:
        log.warning("skill %s: pinning failed (%s); left unpinned", name, e)
        return False

    if not files:
        log.warning("skill %s: no .md files found while pinning %s", name, source_url)
        return False

    skill["commit_sha"] = sha
    skill["files"] = files
    return True


def pin_skills(bundle: dict) -> tuple[list[str], list[str]]:
    """Pin every enabled skill in *bundle* in place (best-effort).

    Returns a ``(pinned, unpinned)`` tuple of skill names. Skills that cannot be
    pinned are left as-is; their bodies are refused at fetch time unless
    ``--allow-unpinned`` is used.
    """
    pinned: list[str] = []
    unpinned: list[str] = []
    for skill in bundle.get("skills", []):
        if skill.get("enabled", True) is False:
            continue
        name = skill.get("name", "")
        if pin_skill(skill):
            pinned.append(name)
        else:
            unpinned.append(name)
    return pinned, unpinned


def _fetch_pinned(
    name: str, owner: str, repo: str, commit_sha: str, files: list, skills_root: Path
) -> bool:
    """Fetch a pinned skill by commit SHA, verifying each file's sha256.

    Every file is downloaded and hashed before anything is written, so a
    mismatch (tampering, or the wrong bytes served) refuses the whole skill and
    never leaves a partially-written directory.
    """
    verified: list[tuple[str, bytes]] = []
    for entry in files:
        if not isinstance(entry, dict):
            log.warning("skill %s: malformed files entry; refusing", name)
            return False
        repo_path = entry.get("path", "")
        want = entry.get("sha256", "")
        basename = PurePosixPath(repo_path).name if repo_path else ""
        if not _is_safe_name(basename) or not basename.lower().endswith(".md"):
            log.warning("skill %s: unsafe pinned path %r; refusing", name, repo_path)
            return False
        try:
            body = _fetch_bytes(_raw_url(owner, repo, commit_sha, repo_path))
        except (urllib.error.URLError, ValueError, OSError) as e:
            log.warning("skill %s: failed to download pinned %s (%s)", name, repo_path, e)
            return False
        got = hashlib.sha256(body).hexdigest()
        if got != want:
            log.warning(
                "skill %s: sha256 mismatch for %s (expected %s, got %s); refusing",
                name, repo_path, want, got,
            )
            return False
        verified.append((basename, body))

    if not verified:
        log.warning("skill %s: pinned files list is empty; nothing to fetch", name)
        return False

    dest_dir = skills_root / name
    dest_dir.mkdir(parents=True, exist_ok=True)
    for basename, body in verified:
        (dest_dir / basename).write_bytes(body)
    return True


def _fetch_unpinned(
    name: str, owner: str, repo: str, ref: str, path: str, source_url: str, skills_root: Path
) -> bool:
    """Fetch an unpinned skill by resolving its (mutable) ref live.

    Only reached when ``--allow-unpinned`` was passed. No integrity guarantee:
    the content is whatever the ref serves at fetch time.
    """
    try:
        md_files = _github_md_files(owner, repo, ref, path)
    except (urllib.error.URLError, ValueError, OSError) as e:
        log.warning("skill %s: failed to list markdown at %s (%s)", name, source_url, e)
        return False

    if not md_files:
        log.warning("skill %s: no .md files found at %s", name, source_url)
        return False

    dest_dir = skills_root / name
    written = 0
    for fname, _repo_path, download_url in md_files:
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


def fetch_skill(skill: dict, skills_root: Path, *, allow_unpinned: bool = False) -> bool:
    """Fetch one skill's markdown files into ``skills_root/<name>/``.

    A skill carrying ``commit_sha`` + ``files`` is fetched **by commit SHA** and
    each file's sha256 is verified; a mismatch refuses the skill. A skill that
    was never pinned is refused unless *allow_unpinned* is set, in which case
    its current ref is resolved and fetched with no integrity check.

    Returns True when at least one ``*.md`` file was written. Returns False
    (logging a warning) when the skill name is unsafe, the ``source_url`` is not
    a fetchable GitHub URL, the skill is unpinned and *allow_unpinned* is False,
    a verification fails, or no markdown content could be retrieved.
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

    commit_sha = skill.get("commit_sha")
    files = skill.get("files")
    if commit_sha and files:
        return _fetch_pinned(name, owner, repo, commit_sha, files, skills_root)

    if not allow_unpinned:
        log.warning(
            "skill %s: not pinned (no commit_sha/files); refusing to fetch. "
            "Re-plan to pin it, or pass --allow-unpinned to fetch the current ref.",
            name,
        )
        return False
    return _fetch_unpinned(name, owner, repo, ref, path, source_url, skills_root)


def fetch_skills(
    bundle: dict, bundle_dir: Path, *, force: bool = False, allow_unpinned: bool = False
) -> tuple[list[str], list[str]]:
    """Fetch bodies for every enabled skill in *bundle* into ``bundle_dir/skills/``.

    Skills whose directory already contains markdown are skipped unless *force*
    is set. *allow_unpinned* is threaded to :func:`fetch_skill` to permit
    fetching skills that were never pinned. Returns a ``(fetched, failed)``
    tuple of skill names. Skipped (already-present) skills appear in neither
    list.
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
        if fetch_skill(skill, skills_root, allow_unpinned=allow_unpinned):
            fetched.append(name)
        else:
            failed.append(name)

    return fetched, failed
