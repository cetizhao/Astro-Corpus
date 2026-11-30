"""Issue a trial, interact with it, or score a frozen submission on the operator side."""

import argparse
import json
from pathlib import Path
import subprocess
from sys import stdin

from .files import encode, read
from .runner import container_response, reference, run_participant
from .score import grade, review_packet
from .trial import Trial, issue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    commands = {name: sub.add_parser(name) for name in
                ("issue", "status", "register", "open", "finish", "reference", "run-image", "run-frozen", "score", "review")}
    for p in commands.values():
        p.add_argument("--trial", type=Path, required=True)
    commands["issue"].add_argument("--edition", type=Path, required=True)
    for name in ("register", "finish"):
        commands[name].add_argument("--input", type=Path, required=True)
    commands["run-image"].add_argument("--image", required=True, help="Local participant image")
    commands["run-frozen"].add_argument("--strategy", type=Path, required=True, help="Frozen development strategy JSON")
    commands["score"].add_argument("--key", type=Path, required=True)
    for name in ("score", "review"):
        commands[name].add_argument("--output", type=Path)
    sub.add_parser("reference-stdio", help="Example contestant: one JSON message on stdin, one reply on stdout")
    args = parser.parse_args()
    if args.cmd == "reference-stdio":
        print(encode(reference(json.load(stdin))))
        return
    trial = Trial(args.trial)
    if args.cmd == "issue":
        issue(args.edition, args.trial)
        result = trial.status()
    elif args.cmd == "status":
        result = trial.status()
    elif args.cmd == "register":
        result = trial.register(read(args.input))
    elif args.cmd == "open":
        result = trial.open()
    elif args.cmd == "finish":
        result = trial.finish(read(args.input))
    elif args.cmd == "reference":
        result = run_participant(trial, reference)
    elif args.cmd == "run-frozen":
        from .strategy import run_frozen
        result = run_frozen(trial, read(args.strategy))
    elif args.cmd == "run-image":
        image_id = subprocess.run(["docker", "image", "inspect", "--format={{.Id}}", args.image],
                                  capture_output=True, text=True, check=True).stdout.strip()
        result = run_participant(trial, lambda m: container_response(image_id, m))
    elif args.cmd == "score":
        result = grade(trial, read(args.key))
    else:
        result = review_packet(trial)
    if getattr(args, "output", None):
        args.output.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                               encoding="utf-8")
    else:
        print(encode(result))


if __name__ == "__main__":
    main()
