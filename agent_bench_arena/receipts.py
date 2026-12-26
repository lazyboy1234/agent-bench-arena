"""Canonical receipts. Reconstruct derived fields and reject inconsistent traces."""

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path

from .baselines import BASELINES
from .catalog import TASKS
from .protocol import Usage
from .sandbox import FAILURES

SCHEMA = "agent-bench-arena/v1"


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def source_hash(source: str) -> str:
    return hashlib.sha256(source.encode("utf8")).hexdigest()


def seal(body: dict) -> dict:
    return {**body, "sha256": digest(body)}


def _usage(rows: list[dict]) -> dict:
    result = {}
    for key in ("input", "cached", "output"):
        counts = [row["usage"][key] for row in rows]
        result[key] = None if None in counts else sum(counts)
    return result


def score_run(agent: str, task: str, events: list[dict], latency_ns: int) -> dict:
    checks = [e["feedback"] for e in events if e["tool"] == "check"]
    passed = bool(checks and checks[-1] == "pass")
    first_failed = bool(checks and checks[0] != "pass")
    return seal(
        {
            "agent": agent,
            "task": task,
            "events": events,
            "latency_ns": latency_ns,
            "steps": len(events),
            "checks": len(checks),
            "passed": passed,
            "first_failed": first_failed,
            "recovered": first_failed and passed,
            "usage": _usage(events),
        }
    )


def summarize(runs: list[dict]) -> dict:
    solved = sum(r["passed"] for r in runs)
    failures = sum(r["first_failed"] for r in runs)
    recovered = sum(r["recovered"] for r in runs)
    counts = _usage(runs)
    total = None
    if counts["input"] is not None and counts["output"] is not None:
        total = counts["input"] + counts["output"]
    return {
        "agent": runs[0]["agent"],
        "tasks": len(runs),
        "solved": solved,
        "pass_rate": solved / len(runs),
        "first_failed": failures,
        "recovered": recovered,
        "recovery_rate": recovered / failures if failures else None,
        "steps": sum(r["steps"] for r in runs),
        "usage": counts,
        "tokens_per_solve": total / solved if total is not None and solved else None,
        "latency_ns": sum(r["latency_ns"] for r in runs),
    }


def run_label(agents: list[dict]) -> str:
    kinds = {a["kind"] for a in agents}
    if kinds == {"offline"}:
        return "Deterministic offline baselines"
    if kinds == {"live"}:
        return "Live adapter runs"
    return "Mixed or custom adapter runs"


def assemble(agents: list[dict], tasks: list[str], max_steps: int, runs: list[dict]) -> dict:
    table = [summarize([r for r in runs if r["agent"] == a["name"]]) for a in agents]
    table.sort(key=lambda row: (-row["solved"], row["steps"], row["agent"]))
    return seal(
        {
            "schema": SCHEMA,
            "label": run_label(agents),
            "suite_sha256": digest([asdict(TASKS[t]) for t in tasks]),
            "agents": agents,
            "tasks": tasks,
            "max_steps": max_steps,
            "runs": runs,
            "leaderboard": table,
        }
    )


def require(condition, message="malformed receipt"):
    if not condition:
        raise ValueError(message)


def verify_agents(agents: list[dict]):
    require(type(agents) is list and 1 <= len(agents) <= 100)
    for a in agents:
        require(isinstance(a, dict) and set(a) == {"name", "kind"})
        name, kind = a["name"], a["kind"]
        require(
            isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:+@-]{0,100}", name)
        )
        require(kind in ("offline", "live", "custom"))
        require((name in BASELINES) == (kind == "offline"), "reserved baseline identity")
        require(name.startswith("live:") == (kind == "live"), "invalid live identity")
    require(len(agents) == len({a["name"] for a in agents}), "duplicate agents")


def _verify_run(run, agent, task, limit):
    events = run["events"]
    require(type(events) is list and 1 <= len(events) <= limit)
    require(type(run["latency_ns"]) is int and 0 <= run["latency_ns"] < 2**63)
    source = source_hash(task.starter)
    expected = "read"
    finished = False
    for event in events:
        require(not finished and type(event) is dict, "event after termination")
        tool = event["tool"]
        require(tool in (expected, "stop", "invalid"), "invalid tool order")
        require(set(event) == {"tool", "source_sha256", "usage", "feedback"})
        require(set(event["usage"]) == {"input", "cached", "output"})
        tokens = Usage(**event["usage"])
        if agent["kind"] == "offline":
            require(tokens == Usage(), "offline usage must be zero")
        if tool == "write":
            source = event["source_sha256"]
            require(re.fullmatch("[0-9a-f]{64}", source))
        require(event["source_sha256"] == source)
        if tool == "check":
            allowed = {"pass", *(message for message, _ in task.checks)} | FAILURES
            require(event["feedback"] in allowed, "invalid check result")
        else:
            require(event["feedback"] is None)
        finished = tool in ("stop", "invalid") or event["feedback"] == "pass"
        expected = "check" if tool == "write" else "write"
    require(finished or len(events) == limit, "truncated trace")
    actual = score_run(agent["name"], task.id, events, run["latency_ns"])
    require(canonical(run) == canonical(actual), "run digest or metrics mismatch")


def verify(receipt: dict) -> None:
    """Validate the matrix, tool history, usage, scores, suite and both digest layers."""
    try:
        agents, tasks, limit = receipt["agents"], receipt["tasks"], receipt["max_steps"]
        verify_agents(agents)
        require(type(tasks) is list and 0 < len(tasks) == len(set(tasks)) <= len(TASKS))
        require(type(limit) is int and 1 <= limit <= 64)
        runs = receipt["runs"]
        require(type(runs) is list and len(runs) == len(agents) * len(tasks), "incomplete matrix")
        for i, run in enumerate(runs):
            a, t = divmod(i, len(tasks))
            _verify_run(run, agents[a], TASKS[tasks[t]], limit)
        expected = assemble(agents, tasks, limit, runs)
        require(
            canonical(receipt) == canonical(expected), "receipt digest, suite or scores mismatch"
        )
    except (KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        raise ValueError("malformed receipt") from None


def _unique(items):
    require(len(items) == len(dict(items)), "duplicate JSON field")
    return dict(items)


def load(path: Path) -> dict:
    with path.open("rb") as file:
        data = file.read(32 * 1024**2 + 1)
    require(len(data) <= 32 * 1024**2, "receipt too large")
    try:
        receipt = json.loads(data, object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError("excessive JSON depth") from None
    verify(receipt)
    return receipt
