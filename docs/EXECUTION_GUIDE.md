# Execution Guide

How `ultra-plan execute` turns a bundle into a running task. For the planning phase and overall architecture, see [ARCHITECTURE.md](ARCHITECTURE.md).

## Usage

```bash
ultra-plan execute <bundle-dir> [--agent claude|opencode] [--headless] [--cwd <path>] [--dry-run]
```

The bundle must already exist (created by `ultra-plan run`). `<bundle-dir>` is the directory containing `bundle.json`.

## What happens

1. **Load** `bundle.json` from `<bundle-dir>`.
2. **Materialize** the agent config into the bundle directory:
   - Claude → `settings.json` (permissions only) plus, when any enabled MCP
     tool carries transport, a separate `mcp-servers.json`. MCP servers are
     **not** written into `settings.json` — Claude Code does not read them from
     there; `mcp-servers.json` is passed via `--mcp-config --strict-mcp-config`.
   - Opencode → `opencode.json` (coarse `permission` fields + `mcp` block)
3. **Build** the execution prompt by concatenating, in order: `# Skills`, `# Instructions` (from `prompt_recommendations`), `# Expected Outcome`, `# Plan` (from `plan_markdown`), `# Task`.
4. **Build** the tool allowlist (`--allowedTools`):
   - `kind: "mcp"` (enabled) → `mcp__<name>__*` wildcard
   - `kind: "cli"`/`"lib"` → **nothing**: these are install-only resources, not
     runtime agent tools, so they never appear in the allowlist. Built-in tools
     (e.g. `WebSearch`, `Write`) are auto-approved via `permissions.allow` in
     `settings.json`, not through this list.
   - skip tools with `enabled: false`
5. **Launch** the agent CLI as a subprocess with the prompt, allowlist, and config path.

## Working directory

By default execution runs in the bundle directory, so the agent finds `settings.json`/`opencode.json` automatically and writes artifacts there.

With `--cwd <path>`, the agent runs in `<path>` instead:
- For Claude, `--settings <bundle-dir>/settings.json` is passed explicitly, so the config path doesn't matter.
- For Opencode, `opencode.json` is copied into `<path>` so Opencode's cwd-walking config discovery still finds it.

Use `--cwd` when the bundle lives separately from the codebase you want the agent to modify.

## Interactive vs headless

**Interactive (default)** streams agent output to the terminal. Useful for development; user can interrupt or answer prompts.

**`--headless`** runs the agent non-interactively and emits JSON:

```bash
ultra-plan execute ./ultra-plan/my-task --headless > result.json
```

Translates to `claude --print --output-format json ...` or `opencode run --dangerously-skip-permissions --format json ...`. If the agent expects user input that never comes, the run will hang — make sure the plan and expected outcome leave nothing ambiguous, and validate interactively first.

## Dry run

`--dry-run` performs steps 1–4 above exactly as a real run — config
materialization, skill fetch (unless `--no-fetch-skills`), prompt assembly —
then writes the assembled prompt to `execution-prompt.md` in the bundle
directory, prints the exact agent argv and the list of files written, and
exits 0. It skips the confirmation prompt (interactive) and the `--yes`
requirement (headless), and step 5 — launching the subprocess — never
happens. Use it to audit the last gate between review and a running agent, or
to debug a materialized `settings.json`/`mcp-servers.json` without waiting on
a live agent run.

```bash
$ ultra-plan execute ./ultra-plan/calc --dry-run --no-fetch-skills
[ultra-plan] Dry run: execute would launch:
  agent: claude
  cwd: /home/you/project/ultra-plan/calc
  argv: claude --allowedTools mcp__postgres-mcp__* --settings /home/you/project/ultra-plan/calc/settings.json --mcp-config /home/you/project/ultra-plan/calc/mcp-servers.json --strict-mcp-config
  + prompt appended as a positional argument (written to /home/you/project/ultra-plan/calc/execution-prompt.md)
  files written (3):
    /home/you/project/ultra-plan/calc/settings.json
    /home/you/project/ultra-plan/calc/mcp-servers.json
    /home/you/project/ultra-plan/calc/execution-prompt.md
```

With `--headless --dry-run`, the printed argv includes `-p --output-format json` and the note switches to "prompt piped via stdin" — matching exactly what a real headless run would do.

## Example: Claude config materialization

Bundle input:
```json
{
  "permissions": {"allow": ["Write", "Edit"], "deny": ["Bash(rm:*)"]},
  "tools": [
    {"name": "postgres-mcp", "kind": "mcp", "enabled": true,
     "command": ["npx", "-y", "@modelcontextprotocol/server-postgres"]}
  ]
}
```

Generated `settings.json` (permissions only):
```json
{
  "permissions": {"allow": ["Write", "Edit"], "deny": ["Bash(rm:*)"]}
}
```

Generated `mcp-servers.json` (separate file, passed via `--mcp-config`):
```json
{
  "mcpServers": {
    "postgres-mcp": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-postgres"]
    }
  }
}
```

Launched as:
`claude … --settings <dir>/settings.json --mcp-config <dir>/mcp-servers.json --strict-mcp-config --allowedTools mcp__postgres-mcp__*`.

`ultra-plan execute <dir> --dry-run` against this same bundle prints that
exact argv (see *Dry run* above) instead of launching it.

## Iterating on a bundle

The bundle is the source of truth — edit `bundle.json` and re-run `execute`. The materialized config is regenerated each time.

```bash
# Tighten permissions, then re-run
$EDITOR ./ultra-plan/my-task/bundle.json
ultra-plan execute ./ultra-plan/my-task
```

## Troubleshooting

**`No bundle.json found at <dir>`** — run `ultra-plan run "<task>"` first.

**`claude CLI not found on PATH`** — install the agent CLI (Claude Code, or `pip install opencode-ai`).

**Permission denied during execution** — the tool wasn't enabled in the bundle, or the permission isn't in `permissions.allow`. Inspect with:
```bash
jq '.permissions, .tools' ./ultra-plan/my-task/bundle.json
cat ./ultra-plan/my-task/settings.json
```
Or just run `execute --dry-run` first and read the printed `--allowedTools` list and `settings.json` path. Then edit `bundle.json` and re-execute.

**MCP server fails to start** — test the command directly (e.g. `npx -y @modelcontextprotocol/server-filesystem /tmp`) to surface the real error. Ensure Node.js is installed for `npx`-based servers.

**Headless run hangs** — the agent is waiting for input it can't get. Make the plan and expected outcome unambiguous, or debug interactively.

**Artifacts written to the wrong place** — the agent ran in the bundle directory by default; pass `--cwd <project-dir>` to redirect, or `cd` there and pass an absolute bundle path.

**Opencode warns about missing `opencode.json`** — you used `--cwd` and the config copy didn't land. Check that `<cwd>/opencode.json` exists; otherwise omit `--cwd` and run from the bundle directory.
