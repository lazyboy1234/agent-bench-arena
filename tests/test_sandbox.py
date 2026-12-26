from dataclasses import replace

import pytest

from agent_bench_arena import TASKS, sandbox


def run_probe(source, timeout=4):
    task = replace(
        TASKS["log-count"],
        starter=source,
        verifier="def verify(s): return [s.value]",
        checks=(("unexpected result", True),),
    )
    with sandbox.workspace(task) as root:
        return sandbox.check(task, root, timeout)


def test_environment_is_not_inherited(monkeypatch):
    monkeypatch.setenv("ARENA_TEST_MARKER", "present")
    assert run_probe("import os\nvalue = 'ARENA_TEST_MARKER' not in os.environ") == "pass"


def test_cannot_read_host_or_write_outside(tmp_path):
    marker = tmp_path / "marker"
    marker.write_text("unchanged")
    for mode in ("r", "w"):
        assert run_probe(f"open({str(marker)!r}, {mode!r})") == "PermissionError"
    assert marker.read_text() == "unchanged"


def test_cannot_overwrite_verifier():
    assert run_probe("open('verify.py', 'w')") == "PermissionError"


def test_network_unavailable():
    assert run_probe("import socket\nsocket.socket().bind(('127.0.0.1',0))") == "PermissionError"


def test_exec_unavailable():
    assert (
        run_probe("import sys, os\nos.execv(sys.executable, [sys.executable, '-V'])")
        == "PermissionError"
    )


def test_output_is_bounded():
    assert run_probe("import os\nfor _ in range(200): os.write(1,b'x'*4096)") == "output limit"


def test_timeout_terminates_worker():
    assert run_probe("while True: pass", timeout=0.75) == "timeout"


def test_failure_before_lockdown_is_not_a_task_miss(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "WORKER", tmp_path / "absent.py")
    with pytest.raises(sandbox.SandboxError):
        run_probe("value=True")


def test_json_bool_is_not_a_number():
    assert run_probe("value=1") == "unexpected result"


def test_error_text_is_private():
    assert run_probe("raise RuntimeError('candidate input')") == "RuntimeError"
