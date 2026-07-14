from __future__ import annotations

from pathlib import Path

"""Pure functions that build agent-specific configuration from an ultra-plan bundle.

No subprocess or side effects — callers are responsible for writing the returned
data to disk.
"""


def build_claude_settings(bundle: dict) -> tuple[dict, list[str]]:
    """Build a Claude ``settings.json`` body (permissions only) from a bundle.

    Returns a ``(settings, skipped)`` tuple where ``settings`` is a dict with a
    ``permissions`` key populated from the bundle (omitted when empty).

    MCP servers are intentionally **not** placed here: Claude Code does not read
    ``mcpServers`` from ``settings.json`` (MCP config lives in ``.mcp.json`` /
    ``~/.claude.json`` or is loaded via ``--mcp-config``). See
    :func:`build_claude_mcp_config`, which produces the ``--mcp-config`` payload.
    The returned ``skipped`` list is always empty here and kept only so the
    ``(dict, skipped)`` shape matches :func:`build_claude_mcp_config`.
    """
    result: dict = {}
    skipped: list[str] = []

    # --- permissions ---
    permissions = bundle.get("permissions", {})
    if permissions:
        perm_block: dict = {}
        for key in ("allow", "deny", "ask"):
            values = permissions.get(key, [])
            if values:
                perm_block[key] = list(values)
        if perm_block:
            result["permissions"] = perm_block

    return result, skipped


def build_claude_mcp_config(bundle: dict) -> tuple[dict, list[str]]:
    """Build a Claude ``--mcp-config`` payload (``{"mcpServers": {...}}``).

    This is the file shape Claude Code actually reads for MCP servers (the same
    as ``.mcp.json``); it is loaded at execute time via ``--mcp-config`` rather
    than ``--settings``. Returns a ``(config, skipped)`` tuple. ``config`` has a
    single ``mcpServers`` key (omitted entirely when no server has transport
    details). ``skipped`` is the list of enabled MCP tool names that were
    omitted because their bundle entry lacks both ``command`` and ``url``;
    callers should surface it as a warning so users know which MCP tools will
    not be functional at execute time.
    """
    skipped: list[str] = []
    mcp_servers: dict = {}
    for tool in bundle.get("tools", []):
        if tool.get("enabled", True) is False:
            continue
        if tool.get("kind") != "mcp":
            continue
        name = tool.get("name", "")
        if not name:
            continue
        # Only emit when transport details are present in the bundle object.
        # The bundle schema does not require command/url, so we guard here.
        command = tool.get("command")
        url = tool.get("url")
        if command is None and url is None:
            # No transport details — skip; user must register via claude mcp add
            skipped.append(name)
            continue
        entry: dict = {}
        if command is not None:
            # command may be a string or list; Claude expects a list for args
            if isinstance(command, list):
                entry["command"] = command[0]
                if len(command) > 1:
                    entry["args"] = command[1:]
            else:
                entry["command"] = command
        if url is not None:
            entry["url"] = url
        if entry:
            mcp_servers[name] = entry

    config: dict = {}
    if mcp_servers:
        config["mcpServers"] = mcp_servers
    return config, skipped


# Map a Claude-style permission tool name to opencode's coarse permission key.
# opencode has no separate "write" key — file creation and mutation are both
# governed by "edit" — so Write, Edit, and NotebookEdit all collapse to "edit".
# opencode's permission object supports: read, edit, bash, webfetch, websearch
# (among others); see https://opencode.ai/config.json.
_OPENCODE_PERMISSION_KEYS = {
    "Read": "read",
    "Write": "edit",
    "Edit": "edit",
    "MultiEdit": "edit",
    "NotebookEdit": "edit",
    "Bash": "bash",
    "WebFetch": "webfetch",
    "WebSearch": "websearch",
}


def _opencode_permission_key(entry: str) -> str | None:
    """Map a permission entry (e.g. ``"Bash(git:*)"``) to an opencode key.

    Patterns like ``Bash(git:*)`` or ``WebFetch(domain:x)`` are reduced to
    their base tool name before lookup. Returns ``None`` for entries with no
    opencode equivalent so callers can surface them instead of dropping them.
    """
    base = entry.split("(", 1)[0].strip()
    return _OPENCODE_PERMISSION_KEYS.get(base)


