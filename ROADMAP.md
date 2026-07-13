# Roadmap

Tasks are ordered by ROI (impact ÷ effort) but are **independent**: each one is
self-contained and can be executed in any order, in isolation, without the
others. Every code task must pass the standard gate before merging:

    ruff check src tests
    mypy src/ultra_plan
    pytest --cov=ultra_plan --cov-branch --cov-fail-under=80

The only overlap to be aware of: T1 and T3 both edit `README.md`. They touch
different sections, but rebase whichever lands second.

---

## T1 — Demo materials: review-UI screenshots + walkthrough

**Goal:** Make the product visible without installing it.

**Why:** The review UI is the product's central differentiator and has no
screenshot, GIF, or demo anywhere in the repo. README has no badges and no
end-to-end example, so nobody browsing GitHub/PyPI can see what the tool does.

**Steps:**
1. Serve the shipped sample bundle: `ultra-plan review examples/sample-bundle --no-browser`,
   open the printed URL, capture screenshot(s) and optionally a short GIF of
   toggling/editing/confirming. Store under `docs/media/`.
2. Add a walkthrough section to `README.md`: task → `run` → review UI →
   confirm → artifacts → `execute`, with realistic command output.
3. Add badges to the README header: CI status, PyPI version, Python versions,
   license. Link `docs/ARCHITECTURE.md`, `docs/EXECUTION_GUIDE.md`,
   `CHANGELOG.md`, `SECURITY.md`.

**Files:** `README.md`, new `docs/media/`.

**Acceptance:** README shows the UI visually; a newcomer can follow the
walkthrough end-to-end without reading source. Images render on GitHub.

---

## T2 — Pin & verify fetched skills (supply-chain integrity)

**Goal:** Guarantee that the skill content executed is the skill content reviewed.

**Why:** `execute` fetches skill bodies at execution time from whatever ref the
skill's `source_url` names — including mutable branches like `tree/main`
(`src/ultra_plan/skills_fetch.py`). There is no commit pinning, no lockfile, and
no checksum verification, so content can change between review and execute
(TOCTOU). This is the largest gap in the product's "reviewable bundle" security
story.

**Steps:**
1. Extend `src/ultra_plan/schema/skills.schema.json` with optional
   `commit_sha` (40-hex) and `files: [{path, sha256}]` per skill.
2. Add a pinning step (during validation/review, before confirm): resolve each
   GitHub `source_url` ref to a commit SHA via `api.github.com` (auth via
   existing `GITHUB_TOKEN` handling in `skills_fetch.py`), list the skill's
   `.md` files, record per-file sha256.
3. In `skills_fetch.py`, when a skill carries `commit_sha`, rewrite fetch URLs
   to the pinned SHA and verify each downloaded file's sha256; refuse on
   mismatch with a clear error naming the file.
4. Add `--allow-unpinned` to `execute` and `fetch-skills` (`cli.py`,
   `executor.py`): unpinned skills are refused by default with a message
   pointing at the flag.
5. Update `src/ultra_plan/prompts/` so the planning agent is instructed to emit
   pinnable (commit- or tag-anchored) GitHub URLs where possible.

**Files:** `src/ultra_plan/skills_fetch.py`, `src/ultra_plan/executor.py`,
`src/ultra_plan/schema/skills.schema.json`, `src/ultra_plan/validate.py`,
`src/ultra_plan/cli.py`, `src/ultra_plan/prompts/`, tests
(`tests/test_skills_fetch.py` + new tamper test).

**Acceptance:** Tampering with a fetched file (or the upstream ref) after
pinning causes `execute` to refuse. An unpinned skill is refused unless
`--allow-unpinned`. A tamper test exists in the suite. CHANGELOG entry added.

---

## T3 — Fix README/CLAUDE.md drift

**Goal:** Every security and behavior claim in README/CLAUDE.md matches the code.

**Why:** For a security-positioned tool, doc drift erodes trust. Current drifts:
- `README.md` ("WHAT IS IN A BUNDLE") and `CLAUDE.md` (Bundle Structure) list
  `index.html, app.js, style.css` as written into the bundle directory. Stale:
  `copy_static()` is a deprecated no-op (`src/ultra_plan/review/server.py`) and
  assets are served from the installed package.
