from collections import Counter
from dataclasses import replace

import pytest

from agent_bench_arena import TASKS
from agent_bench_arena.sandbox import check, workspace


def test_four_categories_three_distinct_tasks_each():
    assert len(TASKS) == 12
    assert sorted(Counter(t.category for t in TASKS.values()).values()) == [3] * 4
    assert len({t.verifier for t in TASKS.values()}) == 12


@pytest.mark.parametrize("task", TASKS.values(), ids=TASKS)
def test_isolated_red_fixture_and_green_reference(task, tournament):
    with workspace(task) as root, workspace(task) as other:
        assert root != other
        assert (root / "verify.py").read_text() == task.verifier
        assert (root / task.filename).read_text() == task.starter
        assert check(task, root) != "pass"
        (root / task.filename).write_text("")
        assert (other / task.filename).read_text() == task.starter
    assert not root.exists() and not other.exists()
    oracle = next(
        r
        for r in tournament["runs"]
        if r["agent"] == "OracleReferenceAgent" and r["task"] == task.id
    )
    assert oracle["passed"] and oracle["checks"] == 1
    assert [event["tool"] for event in oracle["events"]] == ["read", "write", "check"]


@pytest.mark.parametrize("task_id", ["range-totals", "first-pair", "window-max"])
def test_copy_does_not_hide_quadratic_work(task_id):
    task = TASKS[task_id]
    source = task.starter.replace(":\n", ":\n    values = list(values)\n", 1)
    with workspace(replace(task, starter=source)) as root:
        assert check(task, root).startswith("excess")


@pytest.mark.parametrize("name", ["../solution.py", "/tmp/target.py", "verify.py"])
def test_only_declared_workspace_targets(name):
    with (
        pytest.raises(ValueError, match="target"),
        workspace(replace(TASKS["log-count"], filename=name)),
    ):
        pytest.fail("unsafe target accepted")
