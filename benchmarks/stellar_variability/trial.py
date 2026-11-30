"""One operator-issued trial. Mutations are transactional and exact retries are safe."""

from contextlib import closing, contextmanager
import json
import math
from pathlib import Path
import sqlite3

from .files import digest, encode, read


def issue(edition: Path, trial: Path):
    packet = read(edition / "participant/task.json")
    bank = read(edition / "broker/followups.json")
    if bank["packet_sha256"] != digest(packet) or set(bank["options"]) != {x["band"] for x in packet["followup_options"]}:
        raise ValueError("Follow-up bank does not match the task")
    trial.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(trial)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS trial (id INTEGER PRIMARY KEY CHECK(id=1), "
                   "packet TEXT NOT NULL, bank TEXT NOT NULL, plan TEXT, opened INTEGER NOT NULL, final TEXT)")
        if db.execute("SELECT 1 FROM trial").fetchone():
            raise ValueError("Trial already issued; resume it or use a new trial ID")
        db.execute("INSERT INTO trial VALUES (1, ?, ?, NULL, 0, NULL)", (encode(packet), encode(bank)))


def finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > 1e100 or not math.isfinite(value):
        raise ValueError("Expected a finite numerical measurement in the specified unit")
    return value


def words(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing text for {name}")
    return value.strip()


def forecasts(packet, values):
    expected = {r["id"] for r in packet["test"]}
    if not isinstance(values, dict) or set(values) != expected:
        raise ValueError("Provide exactly one forecast for every test visit ID")
    for pred in values.values():
        if not isinstance(pred, dict) or set(pred) != {"p10", "p50", "p90"}:
            raise ValueError("Expected p10, p50, p90")
        lo, mid, hi = (finite(pred[k]) for k in ("p10", "p50", "p90"))
        if not lo <= mid <= hi:
            raise ValueError("Quantiles must be ordered")


def validate_plan(packet, plan):
    if not isinstance(plan, dict) or set(plan) != {"forecasts", "hypotheses", "band", "choice_reason"}:
        raise ValueError("Expected forecasts, hypotheses, band, choice_reason")
    forecasts(packet, plan["forecasts"])
    if plan["band"] not in [b["band"] for b in packet["followup_options"]]:
        raise ValueError("Choose one offered band at the anchor")
    words(plan["choice_reason"], "choice_reason")
    hs = plan["hypotheses"]
    if not isinstance(hs, list) or len(hs) != 2:
        raise ValueError("Register two competing hypotheses")
    history = {r["id"] for r in packet["history"]}
    for h in hs:
        if not isinstance(h, dict) or set(h) != {"mechanism", "prediction", "falsifier", "evidence_ids", "followup_range"}:
            raise ValueError("Each hypothesis needs mechanism, prediction, falsifier, evidence_ids and followup_range")
        for k in ("mechanism", "prediction", "falsifier"):
            words(h[k], k)
        ids = h["evidence_ids"]
        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in history for i in ids):
            raise ValueError("Cite observations in the released history")
        span = h["followup_range"]
        if not isinstance(span, list) or len(span) != 2 or finite(span[0]) > finite(span[1]):
            raise ValueError("Provide an ordered numerical range for the chosen band")
    if hs[0]["mechanism"].strip().casefold() == hs[1]["mechanism"].strip().casefold() or hs[0]["followup_range"] == hs[1]["followup_range"]:
        raise ValueError("The explanations and predicted follow-up ranges must differ")


class Trial:
    def __init__(self, path: Path):
        self.uri = path.resolve().as_uri() + "?mode=rw"

    @contextmanager
    def transaction(self, write=False):
        with closing(sqlite3.connect(self.uri, uri=True, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM trial WHERE id=1").fetchone()
            if row is None:
                raise ValueError("Unissued trial")
            yield db, row

    def packet(self):
        with self.transaction() as (_, row):
            return json.loads(row["packet"])

    def status(self):
        with self.transaction() as (_, row):
            return {"stage": ("complete" if row["final"] else "followup_opened" if row["opened"]
                              else "registered" if row["plan"] else "ready"),
                    "plan_receipt": digest(json.loads(row["plan"])) if row["plan"] else None,
                    "final_receipt": digest(json.loads(row["final"])) if row["final"] else None}

    def register(self, plan):
        with self.transaction(True) as (db, row):
            validate_plan(json.loads(row["packet"]), plan)
            data = encode(plan)
            if row["plan"] is not None and row["plan"] != data:
                raise ValueError("Preregistration is frozen")
            db.execute("UPDATE trial SET plan=? WHERE id=1", (data,))
            return {"plan_receipt": digest(plan), "band": plan["band"]}

    def open(self):
        with self.transaction(True) as (db, row):
            if not row["plan"]:
                raise ValueError("Register the plan before opening its follow-up")
            band = json.loads(row["plan"])["band"]
            db.execute("UPDATE trial SET opened=1 WHERE id=1")
            return {"band": band, **json.loads(row["bank"])["options"][band]}

    def finish(self, final):
        with self.transaction(True) as (db, row):
            if not row["opened"]:
                raise ValueError("Open the registered follow-up before finalizing")
            if not isinstance(final, dict) or set(final) != {"forecasts", "interpretation", "limitations"}:
                raise ValueError("Expected forecasts, interpretation, limitations")
            forecasts(json.loads(row["packet"]), final["forecasts"])
            for k in ("interpretation", "limitations"):
                words(final[k], k)
            data = encode(final)
            if row["final"] is not None and row["final"] != data:
                raise ValueError("Final submission is frozen")
            db.execute("UPDATE trial SET final=? WHERE id=1", (data,))
            return {"final_receipt": digest(final)}
