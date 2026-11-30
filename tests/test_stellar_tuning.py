"""The optimizer sees only public developmental feedback and exports a runnable participant."""

import asyncio
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from benchmarks.stellar_variability import strategy, tune
from benchmarks.stellar_variability.files import digest, read
from benchmarks.stellar_variability.runner import reference
from benchmarks.stellar_variability.trial import Trial, issue


def test_public_folds_exclude_focus_and_later_measurements(tmp_path, monkeypatch):
    folds = dict(tune.development_folds(tmp_path))
    assert set(folds) == {"BP Tau", "RU Lup", "TW Hya"}
    counts = {}
    for star, directory in folds.items():
        packet = read(directory / "participant/task.json")
        counts[star] = len(packet["test"])
        assert set(packet["sources"]) == {star}
        assert max(r["day"] for r in packet["history"]) < packet["anchor"]["day"] < min(r["day"] for r in packet["test"])
        assert all("y" not in r and "aux" not in r for r in [packet["anchor"], *packet["test"]])
        assert [b["band"] for b in packet["followup_options"]] == ["u'", "i'"]
    assert counts == {"BP Tau": 4, "RU Lup": 11, "TW Hya": 9}
    replacement = tmp_path / "unregistered.json"
    replacement.write_text('{"task_id":"another-edition"}', encoding="utf-8")
    monkeypatch.setattr(tune, "PUBLIC", replacement)
    with pytest.raises(ValueError, match="pinned public"):
        list(tune.development_folds(tmp_path / "elsewhere"))


def test_proposals_freeze_replay_and_receipts(tmp_path):
    session = tune.TuningSession(tmp_path / "session")
    first = session.start(2)
    decay = {**strategy.REFERENCE, "half_life_days": 2}
    a = session.propose(decay, "Test decorrelation between visits.", 0)
    assert a["attempts"][1]["accepted"] and a["incumbent"] == 1
    assert a["attempts"][1]["result"]["loss"] < first["attempts"][0]["result"]["loss"]
    assert session.propose(decay, "Retry", 0) == a
    wide = {**decay, "interval_scale": 5}
    with pytest.raises(ValueError, match="superseded"):
        session.propose(wide, "Older feedback", 0)
    b = session.propose(wide, "Test a very broad interval.", 1)
    assert not b["attempts"][2]["accepted"] and b["incumbent"] == 1
    with pytest.raises(ValueError, match="budget"):
        session.propose({**decay, "persistence": 0}, "Try again", 2)
    with pytest.raises(ValueError, match="latest"):
        session.freeze(1)
    frozen = session.freeze(2)
    assert read(session.directory / "report.json") == frozen == tune.TuningSession(session.directory).freeze(2)
    artifact = read(session.directory / "frozen.json")
    assert frozen["frozen"] == artifact and artifact["candidate"] == decay
    assert artifact["attempts_sha256"] == digest(frozen["attempts"])
    directory = dict(tune.development_folds(tmp_path / "verify"))["BP Tau"]
    trial_path = tmp_path / "frozen.sqlite3"
    issue(directory, trial_path)
    trial = Trial(trial_path)
    with pytest.raises(ValueError, match="checksum"):
        strategy.run_frozen(trial, {**artifact, "candidate": wide})
    receipt = strategy.run_frozen(trial, artifact)
    assert receipt["final_receipt"] == a["attempts"][1]["result"]["stars"]["BP Tau"]["final_receipt"]
    assert strategy.run_frozen(trial, artifact) == receipt
    with pytest.raises(ValueError, match="frozen"):
        session.propose({**decay, "persistence": 0}, "More", 2)


def test_auto_cli_offline_and_resume(tmp_path):
    directory = tmp_path / "auto"
    cmd = [sys.executable, "-m", "benchmarks.stellar_variability.tune", "--session", str(directory), "auto"]
    def invoke():
        result = subprocess.run(cmd, check=True, capture_output=True, cwd=ROOT, timeout=30)
        return json.loads(result.stdout)
    state = invoke()
    assert 1 < len(state["attempts"]) <= state["max_proposals"] + 1
    assert state["frozen"]["development_loss"] == min(a["result"]["loss"] for a in state["attempts"])
    assert invoke() == state


def test_prompt_candidate_passes_only_released_evidence_to_contestant(tmp_path, monkeypatch):
    seen = []
    prompt = "Consider the time offset before changing the forecast."
    image_id = "sha256:" + "1" * 64
    def fake_image(image, message):
        assert image == image_id and message["system_prompt"] == prompt
        assert all("y" not in r and "aux" not in r for r in message["task"]["test"])
        assert ("observation" in message) == (message["phase"] == "update")
        seen.append(message["phase"])
        return reference(message)
    monkeypatch.setattr(strategy, "container_response", fake_image)
    session = tune.TuningSession(tmp_path / "prompt")
    session.start()
    image = {"kind": "image", "image_id": image_id, "system_prompt": prompt}
    state = session.propose(image, "Revise the participant's system prompt.", 0)
    assert seen == ["register", "update"] * 3
    assert state["attempts"][1]["candidate"] == image
    # The fixture runner deliberately reproduces the published reference. A tie keeps round 0.
    assert not state["attempts"][1]["accepted"]
    with pytest.raises(ValueError, match="immutable"):
        strategy.candidate({**image, "image_id": "mutable:latest"})


def test_development_mcp_drives_feedback_loop(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def exercise():
        params = StdioServerParameters(command=sys.executable, cwd=str(ROOT), args=[
            "-m", "benchmarks.stellar_variability.tune_mcp", "--session", str(tmp_path / "wire"), "--max-proposals", "1"])
        async with stdio_client(params) as (rx, tx), ClientSession(rx, tx) as client:
            await client.initialize()
            assert {t.name for t in (await client.list_tools()).tools} == {
                "read_development_status", "try_development_strategy", "freeze_development_strategy"}
            initial = (await client.call_tool("read_development_status", {})).structuredContent
            assert initial["incumbent"] == 0 and initial["frozen"] is None
            result = await client.call_tool("try_development_strategy", {
                "strategy": {**strategy.REFERENCE, "persistence": 0.0},
                "reason": "Test the control after observing the per-star signed errors.", "based_on": 0})
            assert not result.isError and len(result.structuredContent["attempts"]) == 2
            final = await client.call_tool("freeze_development_strategy", {"based_on": 1})
            assert not final.isError and final.structuredContent["frozen"]["sha256"]
    asyncio.run(exercise())
