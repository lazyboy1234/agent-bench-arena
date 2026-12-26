"""Render only verified data. No JavaScript, fonts or styles are fetched."""

import json
import os
from html import escape
from importlib.resources import files
from pathlib import Path
from string import Template
from tempfile import NamedTemporaryFile

from .catalog import TASKS
from .receipts import verify


def outcome(run: dict) -> str:
    if run["recovered"]:
        return "recovered"
    if run["passed"]:
        return "first check"
    return "unsolved"


def leaderboard(receipt: dict) -> str:
    verify(receipt)
    title = receipt["label"]
    table = receipt["leaderboard"]
    height = 174 + len(table) * 72
    colors = {"first check": "#08775d", "recovered": "#4764cc", "unsolved": "#d9dfe6"}
    result = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1040 {height}" '
            f'width="1040" height="{height}" role="img" aria-labelledby="title desc">'
        ),
        f'<title id="title">Agent Bench Arena: {title}</title>',
        '<desc id="desc">One tile per task. Green passed on the first check, blue passed on '
        "retry, gray did not pass. "
        + " ".join(f"{escape(r['agent'])} solved {r['solved']} of {r['tasks']}." for r in table)
        + "</desc>",
        f'<rect width="1040" height="{height}" rx="16" fill="#f7f9fb"/>',
        '<g font-family="Helvetica,Arial,sans-serif" fill="#152837">',
    ]

    def text(x, y, value, size=16, weight=400, color="#152837", anchor="start"):
        result.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{anchor}">{escape(str(value))}</text>'
        )

    text(32, 43, "Agent Bench Arena", 26, 700)
    text(32, 69, title, 17, 400, "#455770")
    for x, (name, color) in zip((570, 721, 868), colors.items()):
        result.append(f'<rect x="{x}" y="43" width="15" height="15" rx="3" fill="{color}"/>')
        text(x + 23, 56, name.capitalize(), 16)
    for x, heading in (
        (32, "AGENT"),
        (310, "TASK OUTCOMES"),
        (769, "SOLVED"),
        (868, "REPAIRS"),
        (970, "STEPS"),
    ):
        text(x, 112, heading, 13, 700, "#526477", "start" if x < 700 else "middle")
    runs = {(r["agent"], r["task"]): r for r in receipt["runs"]}
    for n, row in enumerate(table):
        y = 128 + n * 72
        result.append(f'<path d="M32 {y}H1008" stroke="#d9dfe6"/>')
        name = row["agent"]
        text(32, y + 42, name if len(name) <= 23 else name[:20] + "...", 18, 600)
        pitch = 408 / len(receipt["tasks"])
        for i, task in enumerate(receipt["tasks"]):
            status = outcome(runs[name, task])
            result.append(
                f'<rect x="{310 + i * pitch:.2f}" y="{y + 21}" width="{pitch - 5:.2f}" '
                f'height="30" rx="4" fill="{colors[status]}"><title>'
                f"{escape(name)} / {task}: {status}</title></rect>"
            )
        text(769, y + 42, f"{row['solved']}/{row['tasks']}", 20, 700, anchor="middle")
        ratio = f"{row['recovered']}/{row['first_failed']}" if row["first_failed"] else "n/a"
        text(868, y + 42, ratio, 18, anchor="middle")
        text(970, y + 42, row["steps"], 18, anchor="middle")
    text(32, height - 17, "Repairs = recovered tasks / failed first checks", 14, 400, "#526477")
    text(
        1008,
        height - 17,
        "Suite SHA-256  " + receipt["suite_sha256"][:16],
        14,
        400,
        "#526477",
        "end",
    )
    return "\n".join(result + ["</g></svg>\n"])


def _number(value):
    return "n/a" if value is None else f"{value:,.1f}" if isinstance(value, float) else f"{value:,}"


def _tokens(record):
    counts = record["usage"]
    return " / ".join(_number(counts[k]) for k in ("input", "cached", "output"))


def html_report(receipt: dict, svg: str) -> str:
    verify(receipt)
    table, compact, cards = [], [], []
    kinds = {a["name"]: a["kind"] for a in receipt["agents"]}
    for row in receipt["leaderboard"]:
        name = escape(row["agent"])
        tiles = "".join(
            f'<i data-type="{outcome(r)}" title="{r["task"]}: {outcome(r)}"></i>'
            for r in receipt["runs"]
            if r["agent"] == row["agent"]
        )
        compact.append(
            f"<article><strong>{name}</strong><b>{row['solved']}/{row['tasks']}</b>"
            f'<div class="tiles">{tiles}</div>'
            f"<small>{kinds[name]} · {row['recovered']} recovered · {row['steps']} steps · "
            f"{row['latency_ns'] / 1e6:,.1f} ms</small>"
            f"<small>{_tokens(row)} tokens · {_number(row['tokens_per_solve'])} per solve</small>"
            "</article>"
        )
        table.append(
            f'<tr><th scope="row">{name} <small>{kinds[name]}</small></th>'
            f"<td>{row['pass_rate']:.1%}</td><td>{row['steps']}</td>"
            f"<td>{row['latency_ns'] / 1e6:,.1f}</td><td>{_tokens(row)}</td>"
            f"<td>{_number(row['tokens_per_solve'])}</td></tr>"
        )
    for run in receipt["runs"]:
        task = TASKS[run["task"]]
        name, status = escape(run["agent"]), outcome(run)
        steps = "".join(
            f"<li><b>{e['tool']}</b> {escape(e['feedback'] or '')}"
            f"<small>{_tokens(e)} tokens · source {e['source_sha256'][:12]}</small></li>"
            for e in run["events"]
        )
        cards.append(
            f'<details data-agent="{name}" data-status="{status}" data-category="{task.category}" '
            f'data-time="{run["latency_ns"]}"><summary><strong>{task.id}</strong>'
            f'<span>{name}</span><span class="status">{status}</span>'
            f"<span>{run['steps']} steps · {run['latency_ns'] / 1e6:,.1f} ms</span></summary>"
            f"<div><p>{escape(task.goal)}</p><ol>{steps}</ol>"
            f"<small>Run SHA-256: {run['sha256']}</small></div></details>"
        )

    def options(names):
        return "".join(f"<option>{escape(name)}</option>" for name in sorted(set(names)))

    template = files("agent_bench_arena").joinpath("report.html").read_text(encoding="utf8")
    return Template(template).substitute(
        {
            "label": receipt["label"],
            "digest": receipt["sha256"],
            "chart": svg,
            "table": "".join(table),
            "compact": "".join(compact),
            "cards": "".join(cards),
            "agents": options(kinds),
            "categories": options(TASKS[t].category for t in receipt["tasks"]),
        }
    )


def _write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def export(receipt: dict, directory: Path, *, include_json=True):
    svg = leaderboard(receipt)
    html = html_report(receipt, svg)
    if include_json:
        _write(directory / "results.json", json.dumps(receipt, indent=2, allow_nan=False) + "\n")
    _write(directory / "assets" / "leaderboard.svg", svg)
    _write(directory / "report.html", html)
