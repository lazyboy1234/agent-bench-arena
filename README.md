# Agent Bench Arena

How often does a coding agent recover after its first patch fails?

Run 12 small engineering tasks from a terminal. Compare the first check with the final result, then open any run to inspect the source hashes, feedback, token counts and wall time. Python 3.11+, standard library at runtime, no keys for the offline tournament.

![Deterministic offline baselines: reference 12 of 12, iterative 11 of 12, one-shot 5 of 12](assets/leaderboard.svg)

## Run it

From the repository root on Linux (x86-64 or AArch64 with seccomp) or macOS with Seatbelt:

```sh
python3 -m agent_bench_arena list
python3 -m agent_bench_arena run --out runs/local
python3 -m agent_bench_arena verify runs/local/results.json --replay
python3 -m agent_bench_arena report runs/local/results.json --out runs/rebuilt
```

Open `runs/local/report.html` in a browser. Filter by agent, category or outcome, sort slowest first and expand a task for its tool history. The HTML and `assets/leaderboard.svg` are standalone. The `report` command checks the receipt before rebuilding both; it never calls an agent. Use a fresh `--out` directory to preserve earlier outputs.

To focus on the two concurrency bugs that defeated the first patch:

```sh
python3 -m agent_bench_arena run --agent IterativeRepairAgent \
  --task bounded-map --task single-flight --max-steps 8 --out runs/async
```

## What the offline run found

[Verified sample receipt](examples/sample-tournament.json) · [Downloadable HTML report](examples/report.html)

| Deterministic policy | First check passed | Solved | Recovered / first failures | Steps | Total wall time |
|---|---:|---:|---:|---:|---:|
| OracleReferenceAgent | 12 | 12/12 | n/a | 36 | 497.9 ms |
| IterativeRepairAgent | 5 | 11/12 | 6/7 | 49 | 875.2 ms |
| NaiveSingleShot | 5 | 5/12 | 0/7 | 43 | 520.9 ms |

These are task-specific programs, **not model scores**. All three use zero model tokens. The one-shot policy applies a single pattern-based or algorithmic edit. The iterative policy starts with the same patch, then looks up a repair using actual verifier feedback. The reference policy has access to known solutions and serves as a positive control.

For example, running every job serially fixes an unbounded fan-out but wastes available slots. The bounded-map check catches that and the iterative policy switches to a semaphore. It still misses single-flight: sharing an in-flight task works, but failing to evict completed tasks leaves stale data. The suite is public and small. These results measure the harness and these policies, not general coding ability.

## What gets tested

Each agent/task pair starts in its own temporary directory with a real `solution.py` or `schema.sql` and a task-specific `verify.py`. The scorer compares observed JSON values against expectations held outside the worker. All unmodified starters fail.

| Category | Tasks | Checks |
|---|---|---|
| CLI debugging | `tail-lines`, `csv-column`, `log-count` | Argument handling, stdin, exact stdout, exit codes, quoting and case |
| Async coordination | `atomic-add`, `bounded-map`, `single-flight` | Lost updates, cancellation, peak concurrency, result order, duplicate requests and retries |
| JSON and SQL | `user-record`, `active-email`, `ledger-constraints` | Strict JSON types, partial uniqueness, foreign keys, integer constraints and cascades in SQLite |
| Algorithmic optimization | `first-pair`, `window-max`, `range-totals` | Edge cases, tie-breaking and bounded work on larger inputs |

Async checks yield at explicit points rather than racing sleeps against a stopwatch. Algorithm checks meter sequence reads, slice lengths and selected integer operations, including after shallow copies. These probes catch common quadratic implementations; they do not prove asymptotic complexity.

## Scoring and evidence

