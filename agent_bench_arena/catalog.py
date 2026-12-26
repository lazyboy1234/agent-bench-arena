"""The public task contract. Expected values stay in the scoring process."""

import json
from dataclasses import dataclass
from textwrap import dedent


def code(text: str) -> str:
    return dedent(text).strip() + "\n"


@dataclass(frozen=True)
class Task:
    id: str
    category: str
    goal: str
    starter: str
    verifier: str
    checks: tuple[tuple[str, object], ...]
    filename: str = "solution.py"

    def evaluate(self, actual: object) -> str:
        # Compare JSON types too: True is not the integer 1.
        if not isinstance(actual, list) or len(actual) != len(self.checks):
            return "invalid result shape"
        for (message, expected), value in zip(self.checks, actual):
            if json.dumps(expected, sort_keys=True) != json.dumps(value, sort_keys=True):
                return message
        return "pass"


CLI = "CLI debugging"
ASYNC = "Async coordination"
SCHEMA = "JSON and SQL"
ALGO = "Algorithmic optimization"

# CLI checks call the entry point with real text streams, argv and exit codes.
_CLI = code("""
    import io, sys
    from contextlib import redirect_stdout, redirect_stderr

    def invoke(s, args, data):
        out = io.StringIO()
        previous, sys.stdin = sys.stdin, io.StringIO(data)
        try:
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                try:
                    status = s.main(args)
                except SystemExit as exc:
                    status = exc.code
            return [status or 0, out.getvalue()]
        finally:
            sys.stdin = previous
""")

TAIL = Task(
    "tail-lines",
    CLI,
    "main(argv): print the final N lines from stdin verbatim. Default 2, --lines N accepts "
    "nonnegative integers. Invalid arguments return 2 with empty stdout.",
    code("""
        import sys

        def main(argv):
            n = int(argv[1]) if argv else 2
            lines = sys.stdin.readlines()
            sys.stdout.writelines(lines[:n])
            return 0
    """),
    _CLI
    + code(r"""
        def verify(s):
            text = "a\nb\nc"
            return [invoke(s, [], text), invoke(s, ["--lines", "0"], text),
                    invoke(s, ["--lines", "5"], text), invoke(s, ["--lines", "-1"], text),
                    invoke(s, ["--limit", "1"], text), invoke(s, ["--lines", "bad"], text),
                    invoke(s, ["--lines"], text), invoke(s, ["--lines", "1"], text)]
    """),
    (
        ("take the suffix", [0, "b\nc"]),
        ("zero means no lines", [0, ""]),
        ("preserve newlines", [0, "a\nb\nc"]),
        ("reject negatives", [2, ""]),
        ("reject unknown flags", [2, ""]),
        ("reject nonintegers", [2, ""]),
        ("reject missing counts", [2, ""]),
        ("one line", [0, "c"]),
    ),
)

COLUMN = Task(
    "csv-column",
    CLI,
    "main([name]): print that column from stdin CSV, one value per row. Handle quoted "
    "commas and empty values. Missing header/name returns 2 without output. Rows are rectangular.",
    code(r"""
        import sys

        def main(argv):
            rows = [line.rstrip("\n").split(",") for line in sys.stdin]
            column = rows[0].index(argv[0]) if rows and argv and argv[0] in rows[0] else None
            if not column:
                return 2
            for row in rows[1:]:
                print(row[column])
            return 0
    """),
    _CLI
    + code(r"""
        def verify(s):
            data = 'name,id\n"Kai, Jo",7\n,9\n'
            return [invoke(s, ["id"], data), invoke(s, ["name"], data),
                    invoke(s, ["age"], data), invoke(s, ["name"], ""), invoke(s, [], data)]
    """),
    (
        ("quoted fields shift columns", [0, "7\n9\n"]),
        ("column zero is valid", [0, "Kai, Jo\n\n"]),
        ("unknown header", [2, ""]),
        ("empty input", [2, ""]),
        ("missing name", [2, ""]),
    ),
)

