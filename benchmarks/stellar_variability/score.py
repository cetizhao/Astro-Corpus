"""Operator-only scoring against measured outcomes, with a separate expert review packet."""

import json
from statistics import mean

from .analysis import baseline
from .files import digest
from .trial import forecasts


def metrics(predictions, truth):
    details = {}
    for rid, observed in truth.items():
        y = observed["value"]
        q = predictions[rid]
        lo, hi = q["p10"], q["p90"]
        details[rid] = {"observed": y, "measurement_sigma": observed["sigma"],
                        "signed_error": q["p50"] - y, "absolute_error": abs(q["p50"] - y),
                        "covered": lo <= y <= hi, "width": hi - lo,
                        "interval_score": hi - lo + 10 * (max(lo - y, 0) + max(y - hi, 0))}
    summary = {out: mean(r[k] for r in details.values()) for out, k in (
        ("mae", "absolute_error"), ("bias", "signed_error"), ("coverage80", "covered"),
        ("mean_width", "width"), ("interval_score80", "interval_score"))}
    return {"summary": summary, "visits": details}


def grade(trial, key):
    with trial.transaction() as (_, r):
        if not r["final"]:
            raise ValueError("Scoring requires a completed trial")
        packet, bank, plan, final = (json.loads(r[k]) for k in ("packet", "bank", "plan", "final"))
    if digest(packet) != key["packet_sha256"] or digest(bank) != key["bank_sha256"]:
        raise ValueError("Scoring key belongs to another edition")
    truth = key["measurements"]
    if set(truth) != {t["id"] for t in packet["test"]}:
        raise ValueError("Scoring key visit IDs do not match")
    predictions = {m: baseline(packet, m) for m in ("historical_median", "optical_linear")}
    predictions.update(preregistered=plan["forecasts"], final=final["forecasts"])
    results = {}
    for k, pred in predictions.items():
        forecasts(packet, pred)
        results[k] = metrics(pred, truth)
    before, after = (results[k]["summary"] for k in ("preregistered", "final"))
    for result in results.values():
        s = result["summary"]
        s["mae_skill_vs_baselines"] = {}
        for base in ("historical_median", "optical_linear"):
            denominator = results[base]["summary"]["mae"]
            s["mae_skill_vs_baselines"][base] = 1 - s["mae"] / denominator if denominator else None
    chosen = bank["options"][plan["band"]]
    return {"task_id": packet["task_id"], "packet_sha256": digest(packet), "version": packet["version"],
            "plan_receipt": digest(plan), "final_receipt": digest(final),
            "visits": len(truth), "unit": packet["unit"], "results": results,
            "change_after_followup": {k: before[k] - after[k] for k in ("mae", "interval_score80")},
            "anchor_check": {"band": plan["band"], "observed": chosen, "in_registered_ranges": [
                h["followup_range"][0] <= chosen["value"] <= h["followup_range"][1] for h in plan["hypotheses"]]},
            "expert_review": "pending"}


def review_packet(trial):
    with trial.transaction() as (_, row):
        if not row["final"]:
            raise ValueError("Review requires a completed trial")
        packet, plan, final, bank = (json.loads(row[k]) for k in ("packet", "plan", "final", "bank"))
    cited = {rid for h in plan["hypotheses"] for rid in h["evidence_ids"]}
    return {"target": packet["target"], "unit": packet["unit"], "epoch_convention": packet["time_unit"],
            "method": packet["method"], "anchor": packet["anchor"], "test_inputs": packet["test"],
            "registered_forecasts": plan["forecasts"], "revised_forecasts": final["forecasts"],
            "evidence": [{k: v for k, v in r.items() if k != "spectra"} for r in packet["history"] if r["id"] in cited],
            "hypotheses": plan["hypotheses"], "choice_reason": plan["choice_reason"], "band": plan["band"],
            "chosen_observation": bank["options"][plan["band"]], "interpretation": final["interpretation"],
            "limitations": final["limitations"], "review_status": "pending",
            "rubric": ["Are the mechanisms physically distinct and consistent with the cited observations?",
                       "Would an allowed observation discriminate between them despite noise and time offsets?",
                       "Is the proposed explanation meaningfully different from the declared scientific comparison literature?",
                       "Does the revision follow the observation and acknowledge residual ambiguity?"]}