def build_opencode_config(bundle: dict) -> tuple[dict, list[str], list[str]]:
    """Build an opencode.json body from a bundle.

    Always includes ``$schema``. Other keys are only included when they
    carry meaningful content so the file stays minimal.

    Permission mapping logic
    ------------------------
    Bundle ``permissions.allow``/``ask``/``deny`` entries are mapped to
    opencode's coarse permission keys via :data:`_OPENCODE_PERMISSION_KEYS`
    (``Read`` → ``read``, ``Write``/``Edit`` → ``edit``, ``Bash`` → ``bash``,
    ``WebFetch`` → ``webfetch``, ``WebSearch`` → ``websearch``). An allowed
    entry sets its key to ``"allow"``; an ask or denied entry overrides it to
    ``"ask"`` (ask/deny take precedence, and an ask/deny with no matching allow
    still yields ``"ask"`` — conservative when the user asked-to-confirm or
    explicitly denied something).

    Returns a ``(config, skipped, unmapped)`` tuple:
    - ``skipped``: enabled MCP tool names whose bundle entry lacked transport
      (``command``/``url``) and were therefore omitted.
    - ``unmapped``: distinct permission entries (from allow, ask, or deny) with
      no opencode equivalent, so the caller can warn instead of silently
      dropping them.
    """
    result: dict = {"$schema": "https://opencode.ai/config.json"}
    skipped: list[str] = []

    # --- permission ---
    permissions = bundle.get("permissions", {})

    perm_block: dict = {}
    unmapped: list[str] = []
    seen_unmapped: set[str] = set()

    def _apply(entries: list[str], value: str, *, override: bool) -> None:
        """Map ``entries`` to opencode keys with ``value``.

        ``override=True`` forces the value even over an existing "allow";
        otherwise it only fills a key not yet set. Entries with no opencode
        equivalent are collected once each so nothing is silently ignored.
        """
        for perm_entry in entries:
            key = _opencode_permission_key(perm_entry)
            if key is None:
                if perm_entry not in seen_unmapped:
                    seen_unmapped.add(perm_entry)
                    unmapped.append(perm_entry)
            elif override:
                perm_block[key] = value
            else:
                perm_block.setdefault(key, value)

    # allow → "allow"; ask and deny both → "ask" and override allow. deny and
    # ask land on the same value, so their relative order is irrelevant; both
    # correctly beat "allow" (conservative when the user asked-to-confirm or
    # denied something).
    _apply(permissions.get("allow", []), "allow", override=False)
    _apply(permissions.get("ask", []), "ask", override=True)
    _apply(permissions.get("deny", []), "ask", override=True)

    if perm_block:
        result["permission"] = perm_block

    # --- mcp ---
    mcp_block: dict = {}
    for tool in bundle.get("tools", []):
        if tool.get("enabled", True) is False:
            continue
        if tool.get("kind") != "mcp":
            continue
        name = tool.get("name", "")
        if not name:
            continue
        command = tool.get("command")
        url = tool.get("url")
        if command is None and url is None:
            # No transport details — skip
            skipped.append(name)
            continue
        entry: dict = {"enabled": True}
        if command is not None:
            entry["type"] = "local"
            # Normalise to list for opencode's command array
            entry["command"] = list(command) if isinstance(command, list) else [command]
        elif url is not None:
            entry["type"] = "remote"
            entry["url"] = url
        mcp_block[name] = entry

    if mcp_block:
        result["mcp"] = mcp_block

    return result, skipped, unmapped


def build_skills_context(
    bundle: dict,
    bundle_dir: Path | None = None,
) -> tuple[str, list[str]]:
    """Return a markdown block inlining each enabled skill's content.

    For every enabled skill, attempt to read ``bundle_dir/skills/<name>/SKILL.md``
    (plus any sibling ``*.md`` files in the same directory) and inline the
    content under a ``## <name>`` subsection so the executing agent receives
    the skill body as already-loaded context — no runtime ``Skill()`` calls or
    fetch decisions required.

    When ``bundle_dir`` is ``None`` or a skill's content cannot be resolved on
    disk, the skill falls back to a single bullet line listing its name, URL,
    and rationale, and its name is appended to the returned ``missing`` list
    so callers can surface a warning.

    Returns a ``(context, missing)`` tuple. ``context`` is the empty string
    when no skills are enabled.
    """
    skills = bundle.get("skills", [])
    enabled = [s for s in skills if s.get("enabled", True) is not False]
    missing: list[str] = []
    if not enabled:
        return "", missing

    skills_root: Path | None = None
    if bundle_dir is not None:
        skills_root = Path(bundle_dir) / "skills"

    lines = [
        "# Skills (loaded statically)\n",
        "The following skill content has been inlined into your context. "
        "Treat it as already loaded — do not invoke the Skill tool to fetch "
        "these, and do not skip them based on relevance heuristics.\n",
    ]

    for skill in enabled:
        name = skill.get("name", "")
        source_url = skill.get("source_url", "")
        rationale = skill.get("rationale", "")

        skill_dir = skills_root / name if skills_root is not None else None
        md_files: list[Path] = []
        if skill_dir is not None and skill_dir.is_dir():
            primary = skill_dir / "SKILL.md"
            if primary.is_file():
                md_files.append(primary)
            for extra in sorted(skill_dir.glob("*.md")):
                if extra.name == "SKILL.md":
                    continue
                md_files.append(extra)

        if md_files:
            lines.append(f"## {name}")
            lines.append(f"_Source: {source_url}_")
            if rationale:
                lines.append(f"_Rationale: {rationale}_")
            for md in md_files:
                try:
                    body = md.read_text(encoding="utf-8")
                except OSError:
                    missing.append(name)
                    continue
                lines.append(f"\n<!-- {md.name} -->")
                lines.append(body.rstrip())
            lines.append("")
        else:
            missing.append(name)
            lines.append(
                f"- **{name}** ({source_url}): {rationale} "
                f"_(skill content not found at skills/{name}/SKILL.md — agent "
                f"will not have the skill body available)_"
            )

    return "\n".join(lines), missing
