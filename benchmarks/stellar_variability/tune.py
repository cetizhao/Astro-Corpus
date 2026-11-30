"""Autonomous development on the shipped public observations. No blind-edition input."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
from statistics import mean
import subprocess
import tempfile
import json

from .files import digest, encode, publish, read
from .runner import run_participant
from .score import grade
from .strategy import FORMAT, REFERENCE, candidate, code_digest, respond, solver_digest
from .trial import Trial, issue

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = ROOT / "src/astro_pipeline/viz/assets/stellar-development.json"
PUBLIC_SHA = "69ecc031e5e8f19214374e8e37430207a8c5467c4a74cba5fdf472e9ca8645fe"
OBJECTIVE = "Equal weight per star; mean of MAE and 80% interval score, each relative to the historical median baseline. Lower wins; keep the incumbent on ties."


def development_folds(directory):
    public = read(PUBLIC)
    if public["task_id"] != "ullyses-gm-aur-dev" or digest(public) != PUBLIC_SHA:
        raise ValueError("Expected the pinned public ULLYSES development packet")
    bands = [b["band"] for b in public["followup_options"]]
    for star in sorted(set(public["sources"]) - {public["focus"]}):
        rows = sorted((r for r in public["history"] if r["source"] == star), key=lambda r: r["day"])
        # Prefer a season boundary with at least 5 prior visits and 4 later visits.
        # Within a single season use the earliest 60% for the historical observations.
        gaps = [(rows[i]["day"] - rows[i-1]["day"], i) for i in range(5, len(rows) - 3)]
        gap, split = max(gaps)
        if gap < 30:
            split = int(len(rows) * 0.6)
        history, later = rows[:split], rows[split:]
        # Published JSON sorts object keys. Restore the declared band order used by the reference.
        anchor = later[0]
        later[0] = {**anchor, "aux": {b: anchor["aux"][b] for b in bands if b in anchor["aux"]}}
        spec = {k: public[k] for k in ("unit", "v_band", "target", "time_unit", "method")}
        spec.update(focus=star, sources={star: public["sources"][star]})
        edition = directory / star.replace(" ", "-")
        publish(edition, "development-history-" + star.replace(" ", "-"), spec, history, later,
                {"parent_packet_sha256": PUBLIC_SHA, "history_ids": [r["id"] for r in history],
                 "anchor_id": anchor["id"], "test_ids": [r["id"] for r in later[1:]]})
        yield star, edition


def evaluate(strategy, directory):
    stars = {}
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        for star, edition in development_folds(Path(temporary)):
            db = edition / "participant.sqlite3"
            issue(edition, db)
            trial = Trial(db)
            run_participant(trial, lambda message: respond(strategy, message))
            score = grade(trial, read(edition / "grader/key.json"))
            results = score["results"]
            final = results["final"]["summary"]
            med = results["historical_median"]["summary"]
            mae_ratio = final["mae"] / med["mae"]
            interval_ratio = final["interval_score80"] / med["interval_score80"]
            packet = trial.packet()
            errors = results["final"]["visits"]
            worst = max(packet["test"], key=lambda r: errors[r["id"]]["absolute_error"])
            rid = worst["id"]
            stars[star] = {"visits": score["visits"], "history_visits": len(packet["history"]),
                           "anchor_id": packet["anchor"]["id"], "band": score["anchor_check"]["band"],
                           "mae": final["mae"], "historical_median_mae": med["mae"],
                           "optical_linear_mae": results["optical_linear"]["summary"]["mae"],
                           "bias": final["bias"], "coverage80": final["coverage80"],
                           "mean_width": final["mean_width"], "interval_score80": final["interval_score80"],
                           "mae_ratio": mae_ratio, "interval_ratio": interval_ratio,
                           "loss": (mae_ratio + interval_ratio) / 2,
                           "mae_drop_after_followup": score["change_after_followup"]["mae"],
                           "largest_error": {"visit": rid, "v": worst["v"], "v_offset_hours": worst["v_offset_hours"],
                                             "days_after_anchor": worst["day"] - packet["anchor"]["day"],
                                             "pre_signed_error": results["preregistered"]["visits"][rid]["signed_error"],
                                             **errors[rid]},
                           "plan_receipt": score["plan_receipt"], "final_receipt": score["final_receipt"]}
    return {"loss": mean(s["loss"] for s in stars.values()), "stars": stars}


def _export(path, value):
    if path.exists():
        if read(path) != value:
            raise ValueError(f"Different export already exists at {path.name}")
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        staged.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
        staged.replace(path)


class TuningSession:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.db = self.directory / "tuning.sqlite3"
        self.engine = code_digest("tune", "analysis", "strategy", "runner", "trial", "score", "files")

    def connect(self, create=False):
        mode = "rwc" if create else "rw"
        return sqlite3.connect(self.db.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=10)

    def load(self, db):
        state = json.loads(db.execute("SELECT state FROM session WHERE id=1").fetchone()[0])
        if state["engine_sha256"] != self.engine or state["packet_sha256"] != PUBLIC_SHA:
            raise ValueError("Session uses a different evaluator or data version; open a new session")
        return state

    def status(self):
        with closing(self.connect()) as db:
            return self.load(db)

    def start(self, limit=None):
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("max proposals must be a positive integer")
        self.directory.mkdir(parents=True, exist_ok=True)
        with closing(self.connect(create=True)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS session(id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL)")
            if db.execute("SELECT 1 FROM session").fetchone() is None:
                result = evaluate(REFERENCE, self.directory)
                baseline = {"round": 0, "based_on": None, "reason": "Published reference participant.",
                            "candidate": REFERENCE, "candidate_sha256": digest(REFERENCE),
                            "accepted": True, "result": result}
                state = {"format": FORMAT, "packet_sha256": PUBLIC_SHA, "engine_sha256": self.engine,
                         "task": "Predict later HST 2900–2950 Å flux density from V, in units of 10^-14 erg s^-1 cm^-2 Å^-1. Register before opening one anchor band. Nominal interval coverage is 80%.",
                         "split": "One ordered historical replay per supporting star. Use a season break of at least 30 days if available; otherwise use the first 60% as history. Next visit is the anchor. GM Aur is reserved for a later public check.",
                         "max_proposals": limit or 5, "objective": OBJECTIVE, "incumbent": 0,
                         "attempts": [baseline], "frozen": None}
                db.execute("INSERT OR IGNORE INTO session VALUES(1, ?)", (encode(state),))
            state = self.load(db)
            if limit is not None and limit != state["max_proposals"]:
                raise ValueError("The existing session has a different fixed budget")
            return state

    @staticmethod
    def _check(state, fingerprint, based_on):
        if any(a["candidate_sha256"] == fingerprint for a in state["attempts"]):
            return False
        if state["frozen"]:
            raise ValueError("Development session is frozen")
        current = len(state["attempts"]) - 1
        if based_on != current:
            raise ValueError("Earlier feedback was superseded; read the current round")
        if current >= state["max_proposals"]:
            raise ValueError("Proposal budget exhausted; freeze the incumbent")
        return True

    def propose(self, value, reason, based_on):
        strategy = candidate(value)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Explain the expected change before evaluating it")
        fingerprint = digest(strategy)
        state = self.status()
        if not self._check(state, fingerprint, based_on):
            return state
        # Slow contestant execution occurs outside the write transaction.
        try:
            result = evaluate(strategy, self.directory)
        except (ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            if strategy["kind"] != "image":
                raise
            result = {"error": f"{type(exc).__name__}: {str(exc)[:400]}"}
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = self.load(db)
            if not self._check(state, fingerprint, based_on):
                return state
            previous = state["attempts"][state["incumbent"]]["result"]["loss"]
            accepted = "loss" in result and result["loss"] < previous - 1e-12
            index = len(state["attempts"])
            state["attempts"].append({"round": index, "based_on": based_on, "reason": reason.strip(),
                                      "candidate": strategy, "candidate_sha256": fingerprint,
                                      "accepted": accepted, "result": result})
            if accepted:
                state["incumbent"] = index
            db.execute("UPDATE session SET state=? WHERE id=1", (encode(state),))
            return state

    def freeze(self, based_on):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = self.load(db)
            if not state["frozen"]:
                if based_on != len(state["attempts"]) - 1:
                    raise ValueError("Read the latest feedback before freezing")
                best = state["attempts"][state["incumbent"]]
                artifact = {"format": FORMAT, "solver_sha256": solver_digest(), "packet_sha256": PUBLIC_SHA,
                            "attempts_sha256": digest(state["attempts"]), "selected_round": best["round"],
                            "candidate": best["candidate"], "development_loss": best["result"]["loss"]}
                state["frozen"] = {**artifact, "sha256": digest(artifact)}
                db.execute("UPDATE session SET state=? WHERE id=1", (encode(state),))
        _export(self.directory / "frozen.json", state["frozen"])
        _export(self.directory / "report.json", state)
        return state


def suggest(state):
    """Feedback-driven, deterministic proposer for machines without a local language model."""
    best = state["attempts"][state["incumbent"]]
    policy = best["candidate"]
    if policy["kind"] != "policy":
        return None
    stars = list(best["result"]["stars"].values())
    coverage = mean(s["coverage80"] for s in stars)
    edits = []
    if coverage < 0.79:
        edits.append(({"interval_scale": min(5, policy["interval_scale"] * 1.3)},
                      f"Mean coverage {coverage:.2f} is below 0.80; test wider intervals."))
    elif coverage > 0.81:
        edits.append(({"interval_scale": max(0.1, policy["interval_scale"] * 0.8)},
                      f"Mean coverage {coverage:.2f} exceeds 0.80; test narrower intervals."))
    prefer_median = sum(s["historical_median_mae"] < s["optical_linear_mae"] for s in stars)
    if prefer_median:
        edits.append(({"optical_weight": round(policy["optical_weight"] * 0.5, 4)},
                      f"The historical median beats the linear baseline on {prefer_median} stars; test partial shrinkage."))
    harmed = sum(s["mae_drop_after_followup"] < 0 for s in stars)
    if harmed:
        edits.extend([({"half_life_days": 2.0}, f"The update increases MAE on {harmed} stars; test a two-day decay."),
                      ({"persistence": 0.0}, "Compare the revised forecasts to a zero-shift control.")])
    else:
        edits.append(({"persistence": min(1, policy["persistence"] + 0.25)},
                      "The anchor update did not increase MAE on any star; test a stronger correction."))
    tried = {a["candidate_sha256"] for a in state["attempts"]}
    for edit, reason in edits:
        proposal = candidate({**policy, **edit})
        if digest(proposal) not in tried:
            return proposal, reason
    return None


def automatic(session, limit=None):
    state = session.start(limit)
    while not state["frozen"] and len(state["attempts"]) - 1 < state["max_proposals"]:
        proposal = suggest(state)
        if proposal is None:
            break
        state = session.propose(*proposal, based_on=len(state["attempts"]) - 1)
    return session.freeze(len(state["attempts"]) - 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True, help="Dedicated local tuning output directory")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "auto"):
        sub.add_parser(name).add_argument("--max-proposals", type=int)
    sub.add_parser("status")
    add = sub.add_parser("propose")
    add.add_argument("--candidate", type=Path, required=True)
    add.add_argument("--reason", required=True)
    add.add_argument("--based-on", type=int, required=True)
    sub.add_parser("freeze").add_argument("--based-on", type=int, required=True)
    args = parser.parse_args()
    session = TuningSession(args.session)
    if args.command == "auto":
        state = automatic(session, args.max_proposals)
    elif args.command == "start":
        state = session.start(args.max_proposals)
    elif args.command == "propose":
        state = session.propose(read(args.candidate), args.reason, args.based_on)
    elif args.command == "freeze":
        state = session.freeze(args.based_on)
    else:
        state = session.status()
    # ASCII-escaped JSON also survives legacy Windows pipes; saved reports are UTF-8.
    print(json.dumps(state, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