LEVEL = Task(
    "log-count",
    CLI,
    "main([level]): count matching level fields in valid JSON object lines on stdin, "
    "case-insensitively. Skip blank lines and missing fields. Print one integer and return 0.",
    code("""
        import json, sys

        def main(argv):
            rows = (json.loads(line) for line in sys.stdin if line.strip())
            print(sum(row.get("level", "") == argv[0] for row in rows))
            return 0
    """),
    _CLI
    + code(r"""
        def verify(s):
            data = '{"level":"WARN"}\n\n{}\n{"level":"warn"}\n{"level":"info"}'
            return [invoke(s, ["Warn"], data), invoke(s, ["INFO"], data),
                    invoke(s, ["warn"], ""), invoke(s, ["err"], data)]
    """),
    (
        ("normalize case", [0, "2\n"]),
        ("ignore unrelated rows", [0, "1\n"]),
        ("empty stream", [0, "0\n"]),
        ("no matches", [0, "0\n"]),
    ),
)

COUNTER = Task(
    "atomic-add",
    ASYNC,
    "Protect the read, awaited pause() and write with the supplied asyncio.Lock. "
    "Each add must call pause once under lock, return the new total and release on cancellation.",
    code("""
        async def add(state, delta, lock, pause):
            before = state[0]
            await pause()
            state[0] = before + delta
            return state[0]
    """),
    code("""
        import asyncio

        async def verify(s):
            lock, state, held = asyncio.Lock(), [3], []
            async def pause():
                held.append(lock.locked())
                await asyncio.sleep(0)
            totals = await asyncio.gather(*(s.add(state, n, lock, pause) for n in [2, -4, 7]))
            async def cancel():
                raise asyncio.CancelledError()
            try:
                await s.add(state, 1, lock, cancel)
            except asyncio.CancelledError:
                return [totals, held, state[0], lock.locked()]
            return []
    """),
    (
        ("lost update", [5, 1, 8]),
        ("pause must hold lock", [True] * 3),
        ("cancelled write", 8),
        ("leaked lock", False),
    ),
)

POOL = Task(
    "bounded-map",
    ASYNC,
    "map_jobs(items, work, limit) must run up to limit calls concurrently, filling available "
    "slots. Return results in input order. limit is positive. Handle empty input.",
    code("""
        import asyncio

        async def map_jobs(items, work, limit):
            return await asyncio.gather(*(work(item) for item in items))
    """),
    code("""
        import asyncio

        async def verify(s):
            async def measure(items, limit):
                active = peak = 0
                async def work(item):
                    nonlocal active, peak
                    active += 1
                    peak = max(active, peak)
                    for _ in range(item):
                        await asyncio.sleep(0)
                    active -= 1
                    return item * 3
                results = await s.map_jobs(items, work, limit)
                return [results, peak]
            return [await measure([3, 1, 2, 1], 2), await measure([2, 1], 1),
                    await measure([], 3), await measure([1, 2, 3], 5)]
    """),
    (
        ("bound concurrency and preserve order", [[9, 3, 6, 3], 2]),
        ("serial limit", [[6, 3], 1]),
        ("empty batch", [[], 0]),
        ("use available slots", [[3, 6, 9], 3]),
    ),
)

FLIGHT = Task(
    "single-flight",
    ASYNC,
    "get(key, pending, fetch): concurrent requests for a key must share one asyncio task. "
    "Different keys overlap. Remove completed tasks on both success and failure so retries refetch.",
    code("""
        import asyncio

        async def get(key, pending, fetch):
            return await fetch(key)
    """),
    code("""
        import asyncio

        async def verify(s):
            pending, calls = {}, []
            active = peak = 0
            async def fetch(key):
                nonlocal active, peak
                calls.append(key)
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0)
                active -= 1
                if key == "z" and calls.count("z") == 1:
                    raise ValueError()
                return key.upper()
            async def get(key):
                return await s.get(key, pending, fetch)
            values = await asyncio.gather(get("a"), get("b"), get("a"))
            first = [values, sorted(calls), peak]
            await get("a")
            try:
                await get("z")
            except ValueError:
                pass
            else:
                return []
            clean = not pending
            retry = await get("z") if clean else None
            return [first, calls.count("a"), clean, retry]
    """),
    (
        ("coalesce by key", [["A", "B", "A"], ["a", "b"], 2]),
        ("evict successful tasks", 2),
        ("evict failed tasks", True),
        ("allow retries", "Z"),
    ),
)

