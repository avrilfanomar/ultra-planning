# Roadmap

All roadmap tasks to date have shipped:

- **T1–T10** (demo materials, skill pinning, doc-drift fixes, review-UI error
  surfacing, Save draft, single-sourced version, release tag guard, opencode
  permission parity, cleanups) — released in 0.4.0.
- **T11 — Release 0.4.0**: tagged `v0.4.0`, published to PyPI, tag/version
  guard exercised end-to-end.
- **T12 — `pin-skills` command**: repair unpinned bundles post-hoc without
  re-planning or `--allow-unpinned`; exit code reflects remaining unpinned
  skills.
- **T13 — CI on Python 3.13 and 3.14**: matrix extended (Ubuntu), classifiers
  added.
- **T14 — Opt-in live smoke test**: `live` pytest marker gated on
  `ULTRA_PLAN_LIVE=1` + `claude` on PATH; weekly/`workflow_dispatch`
  `live-smoke.yml` that skips cleanly without the API-key secret.
- **T15 — `execute --dry-run`**: full config materialization, skill fetch, and
  prompt assembly with the exact agent argv printed and `execution-prompt.md`
  written, no subprocess launched.
- **T16 — Re-plan with feedback from the review UI**: guarded `POST /replan`
  endpoint (same token/origin/rate-limit/body-size guards as `PUT /bundle`),
  revision prompt under the same hardened preflight as `run`, validated and
  re-pinned bundle re-rendered in place; `review --agent` enables it for
  existing bundles.
- **T17 — Demo GIF, badges, positioning**: README header badges,
  "Why ultra-plan" section, and `docs/media/review-flow.gif` recorded against
  the sample bundle.

Details are recorded in `CHANGELOG.md` and git history. Numbering for any
future roadmap continues from T18 so historical references stay unambiguous.

Every code task must pass the standard gate before merging:

    ruff check src tests
    mypy src/ultra_plan
    pytest --cov=ultra_plan --cov-branch --cov-fail-under=80
