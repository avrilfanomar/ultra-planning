from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tests.fixtures import malformed_bundle, valid_bundle
from ultra_plan import orchestrator
from ultra_plan.prompts import render_revision_prompt
from ultra_plan.review import server as srv
from ultra_plan.review.server import ReplanValidationError

# --- orchestrator callback (invoke -> validate -> pin -> write -> return) ---


def test_make_replan_callback_validates_pins_writes_returns(tmp_path: Path, monkeypatch):
    (tmp_path / "bundle.json").write_text(json.dumps(valid_bundle()))

    captured = {}

    def fake_agent(prompt: str, *, allowed_tools: list[str], **kwargs: object) -> dict:
        captured["prompt"] = prompt
        captured["allowed_tools"] = allowed_tools
        revised = valid_bundle()
        revised["plan_markdown"] = "## Revised plan\n1. New step"
        return revised

    pin_calls = []

    def fake_pin(bundle: dict):
        pin_calls.append(bundle)
        bundle["skills"][0]["commit_sha"] = "deadbeef"
        return (["python-skill"], [])

    monkeypatch.setitem(orchestrator.AGENTS, "claude", fake_agent)
    monkeypatch.setattr(orchestrator, "pin_skills", fake_pin)

    cb = orchestrator.make_replan_callback(tmp_path, "claude")
    result = cb("please add a revised plan")

    # The revision prompt carried the reviewer feedback and the hardened tools.
    assert "please add a revised plan" in captured["prompt"]
    assert captured["allowed_tools"] == orchestrator.DEFAULT_ALLOWED_TOOLS

    # Returned the revised bundle, pinned it, and wrote it to disk.
    assert result["plan_markdown"].startswith("## Revised plan")
    assert pin_calls and pin_calls[0] is result
    written = json.loads((tmp_path / "bundle.json").read_text())
    assert written["plan_markdown"].startswith("## Revised plan")
    assert written["skills"][0]["commit_sha"] == "deadbeef"


def test_make_replan_callback_raises_on_invalid_bundle(tmp_path: Path, monkeypatch):
    (tmp_path / "bundle.json").write_text(json.dumps(valid_bundle()))

    def fake_agent(prompt: str, *, allowed_tools: list[str], **kwargs: object) -> dict:
        return malformed_bundle()

    pinned = []
    monkeypatch.setitem(orchestrator.AGENTS, "claude", fake_agent)
    monkeypatch.setattr(orchestrator, "pin_skills", lambda b: pinned.append(b) or ([], []))

    cb = orchestrator.make_replan_callback(tmp_path, "claude")
    with pytest.raises(ReplanValidationError):
        cb("this will produce an invalid bundle")

    # Validation failed before pinning, and the on-disk bundle is untouched.
    assert pinned == []
    on_disk = json.loads((tmp_path / "bundle.json").read_text())
    assert on_disk["skills"][0]["origin"] == "anthropic"


def test_make_replan_callback_rejects_unknown_agent(tmp_path: Path):
    with pytest.raises(ValueError):
        orchestrator.make_replan_callback(tmp_path, "nope")


# --- revision prompt rendering ---


def test_render_revision_prompt_embeds_task_bundle_and_feedback():
    bundle = valid_bundle()
    prompt = render_revision_prompt("build a thing", bundle, "swap postgres for sqlite")
    # System constraints are carried over from the initial plan.
    assert "ultra-plan agent — system prompt" in prompt
    assert "build a thing" in prompt
    assert "swap postgres for sqlite" in prompt
    # The current bundle is embedded as JSON.
    assert "postgres-mcp" in prompt


# --- server endpoint (happy path, validation 400, agent 500) ---


def _start_server(out_dir: Path, replan):
    handler = type(
        "T",
        (srv._Handler,),
        {"out_dir": out_dir, "token": "", "ratelimiter": None, "replan": replan},
    )
    s = srv.BoundedThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    return s


def _post(host, port, path, body: bytes):
    req = urllib.request.Request(f"http://{host}:{port}{path}", data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=2) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_replan_endpoint_returns_revised_bundle(tmp_path: Path):
    revised = valid_bundle()
    revised["expected_outcome"] = "A revised outcome."

    def replan(feedback: str) -> dict:
        assert feedback == "make it better"
        return revised

    s = _start_server(tmp_path, replan)
    try:
        host, port = s.server_address
        code, body = _post(host, port, "/replan", json.dumps({"feedback": "make it better"}).encode())
        assert code == 200
        assert json.loads(body)["expected_outcome"] == "A revised outcome."
    finally:
        s.shutdown()
        s.server_close()


def test_replan_endpoint_validation_failure_is_400(tmp_path: Path):
    def replan(feedback: str) -> dict:
        raise ReplanValidationError("origin must be one of ...\n  at /skills/0/origin")

    s = _start_server(tmp_path, replan)
    try:
        host, port = s.server_address
        code, body = _post(host, port, "/replan", json.dumps({"feedback": "x"}).encode())
        assert code == 400
        assert b"origin must be one of" in body
    finally:
        s.shutdown()
        s.server_close()


def test_replan_endpoint_agent_failure_is_500(tmp_path: Path):
    def replan(feedback: str) -> dict:
        raise RuntimeError("claude CLI not found on PATH")

    s = _start_server(tmp_path, replan)
    try:
        host, port = s.server_address
        code, body = _post(host, port, "/replan", json.dumps({"feedback": "x"}).encode())
        assert code == 500
        assert b"claude CLI not found" in body
    finally:
        s.shutdown()
        s.server_close()
