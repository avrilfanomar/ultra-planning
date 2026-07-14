from __future__ import annotations

from pathlib import Path

PROMPTS_DIR = Path(__file__).parent
SOURCES_DIR = PROMPTS_DIR / "sources"
KNOWN_SOURCES: tuple[str, ...] = ("github", "mcp", "anthropic", "web")
PRESETS: dict[str, tuple[str, ...]] = {
    "wide": KNOWN_SOURCES,
    "local-only": (),
}


def render_prompt(task: str, sources: list[str]) -> str:
    parts: list[str] = [(PROMPTS_DIR / "system.md").read_text(encoding="utf-8")]
    for src in sources:
        if src not in KNOWN_SOURCES:
            raise ValueError(f"Unknown source: {src}")
        parts.append((SOURCES_DIR / f"{src}.md").read_text(encoding="utf-8"))
    parts.append(f"## Task\n\n{task}\n")
    return "\n\n".join(parts)


def render_revision_prompt(task: str, current_bundle: dict, feedback: str) -> str:
    """Render the re-plan prompt: system constraints + current bundle + feedback.

    The revision runs under the same `system.md` constraints as the initial
    plan (same output format, delimiters, and schema rules); the revision
    template embeds the original task, the current bundle JSON, and the
    reviewer's feedback. Placeholders are filled by literal substitution (not
    `str.format`) so brace-heavy JSON and feedback text pass through untouched.
    """
    import json

    template = (PROMPTS_DIR / "revision.md").read_text(encoding="utf-8")
    filled = (
        template.replace("{{TASK}}", task)
        .replace("{{CURRENT_BUNDLE}}", json.dumps(current_bundle, indent=2))
        .replace("{{FEEDBACK}}", feedback)
    )
    return "\n\n".join([(PROMPTS_DIR / "system.md").read_text(encoding="utf-8"), filled])


def resolve_sources(sources_flag: str | None, preset: str) -> list[str]:
    if sources_flag:
        items = [s.strip() for s in sources_flag.split(",") if s.strip()]
        for s in items:
            if s not in KNOWN_SOURCES:
                raise ValueError(f"Unknown source: {s}")
        return items
    if preset not in PRESETS:
        raise ValueError(f"Unknown preset: {preset}")
    return list(PRESETS[preset])
