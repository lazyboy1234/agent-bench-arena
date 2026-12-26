import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from agent_bench_arena import replay, verify
from agent_bench_arena.receipts import assemble, load, score_run, seal
from agent_bench_arena.reports import leaderboard

ROOT = Path(__file__).resolve().parents[1]


def test_sample_is_complete_and_matches_chart():
    receipt = load(ROOT / "examples/sample-tournament.json")
    assert len(receipt["tasks"]) == 12 and len(receipt["agents"]) == 3
    assert all(a["kind"] == "offline" for a in receipt["agents"])
    assert leaderboard(receipt) in (ROOT / "examples/report.html").read_text(encoding="utf8")
    replay(receipt)


def test_independent_digest_calculation(tournament):
    for item in [tournament, *tournament["runs"]]:
        raw = {k: v for k, v in item.items() if k != "sha256"}
        canonical = json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()
        assert hashlib.sha256(canonical).hexdigest() == item["sha256"]


@pytest.mark.parametrize(
    "field", ["steps", "first_failed", "recovered", "checks", "passed", "latency_ns"]
)
def test_changed_run_detected_even_if_envelope_resealed(tournament, field):
    bad = deepcopy(tournament)
    bad["runs"][0][field] = -1
    del bad["sha256"]
    with pytest.raises(ValueError):
        verify(seal(bad))


def test_reject_resealed_bad_totals(tournament):
    bad = deepcopy(tournament)
    bad["leaderboard"][0]["solved"] = 10
    del bad["sha256"]
    with pytest.raises(ValueError):
        verify(seal(bad))


def test_reject_missing_pair(tournament):
    bad = deepcopy(tournament)
    bad["runs"].pop()
    with pytest.raises(ValueError, match="matrix"):
        verify(bad)


def test_replay_catches_forged_but_consistent_patch_hash(tournament):
    run = deepcopy(tournament["runs"][0])
    for event in run["events"][1:]:
        event["source_sha256"] = "a" * 64
    row = score_run(run["agent"], run["task"], run["events"], 0)
    receipt = assemble(tournament["agents"][:1], [run["task"]], 8, [row])
    verify(receipt)
    with pytest.raises(ValueError, match="replay mismatch"):
        replay(receipt)


def test_reject_duplicate_keys(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"schema":"a","schema":"b"}')
    with pytest.raises(ValueError, match="duplicate"):
        load(path)
