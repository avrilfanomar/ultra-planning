# Roadmap

The previous roadmap (T1–T10: demo materials, skill pinning, doc-drift fixes,
review-UI error surfacing, Save draft, single-sourced version, release tag
guard, opencode permission parity, cleanups) shipped in full; it is recorded in
`CHANGELOG.md` and git history. Numbering continues from T11 so historical
references stay unambiguous.

Tasks are ordered by ROI (impact ÷ effort) but are **independent**: each one is
self-contained and can be executed in any order, in isolation, without the
others. Every code task must pass the standard gate before merging:

    ruff check src tests
    mypy src/ultra_plan
    pytest --cov=ultra_plan --cov-branch --cov-fail-under=80

Overlaps to be aware of: T11 should land first so later tasks append to a fresh
`[Unreleased]` changelog section (not required, just cleaner). T12 and T15 both
edit `cli.py` and `README.md` — different sections, but rebase whichever lands
second.

---

## T11 — Release 0.4.0

**Goal:** Everything in `[Unreleased]` reaches PyPI.

**Why:** All work since 0.3.3 (2026-05-29) — skill pinning, opencode permission
parity, review-UI error surfacing, Save draft, single-sourced versioning, the
release tag guard — sits unreleased while PyPI still serves 0.3.3. The flagship
supply-chain-integrity feature is invisible to users. This is also the first
release to exercise the T7 dynamic version resolution and the T8 tag/version
guard end-to-end.

**Steps:**
1. Set `__version__ = "0.4.0"` in `src/ultra_plan/__init__.py` (minor bump:
   `Added` features plus a `Removed` public shim).
2. Retitle CHANGELOG `[Unreleased]` to `[0.4.0] - <date>`.
3. Commit `Release 0.4.0`, tag `v0.4.0`, `git push && git push --tags`.
4. Watch `release.yml`: the tag/version guard step must pass; confirm PyPI
   serves 0.4.0 and `pipx install ultra-plan==0.4.0` works.

**Files:** `src/ultra_plan/__init__.py`, `CHANGELOG.md`.

**Acceptance:** PyPI latest is 0.4.0; the release workflow is green including
the guard step; CHANGELOG has a dated 0.4.0 section.

---

## T12 — `pin-skills` command: pin existing bundles post-hoc

**Goal:** An unpinned bundle can be repaired without re-planning and without
`--allow-unpinned`.

**Why:** Pinning happens only inside `orchestrator.run_plan`. When it fails
there (offline, or rate-limited without a `GITHUB_TOKEN`) or when a bundle is
hand-authored, the only recourse today is `--allow-unpinned` — which
permanently bypasses the integrity check instead of repairing it
(`review_existing` never re-pins either). `skills_fetch.pin_skills` is already
idempotent and mutates the bundle in place, so the command is a thin CLI
wrapper.

**Steps:**
1. Add a `pin-skills <dir>` subparser in `cli.py`. Remember to add the name to
   `_SUBCOMMANDS` (`cli.py:16`) — otherwise `_normalize_argv` rewrites
   `pin-skills` into `run "pin-skills"`.
