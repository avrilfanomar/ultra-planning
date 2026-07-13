from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralize backoff sleep in `ultra_plan._retry` for every test.

    Without this, tests that inject a retryable CalledProcessError pay 2-30s
    of real wall-clock sleep per case. The fixture is autouse so the suite
    stays fast by default.

    If a future test needs to assert on real sleep behaviour, re-patch inside
    the test body — pytest applies the last `monkeypatch.setattr` on the same
    target, so the override is local to that test. Or pass `sleep=` explicitly
    to `retry()` to bypass the global default entirely.
    """
    from ultra_plan import _retry as _retry_mod

    monkeypatch.setattr(_retry_mod.time, "sleep", lambda _s: None)


@pytest.fixture(autouse=True)
def _no_skill_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop ``execute_bundle``'s auto skill-fetch from hitting the network.

    ``execute_bundle`` fetches skill bodies by default; neutralize the hook so
    the suite stays offline and deterministic. Tests for the fetcher itself
    patch ``urllib`` and call ``ultra_plan.skills_fetch`` directly, which this
    does not touch.
    """
    import ultra_plan.executor as _ex

    monkeypatch.setattr(_ex, "fetch_skill_bodies", lambda *_a, **_k: ([], []))


@pytest.fixture(autouse=True)
def _no_skill_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop ``run_plan``'s skill-pinning step from hitting the GitHub API.

    ``run_plan`` pins each skill to a commit SHA after validation; neutralize
    the hook so the suite stays offline and deterministic. Tests for the pinner
    itself patch ``skills_fetch._fetch_bytes`` and call ``pin_skill`` directly,
    which this does not touch (a test-body ``monkeypatch`` overrides this).
    """
    import ultra_plan.orchestrator as _orch

    monkeypatch.setattr(_orch, "pin_skills", lambda _bundle: ([], []))
