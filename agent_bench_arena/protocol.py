"""Agent-facing tools: no workspace paths, arbitrary commands or verifier access."""

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Usage:
    # Input includes cached tokens. None means the provider did not report the field.
    input: int | None = 0
    cached: int | None = 0
    output: int | None = 0

    def __post_init__(self):
        for n in (self.input, self.cached, self.output):
            if n is not None and (type(n) is not int or not 0 <= n <= 10**12):
                raise ValueError("invalid usage")
        if self.cached is not None and (self.input is None or self.cached > self.input):
            raise ValueError("cached tokens must be part of input")


@dataclass(frozen=True)
class View:
    task_id: str
    goal: str
    filename: str
    source: str | None
    feedback: tuple[str, ...]
    steps_left: int
    needs_check: bool


@dataclass(frozen=True)
class Action:
    tool: Literal["read", "write", "check", "stop", "invalid"]
    source: str | None = None
    usage: Usage = Usage()


class AgentAdapter(Protocol):
    """Trusted in-process controller. Keep state per task, or derive it from the view."""

    name: str
    kind: Literal["offline", "live", "custom"]

    def act(self, view: View) -> Action: ...
