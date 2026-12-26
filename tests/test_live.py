import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock

import pytest

from agent_bench_arena import OpenAICompatible, TaskRunner, Usage, View, replay
from agent_bench_arena.baselines import first_patch
from agent_bench_arena.live import AdapterError

VIEW = View("log-count", "count", "solution.py", None, (), 8, False)


def response(text, usage=None):
    return json.dumps({"choices": [{"message": {"content": text}}], "usage": usage}).encode()


def test_loopback_chat_completions(monkeypatch):
    requests = []
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("OPENAI_API_KEY", "local-test-marker")

    class Local(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            view = json.loads(data["messages"][1]["content"])
            requests.append((self.path, self.headers["Authorization"], data["model"]))
            if view["source"] is None:
                action = {"tool": "read"}
            elif view["needs_check"]:
                action = {"tool": "check"}
            else:
                action = {"tool": "write", "source": first_patch("log-count", view["source"])}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                response(
                    json.dumps(action),
                    {
                        "prompt_tokens": 15,
                        "completion_tokens": 4,
                        "prompt_tokens_details": {"cached_tokens": 6},
                    },
                )
            )

    with HTTPServer(("127.0.0.1", 0), Local) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            agent = OpenAICompatible("fixture", f"http://127.0.0.1:{server.server_port}/v1/")
            receipt = TaskRunner().tournament([agent], ["log-count"])
        finally:
            server.shutdown()
            thread.join()
    assert requests == [("/v1/chat/completions", "Bearer local-test-marker", "fixture")] * 3
    row = receipt["leaderboard"][0]
    assert row["solved"] == 1 and row["tokens_per_solve"] == 57
    assert row["usage"] == {"input": 45, "cached": 18, "output": 12}
    assert "local-test-marker" not in json.dumps(receipt)
    with pytest.raises(ValueError, match="offline"):
        replay(receipt)


@pytest.mark.parametrize(
    "url",
    [
        "http://provider.invalid/v1",
        "https://example.test/?key=a",
        "https://x:y@example.test",
        "file:///local",
        "http://127.0.0.1.example.test",
        "http://localhost@other.test",
    ],
)
def test_reject_invalid_endpoints(url):
    with pytest.raises(ValueError):
        OpenAICompatible("test", url)


def test_missing_provider_usage_is_not_fabricated():
    agent = OpenAICompatible("fixture", "https://example.test")
    agent._opener.open = Mock(return_value=io.BytesIO(response('{"tool":"stop"}')))
    assert agent.act(VIEW).usage == Usage(None, None, None)


def test_malformed_completion_charged_but_not_logged():
    agent = OpenAICompatible("fixture", "https://example.test")
    agent._opener.open = Mock(
        return_value=io.BytesIO(
            response("not a tool", {"prompt_tokens": 7, "completion_tokens": 8})
        )
    )
    row = TaskRunner().tournament([agent], ["log-count"])["runs"][0]
    assert row["usage"] == {"input": 7, "cached": None, "output": 8}
    assert row["events"][0]["tool"] == "invalid"
    assert "not a tool" not in str(row)


def test_transport_failure_does_not_expose_provider_text():
    agent = OpenAICompatible("fixture", "https://example.test")
    agent._opener.open = Mock(side_effect=OSError("private provider error"))
    with pytest.raises(AdapterError) as error:
        agent.act(VIEW)
    assert "private" not in str(error.value)
