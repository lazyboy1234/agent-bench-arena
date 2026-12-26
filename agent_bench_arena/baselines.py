"""Transparent, deterministic policies, not simulations of language models."""

from .catalog import code
from .protocol import Action, View

# A one-pass patch cookbook. These edits address common bug patterns but do
# not assume the full edge-case contract. Both heuristic agents start here.
_EDITS = {
    "tail-lines": [("lines[:n]", "lines[-n:]")],
    "csv-column": [
        ("import sys", "import csv, sys"),
        (r'[line.rstrip("\n").split(",") for line in sys.stdin]', "list(csv.reader(sys.stdin))"),
        ("if not column:", "if column is None:"),
    ],
    "log-count": [
        ('row.get("level", "") == argv[0]', 'row.get("level", "").casefold() == argv[0].casefold()')
    ],
    "atomic-add": [
        (
            "    before = state[0]\n    await pause()\n    state[0] = before + delta\n    return state[0]",
            "    async with lock:\n        before = state[0]\n        await pause()\n        state[0] = before + delta\n        return state[0]",
        )
    ],
    "bounded-map": [
        (
            "return await asyncio.gather(*(work(item) for item in items))",
            "return [await work(item) for item in items]",
        )
    ],
    "single-flight": [
        (
            "return await fetch(key)",
            "if key not in pending:\n        pending[key] = asyncio.create_task(fetch(key))\n    return await pending[key]",
        )
    ],
    "user-record": [('"name": name,', '"name": name.strip(),')],
    "active-email": [("TEXT NOT NULL UNIQUE", "TEXT NOT NULL COLLATE NOCASE UNIQUE")],
    "ledger-constraints": [
        (
            "account_id INTEGER, cents INTEGER",
            (
                "account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, "
                "cents INTEGER NOT NULL CHECK(cents > 0)"
            ),
        )
    ],
}

_PAIR = code("""
    def pair(values, target):
        seen = {}
        for j, value in enumerate(values):
            if target - value in seen:
                return [seen[target - value], j]
            seen.setdefault(value, j)
        return None
""")

_PREFIX = code("""
    def totals(values, queries):
        prefix = [0]
        for value in values:
            prefix.append(prefix[-1] + value)
        return [prefix[hi] - prefix[lo] for lo, hi in queries]
""")

_QUEUE = code("""
    from collections import deque

    def maxima(values, width):
        queue, result = deque(), []
        for i, value in enumerate(values):
            while queue and queue[0][0] <= i - width:
                queue.popleft()
            while queue and queue[-1][1] <= value:
                queue.pop()
            queue.append((i, value))
            if i + 1 >= width:
                result.append(queue[0][1])
        return result
""")

_REWRITES = {
    "first-pair": _PAIR.replace("seen.setdefault(value, j)", "seen[value] = j"),
    "range-totals": _PREFIX,
    "window-max": _QUEUE,
}


def first_patch(task_id: str, source: str) -> str:
    if task_id in _REWRITES:
        return _REWRITES[task_id]
    for before, after in _EDITS[task_id]:
        source = source.replace(before, after)
    return source


_TAIL = code("""
    import sys

    def main(argv):
        if argv and (len(argv) != 2 or argv[0] != "--lines"):
            return 2
        try:
            count = int(argv[1]) if argv else 2
        except ValueError:
            return 2
        if count < 0:
            return 2
        if count:
            sys.stdout.writelines(sys.stdin.readlines()[-count:])
        return 0
""")

_BOUNDED = code("""
    import asyncio

    async def map_jobs(items, work, limit):
        slots = asyncio.Semaphore(limit)
        async def guarded(item):
            async with slots:
                return await work(item)
        return await asyncio.gather(*(guarded(item) for item in items))
""")

_EMAIL = code("""
    CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT NOT NULL, deleted_at TEXT);
    CREATE UNIQUE INDEX live_email ON users(email COLLATE NOCASE) WHERE deleted_at IS NULL;
""")

_NORMALIZE = code("""
    def normalize(record):
        if not isinstance(record, dict):
            return None
        uid, name, active = record.get("id"), record.get("name"), record.get("active", True)
        if type(uid) is not int or uid <= 0 or type(active) is not bool:
            return None
        if not isinstance(name, str) or not name.strip():
            return None
        return {"id": uid, "name": name.strip(), "active": active}
""")

# Repairs require the feedback from an actual failed check. There is no
# lifecycle rule for single-flight in this cookbook.
_REPAIRS = {
    ("tail-lines", "ValueError"): _TAIL,
    ("bounded-map", "bound concurrency and preserve order"): _BOUNDED,
    ("user-record", "enforce positive id, boolean active and nonblank name"): _NORMALIZE,
    ("active-email", "allow archived email"): _EMAIL,
    ("first-pair", "earliest duplicate"): _PAIR,
}


def repair(task_id: str, feedback: str, source: str) -> str | None:
    if (task_id, feedback) == ("ledger-constraints", "integer cents only"):
        return source.replace("cents > 0", "typeof(cents) = 'integer' AND cents > 0")
    return _REPAIRS.get((task_id, feedback))


class NaiveSingleShot:
    name = "NaiveSingleShot"
    kind = "offline"

    def patch(self, view: View) -> str | None:
        if not view.feedback:
            return first_patch(view.task_id, view.source)
        return None

    def act(self, view: View) -> Action:
        if view.source is None:
            return Action("read")
        if view.source == "":
            return Action("stop")
        if view.needs_check:
            return Action("check")
        patch = self.patch(view)
        return Action("write", patch) if patch and patch != view.source else Action("stop")


class IterativeRepairAgent(NaiveSingleShot):
    name = "IterativeRepairAgent"

    def patch(self, view: View) -> str | None:
        if not view.feedback:
            return first_patch(view.task_id, view.source)
        return repair(view.task_id, view.feedback[-1], view.source)


class OracleReferenceAgent(NaiveSingleShot):
    name = "OracleReferenceAgent"

    def patch(self, view: View) -> str | None:
        if view.feedback:
            return None
        return _REFERENCES.get(view.task_id) or first_patch(view.task_id, view.source)


_REFERENCES = {
    "tail-lines": _TAIL,
    "bounded-map": _BOUNDED,
    "active-email": _EMAIL,
    "user-record": _NORMALIZE,
    "first-pair": _PAIR,
    "ledger-constraints": code("""
        CREATE TABLE accounts(id INTEGER PRIMARY KEY);
        CREATE TABLE charges(
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            cents INTEGER NOT NULL CHECK(typeof(cents) = 'integer' AND cents > 0)
        );
    """),
    "single-flight": code("""
        import asyncio

        async def get(key, pending, fetch):
            if key not in pending:
                pending[key] = asyncio.create_task(fetch(key))
            task = pending[key]
            try:
                return await asyncio.shield(task)
            finally:
                if task.done() and pending.get(key) is task:
                    del pending[key]
    """),
}

BASELINES = {cls.name: cls for cls in (NaiveSingleShot, IterativeRepairAgent, OracleReferenceAgent)}