- `README.md` SECURITY understates the WebFetch denylist. The implementation
  (`agents/claude.py` `_PREFLIGHT_SETTINGS`) is broader: IPv6 loopback,
  link-local `fe80::`, ULA `fc00::`/`fd00::`, GCP `metadata.google.internal`.
  Good news — advertise it accurately.
- `README.md` SECURITY does not disclose that the **opencode preflight is
  weaker**: opencode.json supports only coarse allow/deny/ask, so no
  URL-pattern WebFetch filtering is possible (`agents/opencode.py`, noted in
  CHANGELOG 0.3.1 but not README).

**Files:** `README.md`, `CLAUDE.md`.

**Acceptance:** Diff each claim against `agents/claude.py`,
`agents/opencode.py`, `review/server.py`; no remaining mismatch. opencode
security caveat present in README.

---

## T4 — Fix docs/EXECUTION_GUIDE.md staleness

**Goal:** The execution guide describes 0.3.3+ behavior.

**Why:** The guide documents the exact behavior 0.3.3 fixed:
- Step 2 and the worked example show Claude MCP servers written inside
  `settings.json` as an `mcpServers` block. The shipped code writes a separate
  `mcp-servers.json` passed via `--mcp-config --strict-mcp-config`, precisely
  because Claude Code ignores `mcpServers` in settings.json.
- Step 4 claims non-mcp tools map to exact names (e.g. `WebSearch`). The actual
  `_build_tool_list` (`src/ultra_plan/executor.py`) emits only
  `mcp__<name>__*` entries; `cli`/`lib` tools produce nothing.

**Files:** `docs/EXECUTION_GUIDE.md`.

**Acceptance:** Guide matches `executor.py` and `agent_setup.py` behavior; the
worked example shows the files `execute` actually writes
(`settings.json` + `mcp-servers.json`).

---

## T5 — Surface server errors in the review UI

**Goal:** Server error detail reaches the person reviewing the bundle.

**Why:** The server returns rich error bodies — friendly JSON-pointer schema
validation messages (400, via `validate.format_validation_error`), token/origin
(403), rate limit (429), body too large (413) — but
`src/ultra_plan/review/static/app.js` collapses every non-2xx confirm into the
flat string `"confirm failed"`, and `load()` has no error handling at all: a
failed `GET /bundle` yields a silent blank page.

**Steps:**
1. In the confirm handler, on non-2xx parse the JSON body and display its
   `error` field in `#status` (fall back to `HTTP <code>` if unparseable).
2. Wrap `load()` in try/catch; render a visible error message instead of a
   blank page when the bundle can't be loaded.
3. Wrap the confirm handler's `fetch` in try/catch for network failure
   (server already exited, etc.).

**Files:** `src/ultra_plan/review/static/app.js`.

**Acceptance:** Confirming a bundle with intentionally invalid permissions JSON
shows the server's validation message verbatim in the status area. Loading the
page with the server killed shows an error, not a blank page. Manual check:
`ultra-plan review examples/sample-bundle`.

---

## T6 — Resolve the orphaned `PUT /bundle` endpoint

**Goal:** No production endpoint that only tests can reach.

**Why:** `src/ultra_plan/review/server.py` implements a fully guarded
`PUT /bundle` (CSRF token, origin check, rate limit, size cap) that saves the
bundle without confirming — but the shipped UI never calls it. UI edits live
only in memory until Confirm; close the tab and they're lost.

**Steps (preferred option):** add a "Save draft" button to the UI that PUTs the
collected bundle, with a status message on success/failure — the server-side
guards and tests already exist, so this is the cheapest way to make the
endpoint real. (Alternative if drafts are unwanted: delete the endpoint and its
tests.)

**Files:** `src/ultra_plan/review/static/app.js`,
`src/ultra_plan/review/static/index.html`, possibly `style.css`;
`src/ultra_plan/review/server.py` + tests only if removing instead.

**Acceptance:** Either the endpoint is reachable from the UI (edit → Save draft
→ reload page → edit persisted) or it is gone along with its tests.

---

## T7 — Single-source the package version

**Goal:** The version is edited in exactly one place.

**Why:** The version lives in both `src/ultra_plan/__init__.py` and
`pyproject.toml`; mismatches shipped three times in seven weeks (fixed at
0.1.2, 0.1.7, and post-release at 0.3.3 — commit `04c3949`). A guard test
exists but only catches the drift after the fact.

