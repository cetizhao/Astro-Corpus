"""Development-only MCP for an external agent to propose, evaluate and freeze its own revisions."""

import argparse
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

from .tune import TuningSession


class Policy(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    kind: Literal["policy"]
    optical_weight: float = Field(ge=0, le=1, description="Weight on optical linear forecast; the rest uses the historical median.")
    interval_scale: float = Field(ge=0.1, le=5, description="Multiply the blended 80% half-width by this factor.")
    persistence: float = Field(ge=0, le=1, description="Fraction of the historical residual-regression shift applied after the anchor.")
    half_life_days: float | None = Field(ge=0.05, le=1000, description="Optional exponential time decay of that shift; null for constant.")


class Image(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kind: Literal["image"]
    image_id: str = Field(pattern=r"^sha256:[0-9a-f]{64}$", description="Locally built contestant image ID with the two-stage JSON stdin/stdout interface.")
    system_prompt: str | None = Field(default=None, description="For a prompt-aware participant, the exact solver instructions to send in both stages.")


def create_server(session):
    server = FastMCP("Stellar Variability Development",
                     instructions="Inspect per-star errors, propose one executable revision with a reason, read its feedback and repeat within the fixed budget. Freeze the best evaluated strategy. Only public historical data are scored.")

    @server.tool()
    def read_development_status() -> dict[str, Any]:
        """Read the objective, budget, competing strategies, accepted rounds and per-star errors."""
        return session.status()

    @server.tool()
    def try_development_strategy(strategy: Policy | Image, reason: str, based_on: int) -> dict[str, Any]:
        """Evaluate a revision on identical public splits. based_on is the latest observed round number."""
        return session.propose(strategy.model_dump(), reason, based_on)

    @server.tool()
    def freeze_development_strategy(based_on: int) -> dict[str, Any]:
        """End development and export the best executable strategy with the complete experiment report."""
        return session.freeze(based_on)

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--max-proposals", type=int)
    args = parser.parse_args()
    session = TuningSession(args.session)
    session.start(args.max_proposals)
    create_server(session).run()