2. Load `bundle.json`, call `pin_skills(bundle)`, write back via
   `_io.atomic_write_text` with `json.dumps(bundle, indent=2)` (matching
   `run_plan`'s serialization). Log pinned/unpinned the same way `run_plan`
   does.
3. Exit 0 when every enabled skill is pinned afterwards; exit 1 when any
   enabled skill remains unpinned (named in a warning), so scripts can gate on
   it.
4. Mention `GITHUB_TOKEN`/`GH_TOKEN` in the subcommand `--help` text (unauthenticated
   API calls are rate-limited — the main reason pinning fails).
5. Document in README (USING IT + Skill pinning sections),
   `docs/ARCHITECTURE.md`, CHANGELOG.

**Files:** `src/ultra_plan/cli.py`, `tests/test_cli_args.py`,
`tests/test_skills_fetch.py` (or a new test module), `README.md`,
`docs/ARCHITECTURE.md`, `CHANGELOG.md`.

**Acceptance:** Against a bundle with unpinned GitHub skills (GitHub API mocked
in tests), `pin-skills` adds `commit_sha` + `files` to `bundle.json` and a
subsequent `execute` needs no `--allow-unpinned`. Exit code reflects remaining
unpinned skills. Already-pinned skills are untouched (idempotent).

---

## T13 — CI: test on Python 3.13 and 3.14

**Goal:** The supported-Python claim covers current interpreter releases.

**Why:** The CI matrix and the PyPI classifiers both stop at 3.12. Python 3.13
(Oct 2024) and 3.14 (Oct 2025) are stable; users on current interpreters
install an untested package.

**Steps:**
1. Add `{os: ubuntu-latest, python-version: "3.13"}` and
   `{os: ubuntu-latest, python-version: "3.14"}` to the `ci.yml` matrix
   (macOS/Windows can stay on a single version to bound job count).
2. Add `Programming Language :: Python :: 3.13` and `:: 3.14` classifiers in
   `pyproject.toml`.
3. Fix anything the new interpreters surface (none expected — the runtime is
   stdlib + `jsonschema`).

**Files:** `.github/workflows/ci.yml`, `pyproject.toml`, `CHANGELOG.md`.

**Acceptance:** CI green on 3.13 and 3.14; classifiers updated (visible on PyPI
after the next release).

---

## T14 — Opt-in live smoke test against the real `claude` CLI

**Goal:** Drift between ultra-plan and the real agent CLI is caught by a
scheduled job, not by users.

**Why:** Every one of the ~260 tests mocks the agent subprocess —
`tests/test_execute_integration.py` asserts the argv that *would* run, never
runs it. The worst historical bug class is exactly this kind of drift: Claude
Code silently ignoring `mcpServers` inside `settings.json` (fixed in 0.3.3).
The `claude`/`opencode` CLI interfaces churn much faster than this package.

**Steps:**
1. Add a `live` pytest marker (`[tool.pytest.ini_options] markers`). Live tests
   skip themselves unless `ULTRA_PLAN_LIVE=1` is set **and**
   `shutil.which("claude")` finds the CLI, so the default suite is unaffected.
2. New `tests/test_live_smoke.py` with two tiny tests (small prompts — these
   spend API credits):
   - **Planning round-trip:** call `agents.claude.run()` with a trivial prompt
     that demands a minimal bundle; assert the result parses and passes
     `validate_bundle_friendly`. Exercises stdin piping,
     `--output-format json`, preflight settings acceptance, and `_extract`.
   - **Execute round-trip:** copy `examples/sample-bundle` to tmp, strip it to
     a trivial task/plan with no MCP tools, then
     `main(["execute", <dir>, "--headless", "--yes", "--no-fetch-skills",
     "--timeout", "300"])` returns 0. Exercises `--settings`, `--allowedTools`,
     and headless JSON output acceptance by the real CLI.
3. New `.github/workflows/live-smoke.yml`: `workflow_dispatch` + weekly cron;
   installs the `claude` CLI (`npm install -g @anthropic-ai/claude-code`), runs
   `pytest -m live` with `ULTRA_PLAN_LIVE=1` and the `ANTHROPIC_API_KEY`
   secret. When the secret is absent (forks), the job skips cleanly rather
   than failing.
4. Document the marker and workflow in CLAUDE.md's testing notes.

**Files:** `tests/test_live_smoke.py`, `pyproject.toml`,
`.github/workflows/live-smoke.yml`, `CLAUDE.md`, `CHANGELOG.md`.

**Acceptance:** A default `pytest` run executes zero live tests. A
`workflow_dispatch` run with the secret goes green. Without the secret the job
skips, not fails.

---

## T15 — `execute --dry-run`: show exactly what would run

**Goal:** The final bundle→agent translation is auditable without launching an
agent.

**Why:** The security story is "review before run", but the last step — bundle
to `settings.json`/`mcp-servers.json`/`opencode.json`, the `--allowedTools`
list, the assembled prompt, the exact argv — is observable today only by
actually launching the agent or reading source. A dry run makes the last gate
inspectable, and doubles as a debugging aid and a cheap building block for
docs and the live smoke test.

**Steps:**
1. Add `--dry-run` to the `execute` subparser; thread it into
   `execute_bundle`.
2. In `executor.py`: perform config materialization, skill fetch (unless
   `--no-fetch-skills`), and prompt assembly exactly as today; then write the
   assembled prompt to `execution-prompt.md` in the bundle dir, print the
   exact agent argv and the list of files written, and return without
   launching the subprocess or prompting for confirmation.
3. Document in README and `docs/EXECUTION_GUIDE.md` (the guide's worked
   example can now show real `--dry-run` output).

**Files:** `src/ultra_plan/cli.py`, `src/ultra_plan/executor.py`,
`tests/test_executor.py` / `tests/test_execute_integration.py`, `README.md`,
`docs/EXECUTION_GUIDE.md`, `CHANGELOG.md`.

**Acceptance:** `execute <dir> --dry-run` writes the agent config and
`execution-prompt.md`, prints the argv, and launches nothing (test asserts no
subprocess call). Exit code 0.

---

## T16 — Re-plan with feedback from the review UI

**Goal:** A reviewer can reject a bundle with feedback and get a revised
bundle without leaving the UI.

**Why:** The pipeline is one-shot: plan → review → confirm. If the plan is
wrong, the loop today is manual JSON editing (Save draft) or re-running `run`
from scratch. A feedback loop turns the review gate into an iteration loop —
the highest product-value item on this list.

**Steps:**
1. New guarded `POST /replan` endpoint on the review server (same token,
   origin, rate-limit, and body-size guards as `PUT /bundle`) accepting
   `{"feedback": "<text>"}`.
2. `serve()` gains an optional `replan` callback. `run_plan` passes one that
   renders a revision prompt — original task + current bundle JSON + reviewer
   feedback under the same `prompts/system.md` constraints — and invokes the
   same hardened preflight agent (`AGENTS[agent]`, `DEFAULT_ALLOWED_TOOLS`).
   `review_existing` builds the callback from a new `--agent` flag on
   `review`. No callback → 404, so `serve()` stays usable standalone.
3. On success: validate (`validate_bundle_friendly`), re-pin (`pin_skills`),
   atomic-write `bundle.json`, return the revised bundle in the response body.
   On failure: reuse the friendly-error 400 path.
4. UI: a "Request changes" textarea + button; disable inputs and show progress
   while in flight (the agent takes minutes — the server is a
   `ThreadingHTTPServer`, so the UI stays responsive; set a generous fetch
   timeout). Surface errors in `#status` per the T5 pattern.
5. Tests: endpoint guard tests mirroring the `PUT /bundle` ones, a mocked
   replan callback happy path, and the validation-failure path.

**Files:** `src/ultra_plan/review/server.py`, `src/ultra_plan/review/static/`
(`index.html`, `app.js`, `style.css`), `src/ultra_plan/orchestrator.py`,
`src/ultra_plan/prompts/` (revision template), `src/ultra_plan/cli.py`,
tests (`test_server_security.py`, `test_orchestrator.py`, new
`test_replan.py`), `README.md`, `docs/ARCHITECTURE.md`, `CHANGELOG.md`.

**Acceptance:** From the UI, submitting feedback produces a revised, validated,
re-pinned bundle rendered in place without restarting the CLI. All existing
endpoint guards apply to `/replan`. Agent or validation failures appear in the
status area, never a blank page. Preflight hardening is identical to `run`.

---

## T17 — Demo GIF, badges, and positioning

**Goal:** A browsing visitor understands the tool and its differentiators in
under 30 seconds.

**Why:** The README has one static screenshot and a walkthrough. Motion sells
the review loop better; the badges planned in T1 never actually landed (the
README header has none); and nothing explains why to use ultra-plan instead of
just asking the agent to configure itself.

**Steps:**
1. Record a short GIF against `ultra-plan review examples/sample-bundle`:
   toggle a skill, edit a permission, Save draft, Confirm. Store as
   `docs/media/review-flow.gif` (keep it a few MB at most so GitHub renders it
   inline) and embed it under the existing screenshot.
2. Add README header badges: CI status, PyPI version, Python versions,
   license.
3. Add a brief "Why ultra-plan" paragraph near the top: human review gate,
   commit-pinned skills, least-privilege permission patches, write-only design
   — versus letting an agent configure itself ad hoc.

**Files:** `README.md`, `docs/media/`.

**Acceptance:** GIF and badges render on GitHub; the positioning paragraph is
present; no claims drift from the code (cross-check against README's SECURITY
section).
