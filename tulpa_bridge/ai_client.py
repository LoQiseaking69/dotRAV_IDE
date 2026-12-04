"""Minimal, dependency-free client for the Tulpa AI control plane (see Tulpa-AI docs/API.md).

* ``POST /v1/chat/completions`` (SSE)      start → delta* → done
* ``POST /v1/agent/runs`` (SSE)            start → step* / delta* → result
* ``GET /v1/models``, ``/v1/usage``, ``/v1/model``

Hardening:
* HTTPS only, with certificate verification. Plain HTTP is accepted only for loopback hosts
  (a locally running control plane during development).
* The API key is sent only in the ``Authorization`` header, never logged, and redacted from
  any error text that might echo it back.
* Bounded reads: per-line and per-response caps, socket timeouts, and a cancel event that the
  UI sets to stop a stream mid-flight.
* Server errors map to :class:`TulpaAIError` with the HTTP status and ``Retry-After``.
"""

from __future__ import annotations

import json
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Iterator, Optional

DEFAULT_ENDPOINT = "https://tulpa-api-production.up.railway.app"
USER_AGENT = "RAVIDE-TulpaAI/1"
CONNECT_TIMEOUT = 20.0
MAX_LINE = 1 << 20            # 1 MiB per SSE line
MAX_STREAM = 16 << 20         # 16 MiB per response
MAX_JSON = 4 << 20
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
MAX_MESSAGE_CHARS = 60_000    # server-side limit per message


