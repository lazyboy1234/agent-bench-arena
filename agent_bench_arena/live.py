"""OpenAI-compatible Chat Completions adapter; transport only, no SDK required."""

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict

from .protocol import Action, Usage, View


class AdapterError(RuntimeError):
    pass


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_INSTRUCTIONS = """You repair one Python 3.11+ or SQLite file in an isolated task.
Respond only with a JSON object. When source is null, return {"tool":"read"}.
Then return {"tool":"write","source":"...complete replacement..."}.
After a write return {"tool":"check"}. A passing check ends the task. Otherwise
use the feedback to write a corrected version and check again. You can also
return {"tool":"stop"}. Reserve a step for each check. No markdown or shell.
Use only preloaded standard modules: asyncio, collections, contextlib, csv,
heapq, io, itertools, json, math, re, sqlite3, sys. No file, network or process
access. Complexity probes support len, indexing, iteration and slicing."""


class OpenAICompatible:
    kind = "live"

    def __init__(
        self, model: str, base_url: str, *, api_key: str | None = None, timeout: float = 60
    ):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:+@-]{0,95}", model):
            raise ValueError("invalid model identifier")
        url = urllib.parse.urlsplit(base_url)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or (url.scheme != "https" and not (url.scheme == "http" and local))
        ):
            raise ValueError("use an HTTPS API base or HTTP loopback without credentials or query")
        self.name = f"live:{model}"
        self.model = model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self._key = os.environ.get("OPENAI_API_KEY") if api_key is None else api_key
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirects())

    def act(self, view: View) -> Action:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _INSTRUCTIONS},
                {"role": "user", "content": json.dumps(asdict(view))},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = "Bearer " + self._key
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout) as response:
                data = response.read(1_048_577)
            if len(data) > 1_048_576:
                raise ValueError
            payload = json.loads(data)
            text = payload["choices"][0]["message"]["content"]
            usage = payload.get("usage") or {}
            details = usage.get("prompt_tokens_details") or {}
            tokens = Usage(
                usage.get("prompt_tokens"),
                details.get("cached_tokens"),
                usage.get("completion_tokens"),
            )
        except urllib.error.HTTPError as exc:
            exc.close()
            raise AdapterError(f"provider returned HTTP {exc.code}") from None
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            AttributeError,
            KeyError,
            TypeError,
            IndexError,
            RecursionError,
        ):
            raise AdapterError("provider transport or response error") from None
        try:
            answer = json.loads(text)
            if not isinstance(answer, dict) or answer.keys() - {"tool", "source"}:
                raise ValueError
            return Action(answer["tool"], answer.get("source"), tokens)
        except (ValueError, KeyError, TypeError, RecursionError):
            # Count even malformed completions, without recording raw model text.
            return Action("invalid", usage=tokens)
