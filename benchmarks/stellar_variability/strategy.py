"""Executable participant strategies. Built-in strategies have no file or network access."""

import math
from pathlib import Path
import re

from .analysis import baseline, reference_final, reference_plan
from .files import digest
from .runner import container_response, run_participant

FORMAT = "stellar-development-tuning/1"
REFERENCE = {"kind": "policy", "optical_weight": 1.0, "interval_scale": 1.0,
             "persistence": 0.5, "half_life_days": None}


def code_digest(*names):
    return digest({name: Path(__file__).with_name(name + ".py").read_text(encoding="utf-8") for name in names})


def solver_digest():
    return code_digest("analysis", "strategy", "runner")


def _number(value, lo, hi, field):
    if type(value) not in (int, float) or not lo <= value <= hi or not math.isfinite(value):
        raise ValueError(f"{field} must be between {lo} and {hi}")
    return float(value)


def candidate(value):
    if not isinstance(value, dict):
        raise ValueError("Expected a policy or a local image ID")
    if value.get("kind") == "image":
        if set(value) - {"kind", "image_id", "system_prompt"} or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(value.get("image_id"))):
            raise ValueError("Use an immutable local Docker image ID (sha256:...)")
        result = {"kind": "image", "image_id": value["image_id"]}
        prompt = value.get("system_prompt")
        if prompt is not None:
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("system_prompt must be nonempty text")
            result["system_prompt"] = prompt
        return result
    if value.get("kind") != "policy" or set(value) != set(REFERENCE):
        raise ValueError("Policy fields are kind, optical_weight, interval_scale, persistence and half_life_days")
    half = value["half_life_days"]
    return {"kind": "policy", "optical_weight": _number(value["optical_weight"], 0, 1, "optical_weight"),
            "interval_scale": _number(value["interval_scale"], 0.1, 5, "interval_scale"),
            "persistence": _number(value["persistence"], 0, 1, "persistence"),
            "half_life_days": None if half is None else _number(half, 0.05, 1000, "half_life_days")}


def respond(strategy, message):
    if strategy["kind"] == "image":
        if "system_prompt" in strategy:
            message = {**message, "system_prompt": strategy["system_prompt"]}
        return container_response(strategy["image_id"], message)
    p = message["task"]
    if message["phase"] == "update":
        return reference_final(p, message["plan"], message["observation"],
                               persistence=strategy["persistence"], half_life_days=strategy["half_life_days"])
    plan = reference_plan(p)
    weight, scale = strategy["optical_weight"], strategy["interval_scale"]
    if weight == 1 and scale == 1:
        return plan
    med = baseline(p, "historical_median")
    for rid, linear in plan["forecasts"].items():
        mid = weight * linear["p50"] + (1 - weight) * med[rid]["p50"]
        half = (weight * (linear["p90"] - linear["p10"]) +
                (1 - weight) * (med[rid]["p90"] - med[rid]["p10"])) / 2
        plan["forecasts"][rid] = {"p10": mid - scale * half, "p50": mid, "p90": mid + scale * half}
    return plan


def run_frozen(trial, artifact):
    payload = {k: v for k, v in artifact.items() if k != "sha256"}
    if (artifact.get("format") != FORMAT or digest(payload) != artifact.get("sha256")
            or artifact.get("solver_sha256") != solver_digest()):
        raise ValueError("Frozen strategy checksum, format or solver implementation mismatch")
    strategy = candidate(artifact["candidate"])
    with trial.transaction(True) as (db, row):
        db.execute("CREATE TABLE IF NOT EXISTS frozen_solver (id INTEGER PRIMARY KEY CHECK(id=1), sha TEXT NOT NULL)")
        bound = db.execute("SELECT sha FROM frozen_solver WHERE id=1").fetchone()
        if bound is None:
            if row["plan"] is not None:
                raise ValueError("Trial already has a submission from another participant")
            db.execute("INSERT INTO frozen_solver VALUES (1, ?)", (artifact["sha256"],))
        elif bound[0] != artifact["sha256"]:
            raise ValueError("Trial already bound to another frozen strategy")
    return {**run_participant(trial, lambda message: respond(strategy, message)), "strategy_sha256": artifact["sha256"]}
