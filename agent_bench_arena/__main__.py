"""Command-line entry point."""

import argparse
import sys
from pathlib import Path

from .baselines import BASELINES
from .catalog import TASKS
from .live import AdapterError, OpenAICompatible
from .receipts import load
from .reports import export
from .runner import TaskRunner, replay
from .sandbox import SandboxError


def parser():
    root = argparse.ArgumentParser(prog="agent-bench-arena")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show task contracts and baseline names")
    run = commands.add_parser("run", help="run selected agents; default: all offline baselines")
    run.add_argument("--agent", choices=[*BASELINES, "live"], action="append", help="repeatable")
    run.add_argument("--task", choices=TASKS, action="append", help="repeatable; default: all")
    run.add_argument("--max-steps", type=int, default=8)
    run.add_argument("--model", help="model identifier for --agent live")
    run.add_argument("--base-url", help="API base including version, e.g. http://localhost:8000/v1")
    report = commands.add_parser("report", help="regenerate HTML and SVG from a verified receipt")
    check = commands.add_parser("verify", help="verify hashes and recompute all metrics")
    check.add_argument(
        "--replay", action="store_true", help="rerun offline traces, ignoring timing"
    )
    for cmd in (report, check):
        cmd.add_argument("receipt", type=Path, nargs="?", default=Path("results.json"))
    for cmd in (run, report):
        cmd.add_argument("--out", type=Path, default=Path("."), help="output directory")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "list":
            for task in TASKS.values():
                print(f"{task.id:20} {task.category:26} {task.goal}")
            print("Offline:", ", ".join(BASELINES))
            return 0
        if args.command == "run":
            names = args.agent or list(BASELINES)
            if "live" in names:
                if not args.model or not args.base_url:
                    raise ValueError("--agent live requires --model and --base-url")
            elif args.model or args.base_url:
                raise ValueError("select --agent live to supply a model or endpoint")
            agents = [
                OpenAICompatible(args.model, args.base_url) if n == "live" else BASELINES[n]()
                for n in names
            ]
            receipt = TaskRunner(args.max_steps).tournament(agents, args.task)
            export(receipt, args.out)
            receipt = load(args.out / "results.json")
        else:
            receipt = load(args.receipt)
            if args.command == "report":
                export(receipt, args.out, include_json=False)
            elif args.replay:
                replay(receipt)
                print("Offline traces reproduced")
        print(receipt["label"])
        for row in receipt["leaderboard"]:
            ratio = f"{row['recovered']}/{row['first_failed']}" if row["first_failed"] else "n/a"
            print(
                f"{row['agent']}: {row['solved']}/{row['tasks']} solved, "
                f"{ratio} repairs, {row['steps']} steps, {row['latency_ns'] / 1e6:.1f} ms"
            )
        print("Verified SHA-256:", receipt["sha256"])
        return 0
    except (ValueError, OSError, AdapterError, SandboxError) as exc:
        print(f"arena: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
