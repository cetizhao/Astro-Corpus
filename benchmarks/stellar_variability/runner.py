"""Run a two-stage participant using only the evidence released at each stage."""

import json
import subprocess

from .analysis import reference_final, reference_plan
from .files import encode


def run_participant(trial, respond):
    packet = trial.packet()
    with trial.transaction() as (_, row):
        plan = json.loads(row["plan"]) if row["plan"] else None
        finished = row["final"] is not None
    if finished:
        return trial.status()
    if plan is None:
        plan = respond({"phase": "register", "task": packet})
        trial.register(plan)
    observation = trial.open()
    final = respond({"phase": "update", "task": packet, "plan": plan, "observation": observation})
    trial.finish(final)
    return trial.status()


def reference(message):
    if message["phase"] == "register":
        return reference_plan(message["task"])
    return reference_final(message["task"], message["plan"], message["observation"])


def container_response(image_id, message):
    # The contestant image has no host mounts, network, or private inputs.
    cmd = ["docker", "run", "-i", "--rm", "--pull=never", "--network=none", "--read-only",
           "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=128",
           "--memory=1g", "--tmpfs=/tmp:rw,size=64m", image_id]
    result = subprocess.run(cmd, input=encode(message), capture_output=True, text=True,
                            encoding="utf-8", timeout=180, check=True)
    return json.loads(result.stdout)