* **Steps:** one action per step. Read once, write the entire target, check it, then repeat write/check after failure. Stop, invalid actions and budget exhaustion end a run. Only a passing check earns a solve. The default cap is eight steps.
* **Recovery:** tasks that failed the first check and later passed, divided by all tasks that failed the first check. No first failures means `null`, not 100%. An unchecked attempt counts as unsolved but is not a first-check failure.
* **Efficiency:** (all input + all output tokens) / tasks solved, including tokens spent on misses. Cached input is a subset of input, never added twice. Missing provider counts remain `null`; no solves means no per-solve figure.
* **Latency:** monotonic wall time in nanoseconds per run, including workspace setup, agent calls, worker startup, checks and cleanup. Totals sum sequential runs. Timings vary by machine and load. Ranking uses solves descending, then steps ascending, then agent name.
* **Integrity:** SHA-256 covers the task definitions and each run. The outer digest covers the whole receipt except its own digest field. Objects use sorted, compact, ASCII-escaped JSON; source hashes use UTF-8 bytes. Verification rechecks the complete matrix, tool order, usage, scores and hashes. These are checksums, not signatures.

`verify --replay` additionally reruns the offline policies and compares all tool events, source hashes and check feedback, ignoring elapsed time. A fresh run can have identical decisions but a different receipt hash. Live calls are never replayed. Receipts store source fingerprints, not patch text, prompts, credentials or raw model output.

## Try a live model

The live adapter uses an OpenAI-compatible Chat Completions endpoint. Set `ARENA_BASE_URL` to the API base **including** its version path and `ARENA_MODEL` to the provider's model ID. Set `OPENAI_API_KEY` in the environment if authentication is required. Leave it unset for a local server that needs no credentials.

```sh
python3 -m agent_bench_arena run --agent live \
  --base-url "$ARENA_BASE_URL" --model "$ARENA_MODEL" \
  --task log-count --max-steps 5 --out runs/live
```

The adapter appends `/chat/completions`, accepts HTTPS or HTTP loopback, and refuses redirects. Each step sends the task contract, current file when read, prior check feedback and remaining budget to the chosen provider. Use a trusted endpoint: it receives the configured bearer token. Each step is one request and may cost money. Omit `--task` for the full suite; repeat `--agent` to include offline controls. Model output must be a single JSON tool action, not fenced code. Malformed actions count as failed attempts. Transport errors abort the tournament rather than becoming task misses.

### Write an adapter

Implement the [AgentAdapter protocol](agent_bench_arena/protocol.py). A trusted controller receives a `View`, not the verifier or a filesystem path. Here is a minimal diagnostic that submits the unchanged starter:

```python
from agent_bench_arena import Action, TaskRunner, View

class NoChange:
    name, kind = "NoChange", "custom"

    def act(self, view: View) -> Action:
        if view.source is None:
            return Action("read")
        if view.needs_check:
            return Action("check")
        if view.feedback:
            return Action("stop")
        return Action("write", view.source)

print(TaskRunner().tournament([NoChange()], ["log-count"])["leaderboard"])
```

Pass `usage=Usage(input_count, cached_count, output_count)` on each action for a metered controller. Import `Usage` from the package. A controller making no model calls can use the default zero counts.

## Execution boundary

Each check uses a new isolated Python interpreter with an empty inherited environment, closed extra descriptors and a bounded result pipe. The worker reads the two files, preloads standard modules, initializes its event loop and applies a deny-by-default OS policy **before compiling the submission**. Linux uses a syscall allowlist; macOS uses a Seatbelt profile. Unsupported platforms and setup failures abort instead of running unsandboxed.

The caps are 32 KiB per submitted file, 64 KiB of worker output, two CPU seconds and four wall seconds per check. Linux limits virtual address space to 512 MiB. macOS samples resident memory at a 512 MiB threshold, not a hard allocation limit. No shell, network or filesystem tool is offered. The worker runs Python and in-memory SQLite only.

This is a local benchmark, not a hostile multi-tenant execution service. Candidate code and the exercise driver share an interpreter. Public checks can be gamed, and custom adapters execute in the parent process. Run untrusted evaluations in a disposable, unprivileged VM without secrets. The offline tools do not require a network connection.

## Develop

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
python -m agent_bench_arena verify examples/sample-tournament.json --replay
```

The tests include all twelve broken starters, the full tournament, sandbox denial probes, scoring and tamper cases, CLI round trips and a loopback HTTP fixture. No real model account is required.

[MIT](LICENSE) · Cody Wong (lazyboy1234)