**Steps:**
1. In `pyproject.toml`: move `version` to `dynamic = ["version"]` with
   `[tool.setuptools.dynamic] version = {attr = "ultra_plan.__version__"}`.
2. Simplify `tests/test_version.py` (the sync assertion becomes meaningless;
   keep a smoke test that `ultra_plan.__version__` parses as `X.Y.Z`).
3. Update the "Version Management" section of `CLAUDE.md` — one location now.

**Files:** `pyproject.toml`, `tests/test_version.py`, `CLAUDE.md`.

**Acceptance:** `python -m build` (or `pip install -e .` + 
`ultra-plan --version`) reports the version from `__init__.py`; grep confirms
no literal version string remains in `pyproject.toml`.

---

## T8 — Release tag guard + honest workflow comments

**Goal:** A mistagged release fails loudly before publishing; workflow comments
tell the truth.

**Why:** Tags `0.3.0` and `0.1.6` lack the `v` prefix, so they silently never
triggered `release.yml` (`tags: ["v*"]`). Separately, every workflow carries a
comment claiming "Dependabot will pin by SHA on its next run," but Dependabot
has only ever bumped floating major tags (v4→v6→v7) — the pinning policy is
aspirational, not in effect.

**Steps:**
1. In `.github/workflows/release.yml` `build` job, add a step asserting
   `${GITHUB_REF_NAME#v}` equals the built package version (e.g. compare
   against `python -c "import ultra_plan; print(ultra_plan.__version__)"`);
   fail the job on mismatch.
2. Document the `vX.Y.Z` tag convention in CLAUDE.md's release process.
3. Either SHA-pin the action refs for real or delete the misleading comments
   from `ci.yml`, `release.yml`, `codeql.yml`.

**Files:** `.github/workflows/release.yml`, `.github/workflows/ci.yml`,
`.github/workflows/codeql.yml`, `CLAUDE.md`.

**Acceptance:** Pushing a tag whose version ≠ package version fails the build
job before the publish job runs. No workflow comment describes behavior that
doesn't happen.

---

## T9 — opencode permission parity (map or warn)

**Goal:** No bundle permission is silently ignored at execute time.

**Why:** `build_opencode_config` (`src/ultra_plan/agent_setup.py`) maps only
`write`/`edit`/`bash` from bundle permissions to opencode fields. `Read`,
`WebFetch`, and `WebSearch` allow-entries approved in the review UI are
silently dropped when executing with `--agent opencode`.

**Steps:**
1. Map whatever opencode.json actually supports (check the current opencode
   config schema — e.g. `webfetch` permission key).
2. For genuinely unmappable permissions, log a warning at execute time naming
   the dropped entries.
3. Update the Claude→opencode permission-mapping table in
   `docs/ARCHITECTURE.md`.

**Files:** `src/ultra_plan/agent_setup.py`, `docs/ARCHITECTURE.md`,
`tests/test_agent_setup.py`.

**Acceptance:** Every permission in a confirmed bundle is either materialized
into `opencode.json` or produces a visible warning; test covers both paths.

---

## T10 — Minor code cleanups

**Goal:** Remove dead paths and one latent crash.

**Why / items:**
- `src/ultra_plan/agents/_extract.py` (~line 38): assumes every
  `prompt_recommendations` list item is a `str`; a non-string item raises an
  unhandled `AttributeError`. Coerce with `str()` or skip non-strings.
- `src/ultra_plan/_logging.py`: module-global `_configured` is written but
  never read — remove.
- `copy_static()` deprecated no-op shim (`src/ultra_plan/review/server.py`) is
  still called from `orchestrator.py` (`run_plan`, `review_existing`). Remove
  the call sites and the shim; note the removal in CHANGELOG under the next
  minor version.

**Files:** `src/ultra_plan/agents/_extract.py`, `src/ultra_plan/_logging.py`,
`src/ultra_plan/review/server.py`, `src/ultra_plan/orchestrator.py`,
`CHANGELOG.md`, tests touching `copy_static` if any.

**Acceptance:** Behavior unchanged for valid input; non-string
`prompt_recommendations` items no longer crash extraction; suite green at the
coverage gate.
