import pytest

from agent_bench_arena import TASKS, Action, IterativeRepairAgent, TaskRunner, Usage
from agent_bench_arena.baselines import first_patch


class Scripted:
    name, kind = "scripted", "custom"

    def __init__(self, *actions):
        self.actions = iter(actions)
        self.views = []

    def act(self, view):
        self.views.append(view)
        return next(self.actions)


def test_expected_offline_leaderboard(tournament):
    assert len(tournament["runs"]) == 36
    assert [
        (r["agent"], r["solved"], r["steps"], r["first_failed"], r["recovered"])
        for r in tournament["leaderboard"]
    ] == [
        ("OracleReferenceAgent", 12, 36, 0, 0),
        ("IterativeRepairAgent", 11, 49, 7, 6),
        ("NaiveSingleShot", 5, 43, 7, 0),
    ]
    top, middle, last = tournament["leaderboard"]
    assert top["recovery_rate"] is None
    assert middle["recovery_rate"] == pytest.approx(6 / 7)
    assert middle["pass_rate"] == pytest.approx(11 / 12)
    assert last["recovery_rate"] == 0
    assert all(r["latency_ns"] > 0 for r in tournament["runs"])


def test_multistep_failure_repair_and_cached_accounting():
    task = TASKS["log-count"]
    usage = Usage(20, 12, 7)
    agent = Scripted(
        Action("read", usage=usage),
        Action("write", task.starter, usage),
        Action("check", usage=usage),
        Action("write", "not valid!", usage),
        Action("check", usage=usage),
        Action("write", first_patch(task.id, task.starter), usage),
        Action("check", usage=usage),
    )
    result = TaskRunner().tournament([agent], [task.id])
    row = result["leaderboard"][0]
    assert row["recovery_rate"] == 1 and row["recovered"] == 1
    assert row["usage"] == {"input": 140, "cached": 84, "output": 49}
    assert row["tokens_per_solve"] == 189
    assert row["steps"] == 7 and result["runs"][0]["checks"] == 3
    assert agent.views[0].source is None and agent.views[1].source == task.starter
    assert agent.views[-1].feedback == ("normalize case", "SyntaxError")
    assert agent.views[-1].steps_left == 2


def test_budget_no_free_check_or_recovery():
    receipt = TaskRunner(2).tournament([IterativeRepairAgent()], ["log-count"])
    row = receipt["leaderboard"][0]
    assert not row["solved"] and row["first_failed"] == 0
    assert row["tokens_per_solve"] is None
    assert row["recovery_rate"] is None


def test_unknown_usage_propagates():
    agent = Scripted(Action("stop", usage=Usage(None, None, None)))
    row = TaskRunner().tournament([agent], ["bounded-map"])["leaderboard"][0]
    assert row["usage"]["input"] is None and row["usage"]["output"] is None


@pytest.mark.parametrize("action", [Action("write", "x"), Action("check"), Action("read", "x")])
def test_invalid_first_step_terminates(action):
    run = TaskRunner().run(TASKS["user-record"], Scripted(action))
    assert not run["passed"] and run["events"][0]["tool"] == "invalid"


def test_source_budget_in_bytes():
    run = TaskRunner().run(
        TASKS["user-record"], Scripted(Action("read"), Action("write", "é" * 16385))
    )
    assert run["events"][-1]["tool"] == "invalid"


@pytest.mark.parametrize("limit", [0, -1, 65, True])
def test_bad_step_limit(limit):
    with pytest.raises(ValueError):
        TaskRunner(limit)


@pytest.mark.parametrize("counts", [(1, 2, 0), (-1, 0, 1), (None, 0, 0), (1, 0, True)])
def test_bad_tokens(counts):
    with pytest.raises(ValueError):
        Usage(*counts)


def test_duplicates_rejected_before_work():
    with pytest.raises(ValueError):
        TaskRunner().tournament([Scripted(), Scripted()])
    with pytest.raises(ValueError):
        TaskRunner().tournament([Scripted()], ["log-count"] * 2)