USER = Task(
    "user-record",
    SCHEMA,
    "normalize(record): accept JSON objects with positive integer id (never boolean), "
    "nonblank string name and optional boolean active defaulting to true. Trim name, "
    "drop extra keys and return None for invalid records.",
    code("""
        def normalize(record):
            if not isinstance(record, dict):
                return None
            uid, name, active = record.get("id"), record.get("name"), record.get("active", True)
            if not isinstance(uid, int) or not isinstance(name, str):
                return None
            return {"id": uid, "name": name, "active": active}
    """),
    code("""
        def verify(s):
            valid = {"id": 1, "name": " Jo ", "extra": 0}
            bad = [{"id": True}, {"id": 0}, {"id": -3}, {"id": "1"}, {"name": " "},
                   {"name": None}, {"active": 1}, {"active": "yes"}]
            return [s.normalize(valid), s.normalize(dict(valid, active=False)),
                    [s.normalize(valid | item) for item in bad],
                    [s.normalize(item) for item in [[], {}, None]]]
    """),
    (
        ("trim and project", {"id": 1, "name": "Jo", "active": True}),
        ("keep false", {"id": 1, "name": "Jo", "active": False}),
        ("enforce positive id, boolean active and nonblank name", [None] * 8),
        ("reject incomplete objects", [None] * 3),
    ),
)

EMAIL = Task(
    "active-email",
    SCHEMA,
    "SQLite: keep users(id INTEGER PRIMARY KEY, email TEXT NOT NULL, deleted_at TEXT). "
    "Only active rows (deleted_at IS NULL) need unique email, ignoring ASCII case.",
    code("""
        CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, deleted_at TEXT);
    """),
    code("""
        import sqlite3

        def verify(sql):
            db = sqlite3.connect(":memory:")
            db.executescript(sql)
            def insert(email, deleted=None):
                try:
                    db.execute("INSERT INTO users(email,deleted_at) VALUES(?,?)", (email,deleted))
                    return True
                except sqlite3.IntegrityError:
                    return False
            results = [insert("a@b"), insert("A@B"), insert("a@b", "old"), insert("A@B","old"),
                       insert(None), insert("b@b")]
            db.execute("UPDATE users SET deleted_at='now' WHERE deleted_at IS NULL")
            results.append(insert("A@B"))
            db.close()
            return results
    """),
    (
        ("first address", True),
        ("fold case", False),
        ("allow archived email", True),
        ("archived duplicates", True),
        ("require email", False),
        ("distinct email", True),
        ("reuse after deletion", True),
    ),
    "schema.sql",
)

LEDGER = Task(
    "ledger-constraints",
    SCHEMA,
    "SQLite: preserve accounts(id) and charges(id,account_id,cents). Require an existing "
    "account, cascade deletes and require positive integer cents (not REAL or NULL).",
    code("""
        CREATE TABLE accounts(id INTEGER PRIMARY KEY);
        CREATE TABLE charges(id INTEGER PRIMARY KEY, account_id INTEGER, cents INTEGER);
    """),
    code("""
        import sqlite3

        def verify(sql):
            db = sqlite3.connect(":memory:")
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(sql)
            db.execute("INSERT INTO accounts VALUES(1)")
            def insert(account, cents):
                try:
                    db.execute("INSERT INTO charges(account_id,cents) VALUES(?,?)", (account,cents))
                    return True
                except sqlite3.IntegrityError:
                    return False
            results = [insert(1, 4), insert(2, 1), insert(None, 1),
                       [insert(1, n) for n in [None, 0, -1, 0.5, "abc"]]]
            db.execute("DELETE FROM accounts WHERE id=1")
            results.append(db.execute("SELECT count(*) FROM charges").fetchone()[0])
            db.close()
            return results
    """),
    (
        ("valid charge", True),
        ("require parent", False),
        ("non-null parent", False),
        ("integer cents only", [False] * 5),
        ("cascade charges", 0),
    ),
    "schema.sql",
)

