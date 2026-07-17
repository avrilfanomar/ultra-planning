# ultra-plan

[![CI](https://github.com/avrilfanomar/ultra-planning/actions/workflows/ci.yml/badge.svg)](https://github.com/avrilfanomar/ultra-planning/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/ultra-plan)](https://pypi.org/project/ultra-plan/)
[![Python versions](https://img.shields.io/pypi/pyversions/ultra-plan)](https://pypi.org/project/ultra-plan/)
[![License](https://img.shields.io/pypi/l/ultra-plan)](LICENSE)

ultra-plan is a CLI that produces a reviewable bundle of skills, tools, MCP
servers, and permission patches for a task by delegating discovery to
a headless agent (Claude Code by default; opencode also supported). The
bundle is written to disk; nothing is installed.

Planned work is tracked in [ROADMAP.md](ROADMAP.md).

## WHY ULTRA-PLAN

Many agent setups let the agent configure its own tools and permissions as it
goes, with no chance to review before anything runs. ultra-plan instead writes
a reviewable bundle to disk — skills, tools, MCP servers, and a permission
patch — and stops for a human review gate before any of it executes. Skills
fetched from GitHub are pinned to an immutable commit SHA and verified by
SHA-256, so what you reviewed is what actually runs (see *Skill pinning*
below). The permission patch and tool list are scoped to the task rather than
granted wholesale, and every item is editable or toggleable before you
confirm. ultra-plan only writes files; nothing is installed or executed until
you approve it.

![The ultra-plan review UI: six panels showing the expected outcome, prompt
recommendations, plan, skills, tools, and permission patch for a bundle, with a
Confirm button.](docs/media/review-ui.png)

*The review UI for the sample bundle — every skill, tool, and permission is
editable and toggleable before you confirm. See the [walkthrough](#walkthrough).*

![Review flow: toggle a skill, edit a permission, save draft, confirm](docs/media/review-flow.gif)

*Toggling a skill, editing a permission, saving a draft, and confirming — recorded against the sample bundle.*

## WHAT IS IN A BUNDLE

A bundle is a directory under `--out` (default `./ultra-plan/<slug>/`)
containing:

    bundle.json                 canonical, validated bundle
    preflight-settings.json     permissions used during planning (claude)
    preflight-config.json       permissions used during planning (opencode)

The review UI (`index.html`, `app.js`, `style.css`) is served locally from the
installed package; it is not copied into the bundle directory.

After you click Confirm in the review UI, the server also writes:

    expected-outcome.md         deliverables and success criteria
    skills.json                 enabled skills only
    tools.json                  enabled tools only
    plan.md                     implementation plan
    prompt-recommendations.md   instructions for the executing agent

When `execute` runs, the directory also gains the agent config materialized
from the bundle. For Claude that is `settings.json` (permissions) plus, when any
enabled MCP tool carries transport (`command`/`url`), `mcp-servers.json` (passed
to Claude via `--mcp-config`; Claude does not read MCP servers from
`settings.json`). For opencode it is `opencode.json` (permissions + MCP).
`execute` also downloads enabled skills' bodies into `skills/<name>/` so they
can be inlined into the prompt (`--no-fetch-skills` to skip; fetching is
restricted to GitHub and runs only after the review gate).

## INSTALLING

**Development install:**

    pip install -e .

**User install (via pipx):**

    pipx install ultra-plan

Requires Python 3.10+. The `claude` CLI (or `opencode`) must be on `$PATH`
for live runs.

## USING IT

    ultra-plan "<task>" [flags]
    ultra-plan run "<task>" [flags]
    ultra-plan review <dir>
    ultra-plan fetch-skills <dir>
    ultra-plan pin-skills <dir>
    ultra-plan execute <dir> [flags]

`run` plans a task: it invokes the agent headless, validates the resulting
bundle against JSON schemas, starts a local review server, and opens a
browser. On confirm the final bundle is persisted to `--out`. `--agent`
selects the planning CLI (`claude` or `opencode`), `--model` picks the model
it runs (e.g. `--model opus` for claude, `--model anthropic/claude-sonnet-5`
for opencode), and `--timeout` bounds the planning subprocess.

`review` re-opens the review UI for an existing bundle directory. Pass
`--agent claude` (or `--agent opencode`) to enable the review UI's **Request
changes** button, which re-plans the bundle from your feedback in place (see
*Review and re-plan* below); omit it to review without re-planning (no agent
needed on `$PATH`).

`fetch-skills` downloads enabled skills' bodies from their GitHub `source_url`
into `<dir>/skills/<name>/` so they can be inlined at execute time. `execute`
runs this automatically; the standalone command is for preparing a bundle ahead
of time (or with `--force` to re-fetch).

`pin-skills` repairs an unpinned bundle in place: it pins every enabled GitHub
skill in `<dir>/bundle.json` that isn't already pinned to an immutable commit
SHA + per-file SHA-256 (see *Skill pinning* below), so a subsequent `execute`
needs no `--allow-unpinned`. This is the recovery path when `run`'s pinning
step failed (offline, or rate limited without a `GITHUB_TOKEN`) or when a
bundle was hand-authored. Already-pinned skills are left untouched. Exits 0
when every enabled skill ends up pinned, 1 (naming the skills in a warning)
when any remain unpinned — useful for gating scripts.

`execute` reads `bundle.json`, materializes agent config into the bundle
directory, builds an execution prompt from the plan, prompt recommendations,
expected outcome, and original task, and launches the configured agent. By
default execute is interactive; `--headless` runs non-interactively with
JSON output, and `--model` selects the model the executing agent runs with.
`--dry-run` performs every step up to the launch — config
materialization, skill fetch, prompt assembly — writes the prompt to
`execution-prompt.md`, prints the exact agent argv and the files written, and
exits 0 without prompting for confirmation or starting the agent.

For the full flag list run `ultra-plan <command> --help`.

## WALKTHROUGH

End to end, from a task to a running agent. Live planning needs the `claude`
CLI (or `opencode`) on your `$PATH`; the review step below runs without either.

**1. Plan.** Describe the task; the headless agent discovers candidate skills,
tools, MCP servers, and a permission patch, and writes a validated bundle:

    ultra-plan "Create a simple Python CLI calculator" --out ./ultra-plan/calc

This produces `./ultra-plan/calc/bundle.json` (plus the `preflight-*.json`
permissions used during planning), then starts the review server and opens your
browser.

**2. Review.** You do not have to run `run` to see the UI — any existing bundle
directory can be re-opened. The screenshot above is exactly this command against
the checked-in sample bundle:

    ultra-plan review examples/sample-bundle
    [ultra-plan] review UI: http://127.0.0.1:7788/

Each panel is editable: rewrite the expected outcome, plan, prompt
recommendations, or permission patch in place, and toggle individual skills and
tools on or off. Nothing is written and nothing is installed until you click
**Confirm**.

**Re-plan (optional).** If the plan is wrong in ways that go beyond hand-edits,
expand **Request changes**, describe what to change, and submit. Your current
edits are saved first, then the original task, the current bundle, and your
feedback are handed to the same hardened planning agent (identical preflight to
`run` — scrubbed environment, denied tools, fresh temp working directory). The
revised bundle is validated, re-pinned, written to `bundle.json`, and rendered
in place without restarting the CLI; the agent runs for a few minutes, so the
button and inputs disable while it works. Re-planning is available when the UI
was started with an agent — always after `run`, or after `review <dir> --agent
<claude|opencode>`. Agent or validation failures surface in the status line.

**3. Confirm.** Confirming persists the reviewed decisions next to the bundle:
`expected-outcome.md`, `plan.md`, `prompt-recommendations.md`, and
`skills.json` / `tools.json` (enabled items only).

**4. Execute.** `execute` materializes the agent config from `bundle.json`,
fetches (and verifies — see *Skill pinning*) enabled skill bodies, builds the
execution prompt, and launches the agent with the tools and permissions you
approved:

    ultra-plan execute ./ultra-plan/calc

By default this is interactive; add `--headless` for a non-interactive run with
JSON output. Add `--dry-run` to see exactly what would run — materialized
config, assembled prompt, and agent argv — without launching anything:

    ultra-plan execute ./ultra-plan/calc --dry-run

## SECURITY

The planning agent runs against attacker-controlled web content (search
results, fetched pages, MCP registries), so the preflight run is hardened
against prompt injection:

  - The agent subprocess inherits only a small allowlist of environment
    variables; tokens, API keys, and `AWS_*`/`GITHUB_*` secrets are dropped.
  - The materialized `settings.json` denies `Read`, `Write`, `Edit`,
    `NotebookEdit`, and `Bash` regardless of any `--allowedTools` passed in.
  - `WebFetch` denies a broad set of local and cloud-metadata targets:
    `file://`; `localhost`; IPv4 loopback (`127.0.0.0/8`); IPv6 loopback
    (`::1`), link-local (`fe80::/10`), and unique-local (`fc00::/7`) ranges;
    the AWS metadata endpoint (`169.254.169.254`); and the GCP metadata
    endpoints (`metadata.google.internal`, `metadata.internal`).
  - Prompts are piped via stdin, so leading `-` cannot be parsed as a flag.
  - The agent runs in a fresh temp `cwd` containing only `settings.json`.
  - The preflight permissions are persisted to the bundle directory as
    `preflight-settings.json` (claude) or `preflight-config.json` (opencode)
    for transparency and audit purposes.

**opencode caveat:** opencode's config supports only coarse allow/deny/ask
permissions, so the URL-pattern `WebFetch` denylist above **cannot** be
expressed when planning with `--agent opencode`. Environment scrubbing, the
sandboxed temp `cwd`, and denial of file/edit/bash tools still apply, but SSRF
protection during planning is weaker than with claude. Prefer claude for the
planning (`run`) phase when fetching untrusted web content.

These protections apply to `run` only. `execute` runs with the tools and
permissions you confirmed in the review UI — review them before executing.

Skill bodies fetched for `execute` are pinned: `run` resolves each GitHub skill
to an immutable commit SHA and records a SHA-256 for every file, and `execute`
refuses to run a skill whose downloaded bytes don't match (or that was never
pinned, unless `--allow-unpinned` is passed). See *Skill pinning* below.

See `src/ultra_plan/agents/_env.py` for the environment allowlist.

## SKILL PINNING

Skills are fetched from GitHub, and a mutable ref like `tree/main` can change
between the moment you review a bundle and the moment you execute it. To close
that gap, ultra-plan pins skills to immutable content:

  - During `run` (after the bundle validates, before the review UI opens),
    each enabled GitHub skill's `source_url` ref is resolved to a 40-hex commit
    SHA via the GitHub API, and a SHA-256 is computed for every `*.md` file at
    that commit. Both are recorded in `bundle.json` (`commit_sha` and a `files`
    list). Pinning is best-effort — if it can't reach GitHub (offline, or rate
    limited without a `GITHUB_TOKEN`), the skill is left unpinned and a warning
    is logged; `run` still succeeds.
  - During `execute` / `fetch-skills`, a pinned skill is downloaded **by its
    commit SHA** (not the mutable ref) and every file's SHA-256 is verified.
    A mismatch aborts that skill's fetch. A skill that was never pinned is
    refused unless you pass `--allow-unpinned`, which restores the old
    fetch-the-current-ref behavior for hand-authored or pre-pinning bundles.

Because a `GITHUB_TOKEN`-less environment is rate limited, pinning may fail and
you may need `--allow-unpinned` more often — that's the safe default for an
integrity feature. Set `GITHUB_TOKEN`/`GH_TOKEN` to make pinning reliable.

If a bundle was written with unpinned skills — `run`'s pinning step failed, or
the bundle was hand-authored — `ultra-plan pin-skills <dir>` repairs it without
re-planning: it pins every enabled skill that isn't already pinned and rewrites
`bundle.json` in place, so `execute` no longer needs `--allow-unpinned` for
those skills. It's the same idempotent `pin_skills()` step `run` uses, exposed
as a standalone command.
