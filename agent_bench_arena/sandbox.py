"""Stage each task in a private directory and bound the child result channel."""

import ctypes
import json
import os
import selectors
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .catalog import Task

MAX_SOURCE = 32_768
MAX_OUTPUT = 65_536
WORKER = Path(__file__).resolve().with_name("_worker.py")
ERRORS = {
    "TypeError",
    "ValueError",
    "IndexError",
    "KeyError",
    "PermissionError",
    "AttributeError",
    "RuntimeError",
    "OperationalError",
    "IntegrityError",
    "NameError",
    "SyntaxError",
    "ImportError",
    "ModuleNotFoundError",
    "MemoryError",
    "ZeroDivisionError",
    "AssertionError",
    "RecursionError",
}
FAILURES = {
    "timeout",
    "memory limit",
    "output limit",
    "execution failed",
    "invalid result shape",
} | ERRORS


class SandboxError(RuntimeError):
    """An infrastructure failure, not a failed solution."""


@contextmanager
def workspace(task: Task):
    if task.filename not in {"solution.py", "schema.sql"}:
        raise ValueError("invalid target")
    with tempfile.TemporaryDirectory(prefix="arena-") as root:
        path = Path(root)
        (path / task.filename).write_text(task.starter, encoding="utf8")
        (path / "verify.py").write_text(task.verifier, encoding="utf8")
        yield path


def _mac_rss(pid: int) -> int:
    # PROC_PIDTASKINFO starts with two uint64 fields: virtual size and resident size.
    buf = (ctypes.c_uint64 * 12)()
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    result = lib.proc_pidinfo(pid, 4, 0, ctypes.byref(buf), ctypes.sizeof(buf))
    return buf[1] if result == ctypes.sizeof(buf) else 0


def _capture(child: subprocess.Popen, timeout: float) -> tuple[bytes, str | None]:
    deadline = time.monotonic() + timeout
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return bytes(data), "timeout"
            if sys.platform == "darwin":
                # RLIMIT_AS is not a reliable cap on macOS. Sample RSS instead.
                remaining = min(0.025, remaining)
                if _mac_rss(child.pid) > 512 << 20:
                    return bytes(data), "memory limit"
            if not selector.select(remaining):
                continue
            block = os.read(child.stdout.fileno(), 8192)
            if not block:
                break
            data.extend(block)
            if len(data) > MAX_OUTPUT:
                return bytes(data), "output limit"
        try:
            child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            return bytes(data), "timeout"
    return bytes(data), None


def check(task: Task, root: Path, timeout: float = 4.0) -> str:
    """Run the verifier and submission in a fresh, locked-down interpreter."""
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", str(WORKER), task.filename],
        cwd=root,
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    ) as child:
        try:
            raw, failure = _capture(child, timeout)
        finally:
            if child.poll() is None:
                child.kill()
    if not raw.startswith(b"READY\n"):
        raise SandboxError("worker failed before lockdown; check OS support and resource limits")
    if failure:
        return failure
    if child.returncode:
        return "execution failed"
    try:
        record = json.loads(raw[6:].decode("ascii"))
        if isinstance(record, dict):
            if set(record) == {"values"}:
                return task.evaluate(record["values"])
            if isinstance(record.get("error"), str) and record["error"] in ERRORS:
                return record["error"]
    except (ValueError, RecursionError, OverflowError):
        pass
    return "execution failed"