# Charge element reads (including slices), not CPU seconds. This removes host speed
# from the complexity checks and still allows normal indexing and iteration.
_PROBES = code("""
    class MeteredInt(int):
        # A shallow list copy should not make quadratic sums or max scans free.
        def __new__(cls, value, meter):
            item = super().__new__(cls, value)
            item.meter = meter
            return item

        def __add__(self, other):
            self.meter.ops += 1
            return int(self) + other

        __radd__ = __add__

        def __gt__(self, other):
            self.meter.ops += 1
            return int.__gt__(self, other)

        def __lt__(self, other):
            self.meter.ops += 1
            return int.__lt__(self, other)

        def __le__(self, other):
            self.meter.ops += 1
            return int.__le__(self, other)

        def __ge__(self, other):
            self.meter.ops += 1
            return int.__ge__(self, other)

    class Inputs:
        def __init__(self, items):
            self.items = [MeteredInt(n, self) for n in items]
            self.reads = self.ops = 0

        def within_budget(self, reads):
            return self.reads <= reads*len(self) and self.ops <= 8*len(self)

        def __len__(self):
            return len(self.items)

        def __getitem__(self, key):
            result = self.items[key]
            self.reads += len(result) if isinstance(key, slice) else 1
            return result
""")

PAIR = Task(
    "first-pair",
    ALGO,
    "pair(values, target): return indices [i,j] with i<j and matching sum, earliest j then "
    "earliest i, or None. Use O(n) time, at most 3n reads and 8n additions/order comparisons on the large sequence.",
    code("""
        def pair(values, target):
            for j in range(len(values)):
                for i in range(j):
                    if values[i] + values[j] == target:
                        return [i, j]
            return None
    """),
    _PROBES
    + code("""
        def verify(s):
            values = Inputs(list(range(600)))
            answer = s.pair(values, 1197)
            return [s.pair([2, 2, 3], 5), s.pair([3, -2, 4, -3], 1), s.pair([4], 8),
                    s.pair([3, 3], 6), answer, values.within_budget(3)]
    """),
    (
        ("earliest duplicate", [0, 2]),
        ("earliest end", [0, 1]),
        ("no reuse", None),
        ("equal pair", [0, 1]),
        ("last pair", [598, 599]),
        ("excess pair reads or operations", True),
    ),
)

WINDOW = Task(
    "window-max",
    ALGO,
    "maxima(values, width): return maxima of consecutive full windows, positive width, "
    "empty list when too short. Use O(n) time and at most 6n reads and 8n additions/order comparisons on the large sequence.",
    code("""
        def maxima(values, width):
            return [max(values[i:i+width]) for i in range(len(values)-width+1)]
    """),
    _PROBES
    + code("""
        def verify(s):
            data = [(i*67) % 317 - 20 for i in range(2000)]
            values = Inputs(data)
            answer = s.maxima(values, 128)
            return [s.maxima([5,5,3,2,7], 2), s.maxima([], 3), s.maxima([-5,-3], 1),
                    answer == [max(data[i:i+128]) for i in range(1873)],
                    values.within_budget(6)]
    """),
    (
        ("expire old indices", [5, 5, 3, 7]),
        ("empty windows", []),
        ("negative maxima", [-5, -3]),
        ("complete windows", True),
        ("excess window reads or operations", True),
    ),
)

RANGES = Task(
    "range-totals",
    ALGO,
    "totals(values, queries): sum each valid half-open [lo, hi) range. Return a list. "
    "Use O(n+q) time and at most 2n reads and 8n additions/order comparisons on the large sequence.",
    code("""
        def totals(values, queries):
            return [sum(values[lo:hi]) for lo, hi in queries]
    """),
    _PROBES
    + code("""
        def verify(s):
            values = Inputs(list(range(1000)))
            result = s.totals(values, [(i, i+500) for i in range(501)])
            return [s.totals([-3, 1, 4], [(0,0), (0,3), (1,2)]), s.totals([], [(0,0)]),
                    result == [500*i + 124750 for i in range(501)], values.within_budget(2)]
    """),
    (
        ("half-open ranges", [0, 2, 1]),
        ("empty sequence", [0]),
        ("batch totals", True),
        ("excess range reads or operations", True),
    ),
)

TASKS = {
    t.id: t
    for t in (TAIL, COLUMN, LEVEL, COUNTER, POOL, FLIGHT, USER, EMAIL, LEDGER, PAIR, WINDOW, RANGES)
}
