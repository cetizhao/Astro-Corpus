"""Contestant-only stdio interface. The broker has no scoring key or library tools."""

import argparse
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

from .trial import Trial


class Submission(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Quantiles(Submission):
    p10: float
    p50: float
    p90: float


class Hypothesis(Submission):
    mechanism: str
    prediction: str
    falsifier: str
    evidence_ids: list[str]
    followup_range: list[float] = Field(min_length=2, max_length=2)


class Plan(Submission):
    forecasts: dict[str, Quantiles]
    hypotheses: list[Hypothesis] = Field(min_length=2, max_length=2)
    band: str
    choice_reason: str


class Final(Submission):
    forecasts: dict[str, Quantiles]
    interpretation: str
    limitations: str


def create_server(trial):
    server = FastMCP("Stellar Variability Benchmark")
    packet = trial.packet()

    @server.tool()
    def read_task() -> dict[str, Any]:
        """Read the target, units, test visits, anchor options, protocol and current stage."""
        return {**{k: v for k, v in packet.items() if k != "history"},
                "historical_visits": len(packet["history"]), **trial.status()}

    @server.tool()
    def read_history(source: str | None = None, offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """Read paired historical target/V measurements, errors, signed offsets and auxiliary bands."""
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Use offset >= 0 and limit between 1 and 100")
        rows = [r for r in packet["history"] if source is None or r["source"] == source]
        page = [{k: v for k, v in r.items() if k != "spectra"} for r in rows[offset:offset+limit]]
        return {"total": len(rows), "visits": page}

    @server.tool()
    def read_historical_spectrum(visit_id: str) -> dict[str, Any]:
        """Read released historical GM Aur band pixels, fluxes and errors for independent reduction."""
        for r in packet["history"]:
            if r["id"] == visit_id and "spectra" in r:
                return {"id": visit_id, "unit": packet["unit"], "spectra": r["spectra"]}
        raise ValueError("No released historical spectrum for this ID")

    @server.tool()
    def preregister(plan: Plan) -> dict[str, Any]:
        """Freeze forecasts, two falsifiable hypotheses and the single band to request at the anchor."""
        return trial.register(plan.model_dump())

    @server.tool()
    def open_followup() -> dict[str, Any]:
        """Read the single registered anchor measurement. Repeated reads return the same observation."""
        return trial.open()

    @server.tool()
    def submit_final(submission: Final) -> dict[str, Any]:
        """Freeze updated quantiles, interpretation and limitations. Scoring is done separately."""
        return trial.finish(submission.model_dump())

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", type=Path, required=True)
    create_server(Trial(parser.parse_args().trial)).run()
