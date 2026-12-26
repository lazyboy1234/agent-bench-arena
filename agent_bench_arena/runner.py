"""Bounded tool loop and tournament execution."""

from dataclasses import asdict
from time import perf_counter_ns

from . import sandbox
from .baselines import BASELINES
from .catalog import TASKS, Task
from .protocol import Action, AgentAdapter, View
from .receipts import assemble, require, score_run, source_hash, verify, verify_agents


def _valid(action: Action, expected: str) -> bool:
    if action.tool not in (expected, "stop"):
        return False
    if action.tool != "write":
        return action.source is None
    try:
        return isinstance(action.source, str) and len(action.source.encode()) <= sandbox.MAX_SOURCE
    except UnicodeError:
        return False


class TaskRunner:
    def __init__(self, max_steps: int = 8):
        require(type(max_steps) is int and 1 <= max_steps <= 64, "step budget must be 1..64")
        self.max_steps = max_steps

    def run(self, task: Task, agent: AgentAdapter) -> dict:
        start = perf_counter_ns()
        events, feedback = [], []
        with sandbox.workspace(task) as root:
            target = root / task.filename
            source, expected = None, "read"
            for left in range(self.max_steps, 0, -1):
                view = View(
                    task.id,
                    task.goal,
                    task.filename,
                    source,
                    tuple(feedback),
                    left,
                    expected == "check",
                )
                action = agent.act(view)
                tool = action.tool if _valid(action, expected) else "invalid"
                result = None
                if tool == "read":
                    source = target.read_text(encoding="utf8")
                    expected = "write"
                elif tool == "write":
                    source = action.source
                    target.write_text(source, encoding="utf8")
                    expected = "check"
                elif tool == "check":
                    result = sandbox.check(task, root)
                    feedback.append(result)
                    expected = "write"
                events.append(
                    {
                        "tool": tool,
                        "usage": asdict(action.usage),
                        "feedback": result,
                        "source_sha256": source_hash(task.starter if source is None else source),
                    }
                )
                if tool in ("invalid", "stop") or result == "pass":
                    break
        return score_run(agent.name, task.id, events, perf_counter_ns() - start)

    def tournament(self, agents, tasks=None) -> dict:
        agents = list(agents)
        info = [{"name": a.name, "kind": a.kind} for a in agents]
        verify_agents(info)
        ids = list(TASKS if tasks is None else tasks)
        require(
            ids and len(ids) == len(set(ids)) and all(t in TASKS for t in ids),
            "select distinct known tasks",
        )
        runs = [self.run(TASKS[t], agent) for agent in agents for t in ids]
        receipt = assemble(info, ids, self.max_steps, runs)
        verify(receipt)
        return receipt


def replay(receipt: dict):
    verify(receipt)
    require(all(a["kind"] == "offline" for a in receipt["agents"]), "replay is offline only")
    agents = [BASELINES[a["name"]]() for a in receipt["agents"]]
    actual = TaskRunner(receipt["max_steps"]).tournament(agents, receipt["tasks"])
    for old, new in zip(receipt["runs"], actual["runs"], strict=True):
        require(old["events"] == new["events"], f"replay mismatch: {old['agent']}/{old['task']}")
