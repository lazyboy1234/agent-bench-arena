import pytest

from agent_bench_arena import TaskRunner
from agent_bench_arena.baselines import BASELINES


@pytest.fixture(scope="session")
def tournament():
    return TaskRunner().tournament([policy() for policy in BASELINES.values()])
