# Changelog

All notable changes to this project are documented in this file. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- README header badges (CI, PyPI version, Python versions, license) and a "Why ultra-plan" positioning paragraph; embed slot for the `docs/media/review-flow.gif` demo (T17).
- Re-plan with feedback from the review UI: a new **Request changes** panel
  submits reviewer feedback to a guarded `POST /replan` endpoint that re-runs
  the same hardened preflight planning agent as `run` (original task + current
  bundle + feedback, under `prompts/system.md` constraints), validates and
  re-pins the revised bundle, writes it back to `bundle.json`, and re-renders
  the UI in place — turning the one-shot plan → review → confirm pipeline into
  an iteration loop without leaving the browser or re-running `run`. The
  endpoint reuses the existing origin/token/rate-limit/body-size guards;
  validation failures return a friendly 400, agent/network failures a 500, both
  surfaced in the status line. Enabled automatically after `run`; enable it for
  `review <dir>` with the new `--agent claude|opencode` flag (omit to review
  without re-planning, no agent needed on `$PATH`).
- `--dry-run` flag on `execute`: performs config materialization, skill fetch
  (unless `--no-fetch-skills`), and prompt assembly exactly as a real run,
  writes the assembled prompt to `execution-prompt.md` in the bundle
  directory, and prints the exact agent argv and the list of files written —
  without prompting for confirmation, requiring `--yes`, or launching the
  agent subprocess. Makes the final bundle-to-agent translation (the
  `settings.json`/`mcp-servers.json`/`opencode.json` materialization, the
  `--allowedTools` list, the assembled prompt, the exact argv) auditable
  without actually running an agent.
- New `pin-skills <dir>` command: pins every enabled GitHub skill in an existing `bundle.json` that isn't already pinned to an immutable commit SHA + per-file SHA-256, and writes the bundle back in place. Repairs an unpinned bundle (`run`'s pinning step failed offline or rate-limited, or the bundle was hand-authored) without re-planning and without needing `--allow-unpinned` at `execute` time. Already-pinned skills are left untouched (idempotent); exits 0 when every enabled skill ends up pinned, 1 (naming the skills in a warning) when any remain unpinned, so scripts can gate on it.
- Opt-in `live` pytest marker and `tests/test_live_smoke.py`: two small tests that shell out to the real `claude` CLI (a planning round-trip through `agents.claude.run` + schema validation, and an `execute --headless` round-trip against a stripped-down copy of `examples/sample-bundle`) to catch drift between ultra-plan's assumptions and the actual CLI — the exact bug class that shipped the 0.3.3 `mcpServers`-in-`settings.json` regression, since every other test mocks the agent subprocess. Skipped by default (requires `ULTRA_PLAN_LIVE=1` and `claude` on PATH); scheduled weekly via `.github/workflows/live-smoke.yml` (also `workflow_dispatch`-able), which skips cleanly on forks without an `ANTHROPIC_API_KEY` secret.

### Changed
- CI now tests on Python 3.13 and 3.14 (ubuntu-latest only); existing 3.10/3.11/3.12 tests on all three OSes remain unchanged.
- Added Python 3.13 and 3.14 classifiers to `pyproject.toml`.

