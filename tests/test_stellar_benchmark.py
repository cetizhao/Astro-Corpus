"""Regression coverage for evidence reduction, sealed stages, independent scoring and MCP."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import math
from pathlib import Path
from statistics import mean
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "src/astro_pipeline/viz/assets/stellar-development.json"
# The runnable benchmark is a checkout-level project outside the installed pipeline wheel.
sys.path.insert(0, str(ROOT))
from benchmarks.stellar_variability.analysis import baseline, reference_final, reference_plan
from benchmarks.stellar_variability.files import digest, encode, read
from benchmarks.stellar_variability.prepare import catalog_rows, independent
from benchmarks.stellar_variability.score import grade, metrics, review_packet
from benchmarks.stellar_variability.trial import Trial, issue


@pytest.fixture()
def edition(tmp_path):
    # Synthetic multiband table with duplicate input rows and unpaired blocks.
    source = tmp_path / "private-input.tsv"
    lines = ["JD\tMag\tFilter"]
    for i in range(12):
        day = 10000 + 2 * i
        for band, offset in (("U", 0), ("V", .006), ("B", .012), ("I", .03)):
            mag = 12 - .11 * i + (.3 + .04 * (i % 3) if band == "U" else offset * (i % 7))
            lines.append(f"{day + offset} {mag:.4f} {band}")
    lines.extend([lines[-1], "11000.0 12.0 V"])
    source.write_text("\n".join(lines), encoding="utf-8")
    recipe = tmp_path / "recipe.json"
    recipe.write_text(encode({"table": source.name, "rows_sha256": digest(catalog_rows(source)),
                              "programme": "private fixture programme"}), encoding="utf-8")
    out = tmp_path / "edition"
    packet = independent(recipe, out)
    assert independent(recipe, out) == packet
    return out, packet


def test_public_measurements_and_split():
    p = read(PUBLIC)
    assert len(p["sources"]) == 4 and len(p["history"]) == 65 and len(p["test"]) == 8
    assert max(r["day"] for r in p["history"]) < p["anchor"]["day"] < min(r["day"] for r in p["test"])
    assert {x["band"] for x in p["followup_options"]} == {"u'", "i'"}
    optical_keys = {"id", "source", "day", "v", "v_sigma", "v_offset_hours"}
    assert all(set(r) == optical_keys for r in [p["anchor"], *p["test"]])
    rows = [r for r in p["history"] if r["source"] == "GM Aur"]
    assert len(rows) == 10
    for r in rows:
        visits = r["spectra"]
        for s in visits:
            assert all(2900 <= w <= 2950 for w in s["wavelength_A"])
        assert r["y"] == pytest.approx(mean(mean(s["flux"]) for s in visits), abs=1e-8)
        variance = sum(sum(e**2 for e in s["sigma"]) / len(s["sigma"])**2 for s in visits)
        assert r["y_sigma"] == pytest.approx(math.sqrt(variance) / len(visits), abs=1e-8)
        assert abs(r["v_offset_hours"]) <= 12


def test_private_provenance_and_edition_binding(edition, tmp_path):
    out, packet = edition
    audit = read(out / "grader/provenance.json")
    assert len(audit["raw_rows"]) == 50
    assert len({r["row"] for r in audit["raw_rows"]}) == 50
    assert audit["selections"][-1]["status"] == "no U/V within 1 h"
    assert packet["history"][0]["day"] == 0
    assert not any(word in encode(packet) for word in ("private fixture", "private-input", "rows_sha256", "10000."))
    assert [p.name for p in (out / "participant").iterdir()] == ["task.json"]
    assert all(r["y_sigma"] is None for r in packet["history"])
    bad = read(out / "broker/followups.json")
    bad["packet_sha256"] = "different"
    (out / "broker/followups.json").write_text(encode(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        issue(out, tmp_path / "x.sqlite3")


def test_freeze_and_outcome_based_scoring(edition, tmp_path):
    out, p = edition
    db = tmp_path / "trial.sqlite3"
    issue(out, db)
    t, key = Trial(db), read(out / "grader/key.json")
    with pytest.raises(ValueError, match="already issued"):
        issue(out, db)
    with pytest.raises(ValueError, match="Register"):
        t.open()
    with pytest.raises(ValueError, match="completed"):
        grade(t, key)
    plan = reference_plan(p)
    bad = deepcopy(plan)
    bad["hypotheses"][0]["evidence_ids"] = ["invented ID"]
    with pytest.raises(ValueError, match="Cite"):
        t.register(bad)
    bad = deepcopy(plan)
    bad["forecasts"][p["test"][0]["id"]]["p50"] = float("nan")
    with pytest.raises(ValueError, match="finite"):
        t.register(bad)
    alternative = deepcopy(plan)
    alternative["band"] = p["followup_options"][1]["band"]
    def attempt(item):
        try:
            return t.register(item)["band"]
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, (plan, alternative)))
    assert outcomes.count(None) == 1
    winner = plan if outcomes[0] is not None else alternative
    t.register(winner)
    with pytest.raises(ValueError, match="Open"):
        t.finish({})
    chosen = t.open()
    assert chosen == t.open() and chosen["band"] == winner["band"]
    f = reference_final(p, winner, chosen)
    t.finish(f)
    assert t.finish(f)["final_receipt"] == t.status()["final_receipt"]
    with pytest.raises(ValueError, match="frozen"):
        t.finish({**f, "limitations": "changed"})
    score = grade(t, key)
    assert score["expert_review"] == "pending"
    assert set(score["results"]) == {"preregistered", "final", "historical_median", "optical_linear"}
    assert "results" not in review_packet(t)
    with pytest.raises(ValueError, match="another edition"):
        grade(t, {**key, "bank_sha256": "x"})


def test_score_counts_width_and_accepts_alternative_science():
    p = read(PUBLIC)
    rows = [r for r in p["history"] if r["source"] == "GM Aur"]
    train = {**p, "history": rows[:6], "test": rows[6:]}
    truth = {r["id"]: {"value": r["y"], "sigma": r["y_sigma"]} for r in rows[6:]}
    positive = baseline(train, "historical_median")
    wrong_sign = {rid: {k: -abs(q["p50"]) for k in q} for rid, q in positive.items()}
    broad = {rid: {**q, "p10": -100, "p90": 100} for rid, q in positive.items()}
    correct = {rid: {k: v["value"] for k in ("p10", "p50", "p90")} for rid, v in truth.items()}
    assert metrics(correct, truth)["summary"]["mae"] == 0  # Scoring invariant only.
    stats = metrics(positive, truth)["summary"]
    assert stats["mae"] < metrics(wrong_sign, truth)["summary"]["mae"]
    assert stats["interval_score80"] < metrics(broad, truth)["summary"]["interval_score80"]


def test_real_stdio_all_stages(edition, tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    out, packet = edition
    db = tmp_path / "issued.sqlite3"
    issue(out, db)

    async def exercise():
        params = StdioServerParameters(command=sys.executable, cwd=str(ROOT), args=[
            "-m", "benchmarks.stellar_variability.server", "--trial", str(db)])
        async with stdio_client(params) as (rx, tx), ClientSession(rx, tx) as client:
            await client.initialize()
            names = {t.name for t in (await client.list_tools()).tools}
            assert names == {"read_task", "read_history", "read_historical_spectrum",
                             "preregister", "open_followup", "submit_final"}
            assert (await client.list_resources()).resources == []
            reply = await client.call_tool("read_task", {})
            assert not reply.isError and "measurements" not in reply.structuredContent
            assert (await client.call_tool("open_followup", {})).isError
            reply = await client.call_tool("read_history", {"limit": 2})
            assert len(reply.structuredContent["visits"]) == 2
            assert (await client.call_tool("read_historical_spectrum", {"visit_id": packet["test"][0]["id"]})).isError
            plan = reference_plan(packet)
            assert not (await client.call_tool("preregister", {"plan": plan})).isError
            granted = (await client.call_tool("open_followup", {})).structuredContent
            assert granted["band"] == plan["band"]
            final = reference_final(packet, plan, granted)
            assert not (await client.call_tool("submit_final", {"submission": final})).isError
            assert (await client.call_tool("read_task", {})).structuredContent["stage"] == "complete"
    asyncio.run(exercise())
