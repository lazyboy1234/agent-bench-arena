import json
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from agent_bench_arena.__main__ import main
from agent_bench_arena.receipts import load
from agent_bench_arena.reports import export


def test_module_command_lists_catalog():
    proc = subprocess.run(
        [sys.executable, "-m", "agent_bench_arena", "list"],
        text=True,
        capture_output=True,
        check=True,
    )
    assert "single-flight" in proc.stdout and "ledger-constraints" in proc.stdout
    assert "NaiveSingleShot" in proc.stdout


def test_cli_round_trip(tmp_path, capsys):
    out = tmp_path / "run"
    assert (
        main(["run", "--agent", "IterativeRepairAgent", "--task", "tail-lines", "--out", str(out)])
        == 0
    )
    path = out / "results.json"
    receipt = load(path)
    assert receipt["leaderboard"][0]["recovered"] == 1
    assert main(["verify", str(path), "--replay"]) == 0
    assert receipt["sha256"] in capsys.readouterr().out
    dest = tmp_path / "other"
    assert main(["report", str(path), "--out", str(dest)]) == 0
    for name in ("report.html", "assets/leaderboard.svg"):
        assert (dest / name).read_bytes() == (out / name).read_bytes()
    assert not (dest / "results.json").exists()


def test_standalone_reports(tmp_path, tournament):
    export(tournament, tmp_path)
    root = ET.parse(tmp_path / "assets/leaderboard.svg").getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    html = (tmp_path / "report.html").read_text(encoding="utf8")
    assert html.count("<details ") == 36
    assert html.count("<option>recovered</option>") == 1
    assert "<svg " in html and 'addEventListener("change"' in html
    assert "Deterministic offline baselines" in html
    assert "script src=" not in html and "<link" not in html
    assert tournament["sha256"] in html


@pytest.mark.parametrize("command", ["report", "verify"])
def test_cli_rejects_tampered_receipt(tmp_path, tournament, command, capsys):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({**tournament, "sha256": "0" * 64}))
    args = [command, str(path)]
    if command == "report":
        args.extend(["--out", str(tmp_path)])
    assert main(args) == 1
    assert "mismatch" in capsys.readouterr().err
    assert not (tmp_path / "report.html").exists()


def test_live_requires_explicit_endpoint_and_model(capsys):
    assert main(["run", "--agent", "live"]) == 1
    assert "requires" in capsys.readouterr().err
