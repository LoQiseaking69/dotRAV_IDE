"""Tulpa AI client + chat panel, against a local mock of the control plane (no network)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tulpa_bridge import credentials
from tulpa_bridge.ai_client import TulpaAIClient, TulpaAIError, normalize_endpoint

KEY = "tlp_test_0123456789abcdef"
SEEN: list = []


class _Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _json(self, code, obj, headers=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _sse(self, events):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for ev in events:
            self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
            self.wfile.flush()

    def _auth(self):
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            self._json(401, {"detail": f"bad key {self.headers.get('Authorization')}"})
            return False
        return True

    def do_GET(self):  # noqa: N802
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://localhost:9/v1/models")
            self.end_headers()
            return
        if not self._auth():
            return
        if self.path == "/v1/models":
            self._json(200, {"data": [{"id": "tulpa", "allowed": True, "ready": True},
                                      {"id": "tulpa-stable", "allowed": False}]})
        elif self.path == "/v1/usage":
            self._json(429, {"detail": "quota"}, {"Retry-After": "30"})
        else:
            self._json(404, {"detail": "nope"})

    def do_POST(self):  # noqa: N802
        if not self._auth():
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append((self.path, body))
        if self.path == "/v1/chat/completions":
            self._sse([{"type": "start", "model": body["model"], "conversation_id": "c1"},
                       {"type": "delta", "content": "Here is a loop:\n\n```tulpa\nfor i in 0..3 {\n"},
                       {"type": "delta", "content": "    print(i)\n}\n```\n"},
                       {"type": "done", "tool_calls": [], "usage": {"completion_tokens": 21}}])
        elif self.path == "/v1/agent/runs":
            self._sse([{"type": "start"}, {"type": "step", "kind": "plan", "steps": ["write", "check"]},
                       {"type": "step", "kind": "tool", "tool": "tulpa_check", "result": {"ok": True}},
                       {"type": "result", "verified": True, "summary": "Added main.", "iterations": 1,
                        "changes": [{"path": "main.rav", "action": "modify", "after": "print(42)\n"},
                                    {"path": "../evil.rav", "action": "modify", "after": "x"}]}])
        else:
            self._json(404, {})


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Mock)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


# ------------------------------------------------------------------ client
def test_endpoint_validation():
    assert normalize_endpoint("https://Api.Example.com/") == "https://api.example.com"
    assert normalize_endpoint("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    for bad in ("http://api.example.com", "ftp://x", "https://u:p@x.com", "https://x.com/?a=1", "", "x.com"):
        with pytest.raises(ValueError):
            normalize_endpoint(bad)


def test_models_and_stream(server):
    c = TulpaAIClient(server, KEY)
    ms = c.models()
    assert [m["id"] for m in ms] == ["tulpa", "tulpa-stable"]
    assert ms[0]["usable"] and not ms[1]["usable"]
    evs = list(c.chat([{"role": "user", "content": "hi"}], model="tulpa", tools=True))
    assert [e["type"] for e in evs] == ["start", "delta", "delta", "done"]
    path, body = SEEN[-1]
    assert body["stream"] is True and body["tools"] is True and body["model"] == "tulpa"


def test_errors_are_mapped_and_key_is_redacted(server):
    with pytest.raises(TulpaAIError) as e:
        TulpaAIClient(server, "tlp_wrong_key_123456").models()
    assert e.value.status == 401 and "tlp_wrong_key_123456" not in str(e.value)
    with pytest.raises(TulpaAIError) as e:
        TulpaAIClient(server, KEY).usage()
    assert e.value.status == 429 and e.value.retry_after == 30
    with pytest.raises(TulpaAIError):
        TulpaAIClient(server, "").models()


def test_cross_origin_redirect_refused(server):
    with pytest.raises(TulpaAIError) as e:
        TulpaAIClient(server, KEY).get_json("/redirect")
    assert "redirect" in str(e.value)


def test_cancel_stops_stream(server):
    ev = threading.Event()
    ev.set()
    assert list(TulpaAIClient(server, KEY).chat([{"role": "user", "content": "x"}], cancel=ev)) == []


def test_credentials_env_and_session(monkeypatch):
    monkeypatch.setattr(credentials, "_keyring", lambda: None)
    monkeypatch.delenv(credentials.ENV, raising=False)
    assert credentials.set_api_key("tlp_session_abcdef123") == "session"
    assert credentials.get_api_key() == "tlp_session_abcdef123"
    monkeypatch.setenv(credentials.ENV, "tlp_env_key")
    assert credentials.get_api_key() == "tlp_env_key"
    credentials.set_api_key("")
    monkeypatch.delenv(credentials.ENV)
    assert credentials.get_api_key() == ""
    assert credentials.mask("tlp_0123456789abcdef").startswith("tlp_") and "0123456789" not in credentials.mask(
        "tlp_0123456789abcdef")


def test_safe_project_path(tmp_path):
    from gui.ide.ai_chat import safe_project_path
    root = str(tmp_path)
    assert safe_project_path(root, "lib/a.rav") == (tmp_path / "lib" / "a.rav").resolve()
    for bad in ("../x.rav", "/etc/passwd", "lib/../../x.rav", "a.exe", ".git/config", "x.rav\0", ""):
        assert safe_project_path(root, bad) is None, bad
    assert safe_project_path(None, "a.rav") is None


def test_search_files(tmp_path):
    from gui.ide.activity import search_files
    (tmp_path / "a.rav").write_text("let sim = cosim::connect()\nprint(1)\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "x.rav").write_text("cosim::connect")
    (tmp_path / "bin.dat").write_bytes(b"\0\0cosim")
    res, trunc, err = search_files(str(tmp_path), "COSIM::")
    assert err is None and not trunc and [(Path(p).name, ln) for p, ln, _c, _t in res] == [("a.rav", 1)]
    assert search_files(str(tmp_path), "COSIM::", case=True)[0] == []
    assert search_files(str(tmp_path), "print\\(\\d\\)", regex=True)[0][0][1] == 2
    assert search_files(str(tmp_path), "(", regex=True)[2]
    assert search_files(str(tmp_path), "cosim", include="*.xml")[0] == []


def test_license_guard_clean():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import license_guard
    assert license_guard.scan_sources() == []
    assert license_guard.FORBIDDEN_IMPORT.search("from PyQt6.QtWidgets import QWidget")
    assert license_guard.FORBIDDEN_IMPORT.search("import PySide6.QtCharts")
    assert not license_guard.FORBIDDEN_IMPORT.search("from PySide6.QtWidgets import QWidget")


# ------------------------------------------------------------------ panel (GUI)
@pytest.fixture
def panel(qtbot, server, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from gui.ide.ai_chat import AiChatPanel
    monkeypatch.setenv(credentials.ENV, KEY)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    settings.setValue("ai/endpoint", server)
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "main.rav").write_text("print(1)\n")
    inserted, applied = [], []
    ctx = {"project_dir": str(tmp_path / "proj"), "project_name": "p", "file": str(tmp_path / "proj" / "main.rav"),
           "text": "print(1)\n", "selection": "", "open_files": {str(tmp_path / "proj" / "main.rav"): "print(1)\n"}}
    p = AiChatPanel(settings, lambda _light=False: ctx, lambda t: inserted.append(t) or True,
                    lambda dest, text: applied.append((dest, text)) or True)
    qtbot.addWidget(p)
    p.show()
    p._inserted, p._applied, p._root = inserted, applied, tmp_path / "proj"
    qtbot.waitUntil(lambda: p.model.count() >= 2, timeout=5000)
    yield p
    p.shutdown()


def test_panel_chat_roundtrip(panel, qtbot):
    assert panel.model.currentData() == "tulpa"
    panel.input.setPlainText("write a loop")
    panel.send()
    qtbot.waitUntil(lambda: not panel.busy and panel.items and not panel.items[-1].get("pending"), timeout=8000)
    assert [m["role"] for m in panel.history] == ["user", "assistant"]
    assert "Current file `main.rav`" in panel.history[0]["content"]       # file attached as context
    assert panel.conversation_id == "c1"
    assert "print(i)" in panel.view.toPlainText()
    assert len(panel._codes) == 1
    from PySide6.QtCore import QUrl
    panel._anchor(QUrl("rav-ai:insert/0"))
    assert panel._inserted and panel._inserted[0].startswith("for i in 0..3")
    # second turn sends history back
    panel.input.setPlainText("thanks")
    panel.send()
    qtbot.waitUntil(lambda: not panel.busy and not panel.items[-1].get("pending"), timeout=8000)
    assert len(SEEN[-1][1]["messages"]) == 3 and SEEN[-1][1]["conversation_id"] == "c1"


def test_panel_agent_apply_is_confined(panel, qtbot, monkeypatch):
    from PySide6.QtCore import QUrl
    from PySide6.QtWidgets import QMessageBox
    import gui.ide.ai_chat as mod
    monkeypatch.setattr(mod.DiffDialog, "exec", lambda self: 1)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    panel.mode.setCurrentIndex(panel.mode.findData("build"))
    panel.input.setPlainText("print 42")
    panel.send()
    qtbot.waitUntil(lambda: not panel.busy and bool(panel.items[-1].get("result")), timeout=8000)
    sent = SEEN[-1]
    assert sent[0] == "/v1/agent/runs" and sent[1]["entry"] == "main.rav" and "main.rav" in sent[1]["files"]
    assert len(panel._changes) == 2
    panel._anchor(QUrl("rav-ai:review/0"))
    assert panel._applied and panel._applied[0][1] == "print(42)\n"
    assert panel._applied[0][0] == (panel._root / "main.rav").resolve()
    panel._anchor(QUrl("rav-ai:review/1"))           # ../evil.rav
    assert len(panel._applied) == 1 and warned and "outside the open project" in warned[0]


def test_panel_without_key_prompts_settings(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from gui.ide.ai_chat import AiChatPanel
    monkeypatch.delenv(credentials.ENV, raising=False)
    monkeypatch.setattr(credentials, "_keyring", lambda: None)
    credentials.set_api_key("")
    p = AiChatPanel(QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat), lambda _light=False: {}, lambda t: True,
                    lambda d, t: True)
    qtbot.addWidget(p)
    p.input.setPlainText("hello")
    p.send()
    assert p.items[-1]["role"] == "system" and "API key" in p.items[-1]["text"]
    assert not p.busy