### Fixed
- All text file I/O now uses explicit UTF-8 encoding instead of the platform locale default. On Windows (cp1252) the prompt templates were read with mojibake for any non-ASCII character (e.g. the em-dash in `system.md`'s heading), and bundles or artifacts containing non-ASCII text could be written or read incorrectly. Exposed by the new re-plan tests failing on the Windows CI runner.

## [0.4.0] - 2026-07-13

### Added
- **Save draft** button in the review UI: persists your edits (validated, atomically) to `bundle.json` via the previously UI-unreachable `PUT /bundle` endpoint without confirming or shutting down the server, so in-progress review changes are no longer lost if the browser closes before Confirm.
- Review-UI screenshot (`docs/media/review-ui.png`) and an end-to-end **Walkthrough** section in the README (plan → review → confirm → execute), so the review UI — the core differentiator — is documented visually and a newcomer can follow a full run without reading source.
- **Skill pinning for supply-chain integrity.** `run` now resolves each GitHub skill's `source_url` ref to an immutable commit SHA and records a SHA-256 for every `*.md` file (`commit_sha` + `files` in `bundle.json`), after validation and before the review UI. `execute`/`fetch-skills` fetch pinned skills **by commit SHA** and verify each file's SHA-256, refusing a skill whose bytes don't match — closing the TOCTOU gap where a mutable ref (`tree/main`) could serve different content between review and execution. Pinning is done by ultra-plan, not the sandboxed planning agent.
- `--allow-unpinned` flag on `execute` and `fetch-skills`: fetch skills that were never pinned (hand-authored or pre-pinning bundles) by resolving their current ref, with no integrity check. Unpinned skills are refused by default.
- `commit_sha` and `files` (optional) fields on the skills schema.

### Changed
- Release workflow now verifies the pushed tag matches the packaged version (`${GITHUB_REF_NAME#v}` == `ultra_plan.__version__`) and fails before publish on a mismatch, and the `vX.Y.Z` tag convention is documented; past tags without the `v` prefix (`0.3.0`, `0.1.6`) silently missed the `v*` release trigger. Workflow comments no longer claim Dependabot SHA-pins actions — it bumps floating major-version tags.
- Version is now single-sourced from `ultra_plan.__version__`: `pyproject.toml` declares `dynamic = ["version"]` and resolves it via `[tool.setuptools.dynamic]`, so the version is edited in exactly one place. This prevents the `__init__.py`/`pyproject.toml` mismatches that shipped in past releases.
- Skill pinning adds a GitHub API dependency to `run`. It is best-effort: if pinning can't reach GitHub (offline, or rate limited without a `GITHUB_TOKEN`), the skill is left unpinned and a warning is logged; `run` still succeeds. `execute` then requires `--allow-unpinned` for those skills.

### Removed
- The deprecated `review.server.copy_static()` no-op (and its two call sites in `orchestrator.py`) is gone. Review-UI assets have been served from the installed package rather than copied into the bundle directory since 0.3.x; the shim only remained for backward compatibility. Any external caller importing it must drop the call (it did nothing).

### Fixed
- `extract_bundle` no longer raises `AttributeError` when an agent emits a `prompt_recommendations` list containing non-string items (numbers, nested objects); each item is coerced to a string before bullet formatting.
- opencode permission mapping no longer silently drops bundle permissions. `Read`, `WebFetch`, and `WebSearch` are now mapped to opencode's `read`/`webfetch`/`websearch` keys (previously ignored); `Write` now maps to `edit` (opencode has no separate `write` key, so the old `write` key it emitted was silently discarded); and the entire `permissions.ask` bucket, previously ignored altogether, now maps to opencode's `"ask"` value (overriding `allow`). Any permission with no opencode equivalent is reported and logged as a warning at execute time instead of vanishing. Documented in the `docs/ARCHITECTURE.md` permission-mapping table.
- Review UI now surfaces server errors instead of swallowing them: a failed confirm shows the server's actual message (schema-validation pointer, token/origin, rate-limit, or too-large body) rather than a generic "confirm failed", and a failed initial load or an unreachable server shows a visible error instead of a blank page.
- Documentation drift: README and CLAUDE.md no longer claim the review UI files are copied into the bundle directory (they are served from the installed package); README's `WebFetch` denylist and opencode's weaker preflight are now described accurately. `docs/EXECUTION_GUIDE.md` corrected to describe the separate `mcp-servers.json` (not an `mcpServers` block in `settings.json`) and the fact that only `mcp` tools enter the `--allowedTools` list.

## [0.3.3] - 2026-05-29

### Added
- New `fetch-skills` command for downloading enabled skills' bodies from GitHub into `<dir>/skills/` directories for inlining at execution time.
- Automatic skill fetching during `execute` (can be disabled with `--no-fetch-skills` flag). Skills are fetched post-review with comprehensive security guards: GitHub host allowlist only, HTTPS-only, path traversal protection, and per-file/per-skill resource caps.
- MCP servers now written to separate `mcp-servers.json` file loaded via `--mcp-config` flag instead of being included in `settings.json`. Claude Code does not read MCP servers from `settings.json`, so this ensures proper MCP configuration.
- New `skills_fetch.py` module with security-conscious GitHub fetching: allowlisted hosts (`github.com`, `raw.githubusercontent.com`, `api.github.com`), safe redirect handling, file size limits, and name validation.
- `--strict-mcp-config` flag passed to Claude to ensure reviewed bundle is the only MCP source, ignoring ambient user configuration.

### Changed
- `build_claude_settings()` now returns permissions only (MCP configuration moved to separate function).
- `build_claude_mcp_config()` now generates the `--mcp-config` payload structure that Claude Code actually reads.
- Tool allowlist (`--allowedTools`) now only includes `mcp` kind tools with `mcp__<name>__*` patterns. CLI and library tools (`kind: cli/lib`) are install-only and excluded from the runtime tool list.
- Updated system prompt to require `command` (argv array) or `url` for all MCP tools so they can be automatically wired up at execution time.
- Review UI now supports editing `command` (as JSON array) and `url` fields for MCP tools.
- Bundle schema updated to include `url` field for MCP tools (supporting remote MCP servers).
- Architecture documentation updated to reflect the new skill fetching phase and split MCP configuration.

### Fixed
- MCP servers are now properly loaded by Claude Code via `--mcp-config` instead of being ignored in `settings.json`.

## [0.3.2] - 2026-05-24

### Fixed
- Fixed Windows CI test failures for oversized body tests by adding `ConnectionAbortedError` to exception handlers. On Windows, the server closing the connection early raises `ConnectionAbortedError` instead of `BrokenPipeError`.
- Fixed CI linting and type checking errors: removed unused `MagicMock` import from `test_security_coverage.py` and added type ignore comment for dynamic class attribute in `server.py`.

### Changed
- Updated GitHub Actions dependencies:
  - `actions/download-artifact` from 4 to 8
  - `actions/setup-python` from 5 to 6
  - `github/codeql-action` from 3 to 4

## [0.3.1] - 2026-05-24

### Added
- IPv6 loopback support (`::1`) to review server binding validation. The server now correctly recognizes both `127.0.0.1` and `::1` as localhost addresses.
- Comprehensive test suite for SSRF protections (`test_security_coverage.py`) covering link-local addresses, IPv6 special addresses, DNS rebinding scenarios, and edge cases.

### Security
- Enhanced SSRF protections with comprehensive address pattern coverage: added guards for link-local (`169.254.0.0/16`, `fe80::/10`), unique-local (`fc00::/7`), IPv4-mapped IPv6 (`::ffff:127.0.0.1`), and additional localhost formats (`0.0.0.0`, `[::]`, `localhost.`).
- Review server now validates IPv6 loopback addresses in addition to IPv4 localhost binding.

### Changed
- Updated documentation in prompt sources (`anthropic.md`, `github.md`, `mcp.md`, `web.md`) to clarify skill/tool/MCP server sourcing behavior.
- Documented SSRF limitation in opencode preflight agent: the opencode agent's WebFetch implementation does not currently implement SSRF guards, requiring users to trust content from opencode-sourced skills.

### Removed
- Obsolete tag validation scripts that were no longer in use.

## [0.3.0] - 2026-05-19

### Added
- Stdlib `logging` foundation with top-level `--quiet`/`--verbose`/`--debug` flags inherited by every subcommand. All informational and warning output is now structured and routed through the `logging` module.
- `--timeout SECONDS` flag on `execute` plus `ULTRA_PLAN_TIMEOUT` env override (default 1800s; 0 disables). Preflight agents also honour the timeout.
- Friendly JSON-pointer-aware validation errors via `validate.format_validation_error()` and `validate_bundle_friendly()`. Bundle validation failures now report the failing path and the offending value instead of a raw `jsonschema` traceback.
- Exponential-backoff retry with jitter for transient preflight agent failures (HTTP 429, `ECONNRESET`, timeout signals). Only the planning preflight is retried; the interactive `execute` path is not.
- `--allow-external-cwd` opt-in flag on `execute`. By default `--cwd` must be within the bundle directory; the flag is required to override.
- `SECURITY.md` with a private vulnerability disclosure policy, threat-model summary, and supported-versions table.
- Security response headers on every review-server response: `Content-Security-Policy`, `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Cache-Control: no-store`.
- `BoundedThreadingHTTPServer`: caps in-flight requests via a bounded semaphore (default 8, override with `ULTRA_PLAN_MAX_INFLIGHT`); excess requests are refused with HTTP 503 without spawning a worker thread.
- Per-IP token-bucket rate limiter on review-server `PUT`/`POST`; excess requests are answered with HTTP 429.
- `KeyboardInterrupt` handling at the CLI level returns exit code 130 cleanly; the review server now exits gracefully on Ctrl-C.
- New GitHub workflow `codeql.yml` running CodeQL on push, pull-request, and a weekly cron.
- `.github/dependabot.yml` watching `pip` and `github-actions` ecosystems weekly.
- `.pre-commit-config.yaml` with `ruff`, `ruff-format`, hygiene hooks, and a local `mypy` hook.
- Type-check CI job running `mypy` against `src/ultra_plan` with `disallow_untyped_defs`, `warn_return_any`, `no_implicit_optional`, `check_untyped_defs`, `warn_unused_ignores`.
- Coverage gate enforced at 80% (branch coverage) via `pytest-cov`; coverage artifact uploaded from the canonical CI run.
- macOS and Windows on Python 3.12 added to the CI matrix (Linux still covers 3.10/3.11/3.12).
- Release workflow: SBOM (`cyclonedx-bom`) generated and bundled with build artifacts; PyPI Trusted Publishing now requests artifact attestations. All `actions/*` and `pypa/*` references pinned by commit SHA.
- `_io.atomic_write_text` / `atomic_write_bytes` helper, reused by the review server and `execute` config materialization so a failed write cannot leave a `.tmp` artifact behind.

### Changed
- All `print("[ultra-plan] …")` informational lines in `executor.py`, `orchestrator.py`, `agent_setup.py`, and `review/server.py` are now `log.info`/`log.warning`. User-facing error lines on `stderr` and the interactive confirmation prompt are unchanged.
- `errno.EACCES` / `PermissionError` from missing CLIs or missing bundles surface as "permission denied: …" hints in addition to the existing "not found" path.
- `scrub_env` now accepts `collections.abc.Mapping[str, str]` (previously declared `dict[str, str]`), matching the actual `os.environ` shape.

### Security
- Review server binds only to `127.0.0.1` (existing behaviour, now covered by a regression test).
- Review server now sets a strict CSP with no inline scripts/styles, plus the usual hardening headers.
- Path-traversal guard on `--cwd` (see `--allow-external-cwd` above).
- Default subprocess timeout prevents hung preflight or `execute` runs.
- Bounded concurrency + per-IP rate limit shield the local review server from runaway client loops.

## [0.1.8] - 2026-05-17

### Fixed
- Fixed "Settings file not found" error when running `ultra-plan execute` from outside the bundle directory. All path arguments (`bundle_dir`, `cwd`) are now resolved to absolute paths before being passed to the agent CLI.

### Added
- Added test `test_execute_resolves_relative_paths` to verify that relative paths are properly resolved to absolute paths.

## [0.1.7] - 2026-05-17

### Fixed
- Fixed version mismatch between `pyproject.toml` (0.1.6) and `__init__.py` (0.1.4).

### Added
- Added `test_version.py` to automatically detect version inconsistencies between `pyproject.toml` and `__init__.py`.

## [0.1.2] - 2026-05-16

### Changed
- Sync `pyproject.toml` version to match the released tag.

## [0.1.0] - 2026-05-16

### Added
- `ultra-plan` CLI with `plan` and `execute` commands.
- Two-phase workflow: locked-down headless planning agent produces a reviewable bundle of skills, tools, MCP servers, and permission patches; `execute` materializes the approved bundle and launches the coding agent.
- Local review server (`review/`) for inspecting and approving the produced bundle before execution.
- Support for Claude Code and opencode headless agents (`agents/claude.py`, `agents/opencode.py`).
- Bundle schema validation (`schema/*.json`).
- Sample bundle under `examples/sample-bundle/`.
- Documentation: `docs/ARCHITECTURE.md`, `docs/EXECUTION_GUIDE.md`.
- GitHub Actions CI: pytest matrix on Python 3.10, 3.11, 3.12.

### Security
- Environment scrubbing for the planning agent: allowlist of env keys and prefixes strips secrets (`*_TOKEN`, `*_KEY`, `AWS_*`, `GITHUB_*`, …) before invoking the headless agent.
- Review server enforces a per-session token (header and query-param), origin checks, and a request body size limit (HTTP 413 over 10 MB).
- WebFetch preflight denies `file://`, `localhost`, `127.0.0.1`, and the AWS IMDS address `169.254.169.254`.
- Prompts are piped to agents via stdin to prevent argv flag injection.

[0.4.0]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.4.0
[0.3.3]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.3.3
[0.3.2]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.3.2
[0.3.1]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.3.1
[0.3.0]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.3.0
[0.1.8]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.1.8
[0.1.7]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.1.7
[0.1.2]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.1.2
[0.1.0]: https://github.com/avrilfanomar/ultra-planning/releases/tag/v0.1.0
