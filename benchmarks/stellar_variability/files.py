"""Canonical edition files and immutable publication."""

import hashlib
import json
from pathlib import Path
import tempfile

from . import VERSION


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def publish(output, task_id, spec, history, later, provenance):
    """The first later visit offers one follow-up. Only subsequent visits are graded."""
    if len(later) < 4 or len([r for r in history if r["source"] == spec["focus"]]) < 5:
        raise ValueError("Need five focus history visits, an anchor and three independent test visits")
    anchor, *test = later
    options = anchor["aux"]
    if len(options) < 2:
        raise ValueError("Anchor must offer at least two distinct measured bands")
    ids = [r["id"] for r in history + later]
    if len(set(ids)) != len(ids) or any(r["source"] != spec["focus"] for r in later):
        raise ValueError("Expected distinct visit IDs and a common target for all later visits")
    def last_time(row):
        offsets = [0, row["v_offset_hours"], *(m["offset_hours"] for m in row["aux"].values())]
        return row["day"] + max(offsets) / 24

    anchor_start = anchor["day"] + min(0, anchor["v_offset_hours"], *(m["offset_hours"] for m in options.values())) / 24
    if max(last_time(x) for x in history) >= anchor_start or last_time(anchor) >= min(x["day"] for x in test):
        raise ValueError("Historical and follow-up observations must precede scored visits")

    def optical(row):
        return {k: row[k] for k in ("id", "source", "day", "v", "v_sigma", "v_offset_hours")}

    packet = {
        "version": VERSION, "task_id": task_id, **spec, "interval_level": 0.8,
        "history": history, "anchor": optical(anchor),
        "followup_options": [{"band": k, "offset_hours": v["offset_hours"]} for k, v in options.items()],
        "test": [optical(r) for r in test],
        "instructions": [
            "Predict the measured target at every test visit conditional on the supplied V observation. Give a median and central 80% interval in the target unit.",
            "Before opening one anchor band, register two competing mechanisms, distinct observable predictions, a falsifier for each, historical evidence IDs, and why this band distinguishes them.",
            "After the one measurement, submit updated predictions and explain which hypotheses it supports or weakens and what remains ambiguous. An unchanged forecast is allowed.",
        ],
    }
    bank = {"packet_sha256": digest(packet), "options": options}
    key = {"packet_sha256": digest(packet), "bank_sha256": digest(bank),
           "measurements": {r["id"]: {"value": r["y"], "sigma": r["y_sigma"]} for r in test}}
    files = {"participant/task.json": packet, "broker/followups.json": bank,
             "grader/key.json": key, "grader/provenance.json": provenance}
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        if all(read(output / name) == value for name, value in files.items()):
            return packet
        raise ValueError("Edition already exists with different contents; choose a new directory")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staging = Path(tmp) / "edition"
        for name, value in files.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(encode(value) + "\n", encoding="utf-8")
        staging.rename(output)
    return packet