class _SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """urllib copies the Authorization header onto redirects; refuse any that leave the origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        a, b = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (a.scheme, a.netloc.lower()) != (b.scheme, b.netloc.lower()):
            raise TulpaAIError(f"refused a redirect from {a.netloc} to another host ({b.netloc})", code)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class TulpaAIError(Exception):
    def __init__(self, message: str, status: int = 0, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def normalize_endpoint(url: str) -> str:
    """Validates and normalises the control-plane base URL. Raises ValueError."""
    url = (url or "").strip().rstrip("/")
    if not url:
        raise ValueError("the Tulpa AI endpoint is empty")
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("https", "http") or not host:
        raise ValueError("the Tulpa AI endpoint must be an https:// URL")
    if p.scheme == "http" and host not in LOOPBACK:
        raise ValueError("plain http is only allowed for localhost; use https://")
    if p.username or p.password:
        raise ValueError("put the API key in the key field, not in the URL")
    if p.query or p.fragment:
        raise ValueError("the endpoint must not have a query string or fragment")
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/"), "", ""))


@dataclass
class TulpaAIClient:
    endpoint: str = DEFAULT_ENDPOINT
    api_key: str = ""
    read_timeout: float = 180.0

    def __post_init__(self) -> None:
        self.endpoint = normalize_endpoint(self.endpoint)
        self._ctx = ssl.create_default_context()
        self._ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self._opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=self._ctx),
                                                   _SameOriginRedirects())

    # ---------------------------------------------------------------- plumbing
    def _redact(self, text: str) -> str:
        return text.replace(self.api_key, "tlp_…") if self.api_key else text

    def _request(self, method: str, path: str, body: Optional[dict] = None, stream: bool = False):
        if not self.api_key:
            raise TulpaAIError("No Tulpa AI API key. Open Tulpa AI ▸ Settings and add your key.", 401)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.endpoint + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.api_key}")
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", "text/event-stream" if stream else "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            return self._opener.open(req, timeout=self.read_timeout if stream else CONNECT_TIMEOUT)
        except TulpaAIError:
            raise
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc) from None
        except urllib.error.URLError as exc:
            raise TulpaAIError(f"cannot reach Tulpa AI at {self.endpoint}: {self._redact(str(exc.reason))}") from None
        except (TimeoutError, OSError) as exc:
            raise TulpaAIError(f"Tulpa AI request failed: {self._redact(str(exc))}") from None

    def _http_error(self, exc: urllib.error.HTTPError) -> TulpaAIError:
        detail = ""
        try:
            raw = exc.read(8192).decode("utf-8", "replace")
            j = json.loads(raw)
            detail = str(j.get("detail") or j.get("error") or j.get("message") or "")
        except Exception:  # noqa: BLE001 - best effort
            pass
        retry = None
        ra = exc.headers.get("Retry-After") if exc.headers else None
        if ra:
            try:
                retry = float(ra)
            except ValueError:
                retry = None
        base = {401: "The API key was rejected (401). Check Tulpa AI ▸ Settings.",
                403: "Your plan does not allow this (403).",
                429: "Rate limit or daily quota reached (429)" + (f"; retry in {retry:.0f}s." if retry else "."),
                503: "Tulpa AI has no model loaded right now (503); try again shortly."}.get(exc.code,
                                                                                            f"HTTP {exc.code}")
        msg = base + (f" — {detail}" if detail and exc.code not in (401,) else "")
        return TulpaAIError(self._redact(msg)[:500], exc.code, retry)

    def get_json(self, path: str) -> dict:
        with self._request("GET", path) as r:
            raw = r.read(MAX_JSON + 1)
        if len(raw) > MAX_JSON:
            raise TulpaAIError("response too large")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise TulpaAIError("Tulpa AI returned invalid JSON") from None

    def _sse(self, path: str, body: dict, cancel: Optional[threading.Event]) -> Iterator[dict]:
        resp = self._request("POST", path, body, stream=True)
        total = 0
        data_lines: list[str] = []
        try:
            while True:
                if cancel is not None and cancel.is_set():
                    return
                line = resp.readline(MAX_LINE + 1)
                if not line:
                    break
                total += len(line)
                if len(line) > MAX_LINE or total > MAX_STREAM:
                    raise TulpaAIError("Tulpa AI stream exceeded the size limit")
                s = line.decode("utf-8", "replace").rstrip("\r\n")
                if s.startswith("data:"):
                    data_lines.append(s[5:].lstrip())
                    continue
                if s == "" and data_lines:
                    payload = "\n".join(data_lines)
                    data_lines = []
                    if payload == "[DONE]":
                        return
                    try:
                        ev = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(ev, dict):
                        if ev.get("type") == "error":
                            raise TulpaAIError(self._redact(str(ev.get("message") or ev.get("detail") or "error")))
                        yield ev
            if data_lines:
                try:
                    ev = json.loads("\n".join(data_lines))
                    if isinstance(ev, dict):
                        yield ev
                except json.JSONDecodeError:
                    pass
        except (TimeoutError, OSError) as exc:
            if cancel is not None and cancel.is_set():
                return
            raise TulpaAIError(f"Tulpa AI stream interrupted: {self._redact(str(exc))}") from None
        finally:
            resp.close()

    # ---------------------------------------------------------------- API
    def models(self) -> list[dict]:
        """[{id, usable, note}] — ``usable`` is False when the tier forbids it or no checkpoint is loaded."""
        j = self.get_json("/v1/models")
        items = j.get("data", j.get("models", [])) if isinstance(j, dict) else j
        out = []
        for m in items or []:
            if isinstance(m, str):
                out.append({"id": m, "usable": True, "note": ""})
            elif isinstance(m, dict) and isinstance(m.get("id"), str):
                usable = m.get("allowed", True) is not False and m.get("available", True) is not False
                note = "" if usable else ("not in your plan" if m.get("allowed") is False
                                          else str(m.get("reason") or "unavailable"))
                out.append({"id": m["id"], "usable": usable, "note": note[:80]})
        return out

    def usage(self) -> dict:
        return self.get_json("/v1/usage")

    def chat(self, messages: list[dict], *, model: str = "tulpa", max_tokens: int = 512,
             temperature: float = 0.4, conversation_id: Optional[str] = None, project: Optional[dict] = None,
             tools: bool = False, reasoning: bool = False,
             cancel: Optional[threading.Event] = None) -> Iterator[dict]:
        msgs = [{"role": m["role"], "content": str(m["content"])[:MAX_MESSAGE_CHARS]} for m in messages][-200:]
        body = {"messages": msgs, "model": model, "stream": True, "max_tokens": max(1, min(int(max_tokens), 4096)),
                "temperature": float(temperature), "conversation_id": conversation_id,
                "tools": bool(tools), "reasoning": bool(reasoning)}
        if project:
            body["project"] = project
        return self._sse("/v1/chat/completions", body, cancel)

    def agent(self, goal: str, files: dict[str, str], entry: Optional[str], *, mode: str = "build",
              max_iterations: int = 4, run_program: bool = False, extensions: Optional[list[str]] = None,
              cancel: Optional[threading.Event] = None) -> Iterator[dict]:
        body = {"goal": goal, "mode": mode, "files": files, "entry": entry, "max_iterations": int(max_iterations),
                "run_program": bool(run_program), "extensions": extensions or ["mujoco", "verification"]}
        return self._sse("/v1/agent/runs", body, cancel)
