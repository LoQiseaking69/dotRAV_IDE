"""Tulpa AI chat — the collapsible panel on the right edge of the IDE.

Two modes:
* **Chat** streams answers from ``/v1/chat/completions``. The current file and/or selection can
  be attached as context. Code blocks in answers get Copy / Insert at cursor links.
* **Agent** sends the open project files to ``/v1/agent/runs``: Tulpa AI plans, writes code, runs
  ``tulpa check/run/test/prove`` in its sandbox, repairs, and returns proposed changes. Nothing
  is written until you review the diff and press Apply.

Security notes: model output is untrusted. The transcript never loads remote or local resources
(images, stylesheets), only https links open (in the system browser), and proposed changes are
confined to the open project, to text file types, and to an explicit confirmation.
"""

from __future__ import annotations

import difflib
import html
import logging
import platform
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                               QSpinBox, QTextBrowser, QToolButton, QVBoxLayout, QWidget)

from gui.ide import icons, theme
from tulpa_bridge import credentials
from tulpa_bridge.ai_client import DEFAULT_ENDPOINT, TulpaAIClient, TulpaAIError, normalize_endpoint

logger = logging.getLogger(__name__)

MAX_CONTEXT_CHARS = 40_000       # attached file text per message
MAX_HISTORY_CHARS = 120_000      # history sent back with each turn
MAX_AGENT_FILES = 24
MAX_AGENT_BYTES = 400_000
APPLY_SUFFIXES = {".rav", ".tlp", ".json", ".toml", ".md", ".txt", ".xml", ".mjcf", ".urdf", ".yaml", ".yml", ".csv"}
_FENCE = re.compile(r"```([\w+-]*)[^\n]*\n(.*?)```", re.S)


# --------------------------------------------------------------------------- helpers
class _Transcript(QTextBrowser):
    """QTextBrowser that never fetches anything: model output can't probe files or phone home."""

    def loadResource(self, _type, _url):  # noqa: N802
        return None


class _StreamThread(QThread):
    event = Signal(dict)
    failed = Signal(str, int)

    def __init__(self, gen_fn: Callable[[], object], parent=None) -> None:
        super().__init__(parent)
        self._gen_fn = gen_fn

    def run(self) -> None:
        try:
            for ev in self._gen_fn():
                self.event.emit(ev)
        except TulpaAIError as exc:
            self.failed.emit(str(exc), exc.status)
        except Exception as exc:  # noqa: BLE001 - never let a worker kill the app
            logger.exception("Tulpa AI worker failed")
            self.failed.emit(f"unexpected error: {type(exc).__name__}", 0)


class _CallThread(QThread):
    result = Signal(object)
    failed = Signal(str, int)

    def __init__(self, fn: Callable[[], object], parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.result.emit(self._fn())
        except TulpaAIError as exc:
            self.failed.emit(str(exc), exc.status)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"unexpected error: {type(exc).__name__}", 0)


def safe_project_path(project_dir: Optional[str], rel: str) -> Optional[Path]:
    """Resolves an agent-proposed path inside the project, or None if it would escape it."""
    if not project_dir or not rel or "\0" in rel:
        return None
    r = Path(rel)
    if r.is_absolute() or r.drive or any(part == ".." for part in r.parts):
        return None
    root = Path(project_dir).resolve()
    p = (root / r).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        return None
    if p.suffix.lower() not in APPLY_SUFFIXES:
        return None
    if any(part.startswith(".") for part in p.relative_to(root).parts):
        return None           # .git/, .vscode/, dotfiles
    return p


class DiffDialog(QDialog):
    def __init__(self, path: str, before: str, after: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Tulpa AI change — {path}")
        self.resize(900, 640)
        lay = QVBoxLayout(self)
        note = QLabel(f"Review the proposed change to <b>{html.escape(path)}</b>. Applying it edits the file in "
                      "the editor (undo with Ctrl+Z) — save when you are happy with it.")
        note.setWordWrap(True)
        lay.addWidget(note)
        view = QPlainTextEdit(readOnly=True)
        view.setFont(theme.mono_font(10))
        view.setLineWrapMode(QPlainTextEdit.NoWrap)
        diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(), "current", "proposed", lineterm=""))
        view.setPlainText("\n".join(diff) if diff else "(no textual change)")
        cur = view.textCursor()
        lay.addWidget(view, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Apply).setObjectName("primary")
        bb.button(QDialogButtonBox.Apply).clicked.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        view.setTextCursor(cur)


class AiSettingsDialog(QDialog):
    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Tulpa AI settings")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.endpoint = QLineEdit(settings.value("ai/endpoint", DEFAULT_ENDPOINT))
        form.addRow("Endpoint", self.endpoint)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        cur = credentials.get_api_key()
        self.key.setPlaceholderText(f"current: {credentials.mask(cur)} — paste a new tlp_… key to replace")
        if credentials.from_env():
            self.key.setEnabled(False)
            self.key.setPlaceholderText(f"set by ${credentials.ENV}")
        form.addRow("API key", self.key)
        store = credentials.secure_store_name()
        where = QLabel(f"Stored in the OS credential store ({store})." if store else
                       "⚠ No OS credential store found: the key is kept for this session only.")
        where.setStyleSheet(f"color:{theme.MUTED if store else theme.AMBER};")
        where.setWordWrap(True)
        form.addRow("", where)
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(64, 4096)
        self.max_tokens.setValue(int(settings.value("ai/max_tokens", 1024)))
        form.addRow("Max answer tokens", self.max_tokens)
        self.share_file = QCheckBox("Attach the current file to new chats by default")
        self.share_file.setChecked(settings.value("ai/attach_file", True, type=bool))
        form.addRow("", self.share_file)
        self.tools = QCheckBox("Let Tulpa AI run tulpa check/run in its sandbox while answering")
        self.tools.setChecked(settings.value("ai/tools", True, type=bool))
        form.addRow("", self.tools)
        lay.addLayout(form)
        priv = QLabel("What is sent: your messages, and — only when attached — the current file, the selection "
                      "and (Agent mode) the project's open Tulpa files. Nothing else leaves this machine.")
        priv.setWordWrap(True)
        priv.setStyleSheet(f"color:{theme.MUTED};")
        lay.addWidget(priv)
        row = QHBoxLayout()
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self._test)
        self.test_lbl = QLabel("")
        self.test_lbl.setWordWrap(True)
        row.addWidget(self.test_btn)
        row.addWidget(self.test_lbl, 1)
        lay.addLayout(row)
        clear = QPushButton("Remove stored key")
        clear.clicked.connect(self._clear)
        clear.setEnabled(not credentials.from_env())
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.addButton(clear, QDialogButtonBox.ResetRole)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._t: Optional[_CallThread] = None

    def _client(self) -> TulpaAIClient:
        return TulpaAIClient(self.endpoint.text(), self.key.text().strip() or credentials.get_api_key())

    def _test(self) -> None:
        try:
            c = self._client()
        except ValueError as exc:
            self.test_lbl.setText(str(exc))
            return
        self.test_lbl.setText("connecting…")
        self.test_btn.setEnabled(False)
        self._t = _CallThread(c.models, self)
        self._t.result.connect(lambda ms: self.test_lbl.setText(
            "✓ connected — models: " + ", ".join(m["id"] for m in ms if m["usable"]) or "none usable"))
        self._t.failed.connect(lambda m, _s: self.test_lbl.setText("✗ " + m))
        self._t.finished.connect(lambda: self.test_btn.setEnabled(True))
        self._t.start()

    def _clear(self) -> None:
        credentials.set_api_key("")
        self.key.clear()
        self.key.setPlaceholderText("current: not set")

    def _save(self) -> None:
        try:
            ep = normalize_endpoint(self.endpoint.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Tulpa AI", str(exc))
            return
        self.settings.setValue("ai/endpoint", ep)
        self.settings.setValue("ai/max_tokens", self.max_tokens.value())
        self.settings.setValue("ai/attach_file", self.share_file.isChecked())
        self.settings.setValue("ai/tools", self.tools.isChecked())
        if self.key.text().strip():
            if credentials.set_api_key(self.key.text().strip()) == "session":
                QMessageBox.information(self, "Tulpa AI", "No OS credential store is available, so the key "
                                        "will be forgotten when the IDE closes. Set the TULPA_AI_API_KEY "
                                        "environment variable to keep it.")
        self.accept()


# --------------------------------------------------------------------------- panel
class AiChatPanel(QWidget):
    """The Tulpa AI side panel. The window supplies callbacks for context and editing."""

    collapse_requested = Signal()
    status = Signal(str)

    def __init__(self, settings, context: Callable[[bool], dict], insert: Callable[[str], bool],
                 apply_change: Callable[[Path, str], bool], parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._context = context
        self._insert = insert
        self._apply_change = apply_change
        self.history: list[dict] = []      # what the server sees: {role, content}
        self.items: list[dict] = []        # what the transcript shows
        self.conversation_id: Optional[str] = None
        self._cancel: Optional[threading.Event] = None
        self._thread: Optional[QThread] = None
        self._models_thread: Optional[_CallThread] = None
        self._codes: list[str] = []
        self._changes: list[dict] = []
        self._render_timer = QTimer(self, singleShot=True, interval=60, timeout=self._render)

        self.setMinimumWidth(300)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # header -----------------------------------------------------------
        head = QFrame()
        head.setObjectName("aiHead")
        head.setStyleSheet(f"QFrame#aiHead {{ background:{theme.BG0}; border-bottom:1px solid {theme.LINE}; }}")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 4, 4, 4)
        hl.setSpacing(2)
        t = QLabel("TULPA AI")
        t.setStyleSheet(f"color:{theme.MUTED}; font-weight:700; letter-spacing:1px; font-size:11px;")
        hl.addWidget(t)
        hl.addStretch()
        for name, tip, fn in [("plus", "New chat", self.new_chat), ("refresh", "Reload models", self.refresh_models),
                              ("settings", "Tulpa AI settings…", self.open_settings),
                              ("close", "Hide Tulpa AI (Ctrl+Alt+B)", self.collapse_requested.emit)]:
            b = QToolButton()
            b.setIcon(icons.icon(name, size=16))
            b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.clicked.connect(fn)
            hl.addWidget(b)
        lay.addWidget(head)

        # transcript -------------------------------------------------------
        self.view = _Transcript()
        self.view.setOpenLinks(False)
        self.view.setOpenExternalLinks(False)
        self.view.anchorClicked.connect(self._anchor)
        self.view.setStyleSheet(f"QTextBrowser {{ background:{theme.BG1}; border:none; padding:6px; }}")
        self.view.document().setDefaultStyleSheet(
            f"pre, code {{ font-family:{theme.MONO}; }} pre {{ background:{theme.BG0}; }} "
            f"a {{ color:{theme.CYAN}; text-decoration:none; }}")
        lay.addWidget(self.view, 1)

        # composer ---------------------------------------------------------
        comp = QFrame()
        comp.setObjectName("aiComposer")
        comp.setStyleSheet(f"QFrame#aiComposer {{ background:{theme.BG0}; border-top:1px solid {theme.LINE}; }}")
        cl = QVBoxLayout(comp)
        cl.setContentsMargins(8, 6, 8, 8)
        cl.setSpacing(6)
        ctx = QHBoxLayout()
        self.attach_file = QCheckBox("File")
        self.attach_file.setChecked(settings.value("ai/attach_file", True, type=bool))
        self.attach_file.setToolTip("Attach the file open in the editor to your next message")
        self.attach_sel = QCheckBox("Selection")
        self.attach_sel.setChecked(True)
        self.attach_sel.setToolTip("Attach the editor selection, if there is one")
        self.ctx_lbl = QLabel("")
        self.ctx_lbl.setStyleSheet(f"color:{theme.CYAN_DIM}; font-family:monospace;")
        ctx.addWidget(self.attach_file)
        ctx.addWidget(self.attach_sel)
        ctx.addWidget(self.ctx_lbl, 1)
        cl.addLayout(ctx)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Ask Tulpa AI…  (Enter to send, Shift+Enter for a new line)")
        self.input.setFixedHeight(84)
        self.input.setStyleSheet(f"QPlainTextEdit {{ background:{theme.BG2}; border:1px solid {theme.LINE2}; "
                                 f"border-radius:8px; padding:6px; }} QPlainTextEdit:focus {{ border-color:{theme.CYAN_DIM}; }}")
        self.input.installEventFilter(self)
        cl.addWidget(self.input)
        row = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem("Chat", "chat")
        self.mode.addItem("Agent · build", "build")
        self.mode.addItem("Agent · fix", "fix")
        self.mode.addItem("Agent · test", "test")
        self.mode.addItem("Agent · refactor", "refactor")
        self.mode.setToolTip("Chat answers questions. Agent modes edit your project: Tulpa AI writes code, checks it "
                             "with the real tulpa compiler in a sandbox and proposes changes for you to apply.")
        self.model = QComboBox()
        self.model.setToolTip("Model")
        self.model.addItem("tulpa", "tulpa")
        self.model.currentIndexChanged.connect(lambda _i: self.settings.setValue("ai/model", self.model.currentData()))
        row.addWidget(self.mode)
        row.addWidget(self.model, 1)
        self.send_btn = QPushButton()
        self.send_btn.setObjectName("primary")
        self.send_btn.setIcon(icons.icon("send", "#ffffff", "#ffffff", "#ffffff", 18))
        self.send_btn.setToolTip("Send (Enter)")
        self.send_btn.clicked.connect(self.send)
        row.addWidget(self.send_btn)
        cl.addLayout(row)
        self.info = QLabel("")
        self.info.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        self.info.setWordWrap(True)
        cl.addWidget(self.info)
        lay.addWidget(comp)
        QShortcut(QKeySequence("Escape"), self.input, self.stop)

        self._ctx_timer = QTimer(self, interval=1000, timeout=self._update_ctx_label)
        self._ctx_timer.start()
        self._render()
        QTimer.singleShot(0, self.refresh_models)

    # ---------------------------------------------------------------- public
    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def focus_input(self, prefill: str = "") -> None:
        if prefill:
            self.input.setPlainText(prefill)
            self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def ask(self, prompt: str, mode: str = "chat") -> None:
        """Programmatic entry point (editor context menu, 'Explain error', …)."""
        i = self.mode.findData(mode)
        if i >= 0:
            self.mode.setCurrentIndex(i)
        self.input.setPlainText(prompt)
        self.send()

    def new_chat(self) -> None:
        self.stop()
        self.history.clear()
        self.items.clear()
        self.conversation_id = None
        self._render()
        self.info.setText("")
        self.input.setFocus()

    def shutdown(self) -> None:
        self.stop()
        for t in (self._thread, self._models_thread):
            if t is not None:
                t.wait(1500)

    # ---------------------------------------------------------------- settings / models
    def _client(self) -> Optional[TulpaAIClient]:
        key = credentials.get_api_key()
        if not key:
            self._error("Add your Tulpa AI API key to start — ⚙ Settings in this panel.", show_settings=True)
            return None
        try:
            return TulpaAIClient(self.settings.value("ai/endpoint", DEFAULT_ENDPOINT), key)
        except ValueError as exc:
            self._error(str(exc), show_settings=True)
            return None

    def open_settings(self) -> None:
        if AiSettingsDialog(self.settings, self).exec():
            self.attach_file.setChecked(self.settings.value("ai/attach_file", True, type=bool))
            self.refresh_models()

    def refresh_models(self) -> None:
        if not credentials.get_api_key():
            self.info.setText("Not signed in — add your API key in ⚙ Settings.")
            return
        try:
            c = TulpaAIClient(self.settings.value("ai/endpoint", DEFAULT_ENDPOINT), credentials.get_api_key())
        except ValueError as exc:
            self.info.setText(str(exc))
            return
        if self._models_thread is not None and self._models_thread.isRunning():
            return
        self._models_thread = _CallThread(c.models, self)
        self._models_thread.result.connect(self._set_models)
        self._models_thread.failed.connect(lambda m, _s: self.info.setText(m))
        self._models_thread.start()

    def _set_models(self, models: list) -> None:
        want = self.settings.value("ai/model", "tulpa")
        self.model.blockSignals(True)
        self.model.clear()
        for m in models:
            self.model.addItem(m["id"] + ("" if m["usable"] else f"  ({m['note']})"), m["id"])
            if not m["usable"]:
                item = self.model.model().item(self.model.count() - 1)
                item.setEnabled(False)
        if self.model.count() == 0:
            self.model.addItem("tulpa", "tulpa")
        i = self.model.findData(want)
        if i < 0 or not self.model.model().item(i).isEnabled():
            i = next((k for k in range(self.model.count()) if self.model.model().item(k).isEnabled()), 0)
        self.model.setCurrentIndex(i)
        self.model.blockSignals(False)
        usable = sum(1 for m in models if m["usable"])
        self.info.setText(f"Connected · {usable} model{'s' if usable != 1 else ''} available")

    # ---------------------------------------------------------------- composing
    def eventFilter(self, obj, ev):  # noqa: N802
        from PySide6.QtCore import QEvent
        if obj is self.input and ev.type() == QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not ev.modifiers() & Qt.ShiftModifier:
                self.send()
                return True
        return super().eventFilter(obj, ev)

    def _update_ctx_label(self) -> None:
        if not self.isVisible():
            return
        try:
            c = self._context(True) or {}          # light: no project scan, runs every second
        except Exception:  # noqa: BLE001
            c = {}
        parts = []
        if self.attach_file.isChecked() and c.get("file"):
            parts.append(Path(c["file"]).name)
        if self.attach_sel.isChecked() and c.get("selection"):
            parts.append(f"{c['selection'].count(chr(10)) + 1} lines selected")
        self.ctx_lbl.setText("📎 " + " · ".join(parts) if parts else "")

    def _context_block(self, c: dict) -> tuple[str, str]:
        """(text sent to the model, short chip shown in the transcript)."""
        blocks, chips = [], []
        lang = c.get("language") or "tulpa"
        if self.attach_sel.isChecked() and c.get("selection"):
            sel = c["selection"][:MAX_CONTEXT_CHARS]
            where = f" from `{Path(c['file']).name}` (line {c.get('selection_line', '?')})" if c.get("file") else ""
            blocks.append(f"Selected code{where}:\n```{lang}\n{sel}\n```")
            chips.append("selection")
        if self.attach_file.isChecked() and c.get("file") and c.get("text") is not None:
            text = c["text"]
            trunc = len(text) > MAX_CONTEXT_CHARS
            name = c.get("rel") or Path(c["file"]).name
            blocks.append(f"Current file `{name}`{' (truncated)' if trunc else ''}:\n```{lang}\n"
                          f"{text[:MAX_CONTEXT_CHARS]}\n```")
            chips.append(Path(c["file"]).name)
        return "\n\n".join(blocks), " · ".join(chips)

    def _project_meta(self, c: dict) -> dict:
        return {"name": c.get("project_name") or "untitled", "runtime": f"{platform.system()} {platform.machine()}",
                "target": "MuJoCo co-simulation (.RAV IDE)", "tulpa_version": c.get("tulpa_version") or "",
                "client": ".RAV IDE"}

    def send(self) -> None:
        if self.busy:
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        client = self._client()
        if client is None:
            return
        mode = self.mode.currentData()
        try:
            c = self._context(mode == "chat") or {}      # agent runs need the project files
        except Exception:  # noqa: BLE001
            c = {}
        self.input.clear()
        if mode == "chat":
            self._start_chat(client, text, c)
        else:
            self._start_agent(client, text, c, mode)

    def _trimmed_history(self) -> list[dict]:
        out, total = [], 0
        for m in reversed(self.history):
            total += len(m["content"])
            if total > MAX_HISTORY_CHARS and out:
                break
            out.append(m)
        return list(reversed(out))

    def _start_chat(self, client: TulpaAIClient, text: str, c: dict) -> None:
        ctx, chip = self._context_block(c)
        content = f"{text}\n\n{ctx}" if ctx else text
        self.history.append({"role": "user", "content": content})
        self.items.append({"role": "user", "text": text, "chip": chip})
        reply = {"role": "assistant", "text": "", "pending": True, "t0": time.monotonic()}
        self.items.append(reply)
        self._render()
        self._cancel = threading.Event()
        cancel, msgs = self._cancel, self._trimmed_history()
        model = self.model.currentData() or "tulpa"
        kw = dict(model=model, max_tokens=int(self.settings.value("ai/max_tokens", 1024)),
                  conversation_id=self.conversation_id, project=self._project_meta(c),
                  tools=self.settings.value("ai/tools", True, type=bool), cancel=cancel)
        self._run(lambda: client.chat(msgs, **kw), lambda ev: self._on_chat_event(reply, ev), reply)

    def _start_agent(self, client: TulpaAIClient, goal: str, c: dict, mode: str) -> None:
        root = c.get("project_dir")
        files: dict[str, str] = {}
        total = 0
        for path, text in (c.get("open_files") or {}).items():
            try:
                rel = str(Path(path).resolve().relative_to(Path(root).resolve())).replace("\\", "/") if root else Path(path).name
            except ValueError:
                continue
            if not rel.endswith((".rav", ".tlp")) or len(files) >= MAX_AGENT_FILES:
                continue
            if total + len(text) > MAX_AGENT_BYTES:
                continue
            files[rel] = text
            total += len(text)
        entry = None
        if c.get("file") and root:
            try:
                entry = str(Path(c["file"]).resolve().relative_to(Path(root).resolve())).replace("\\", "/")
            except ValueError:
                entry = None
        if entry not in files:
            entry = next(iter(files), None)
        self.items.append({"role": "user", "text": goal,
                           "chip": f"agent · {mode} · {len(files)} file{'s' if len(files) != 1 else ''}"})
        reply = {"role": "agent", "text": "", "steps": [], "pending": True, "t0": time.monotonic(), "root": root}
        self.items.append(reply)
        self._render()
        self._cancel = threading.Event()
        cancel = self._cancel
        self._run(lambda: client.agent(goal, files, entry, mode=mode, cancel=cancel),
                  lambda ev: self._on_agent_event(reply, ev), reply)

    def _run(self, gen_fn, on_event, reply: dict) -> None:
        self._thread = _StreamThread(gen_fn, self)
        self._thread.event.connect(on_event)
        self._thread.failed.connect(lambda msg, st: self._on_fail(reply, msg, st))
        self._thread.finished.connect(lambda: self._on_done(reply))
        self.send_btn.setIcon(icons.icon("stop", "#ffffff", "#ffffff", "#ffffff", 18))
        self.send_btn.setToolTip("Stop (Esc)")
        self.send_btn.clicked.disconnect()
        self.send_btn.clicked.connect(self.stop)
        self.info.setText("Tulpa AI is thinking…  Esc to stop")
        self._thread.start()

    def stop(self) -> None:
        if self._cancel is not None:
            self._cancel.set()

    # ---------------------------------------------------------------- stream events
    def _on_chat_event(self, reply: dict, ev: dict) -> None:
        t = ev.get("type")
        if t == "start":
            self.conversation_id = ev.get("conversation_id") or self.conversation_id
            reply["model"] = ev.get("model")
        elif t == "delta":
            reply["text"] += str(ev.get("content", ""))
            self._render_timer.start()
        elif t == "done":
            u = ev.get("usage") or {}
            if u:
                reply["usage"] = u
            for tc in ev.get("tool_calls") or []:
                reply.setdefault("tools", []).append(str(tc.get("name") or tc.get("function", {}).get("name") or "tool"))
        elif t in ("tool", "tool_call", "tool_result"):
            reply.setdefault("tools", []).append(str(ev.get("name") or ev.get("tool") or "tool"))
            self._render_timer.start()

    def _on_agent_event(self, reply: dict, ev: dict) -> None:
        t = ev.get("type")
        if t == "step":
            kind = ev.get("kind")
            if kind == "plan":
                reply["steps"].append("Plan: " + "; ".join(str(s) for s in (ev.get("steps") or [])[:8]))
            elif kind == "tool":
                res = ev.get("result") or {}
                ok = res.get("ok", res.get("exit_code", 1) == 0) if isinstance(res, dict) else None
                reply["steps"].append(f"{'✓' if ok else '✗'} {ev.get('tool', 'tool')}"
                                      + (f" — {str(res.get('stderr') or '').strip()[:200]}" if isinstance(res, dict) and not ok else ""))
            elif kind in ("generate", "repair"):
                reply["steps"].append("Writing code…" if kind == "generate" else "Repairing from diagnostics…")
                reply["text"] = ""
        elif t == "delta":
            reply["text"] += str(ev.get("content", ""))
        elif t == "result":
            reply["result"] = ev
            reply["text"] = str(ev.get("summary") or "")
        self._render_timer.start()

    def _on_fail(self, reply: dict, msg: str, status: int) -> None:
        reply["error"] = msg
        if status == 401:
            reply["error"] += "  [Open settings](rav-ai:settings)"

    def _on_done(self, reply: dict) -> None:
        reply["pending"] = False
        if self._cancel is not None and self._cancel.is_set() and not reply.get("error"):
            reply["stopped"] = True
        if reply["role"] == "assistant" and reply.get("text") and not reply.get("error"):
            self.history.append({"role": "assistant", "content": reply["text"]})
        elif reply["role"] == "assistant" and self.history and self.history[-1]["role"] == "user":
            self.history.pop()          # failed turn: don't resend a dangling question
        self.send_btn.setIcon(icons.icon("send", "#ffffff", "#ffffff", "#ffffff", 18))
        self.send_btn.setToolTip("Send (Enter)")
        self.send_btn.clicked.disconnect()
        self.send_btn.clicked.connect(self.send)
        secs = time.monotonic() - reply.get("t0", time.monotonic())
        u = reply.get("usage") or {}
        tok = u.get("completion_tokens")
        self.info.setText(("Stopped" if reply.get("stopped") else "Error" if reply.get("error") else "Done")
                          + f" · {secs:.1f}s" + (f" · {tok} tokens" if tok else ""))
        self._thread = None
        self._render()

    def _error(self, msg: str, show_settings: bool = False) -> None:
        self.items.append({"role": "system", "text": msg + ("  [Open settings](rav-ai:settings)" if show_settings else "")})
        self._render()

    # ---------------------------------------------------------------- rendering
    def _render(self) -> None:
        doc_lines: list[str] = []
        self._codes = []
        self._changes = []
        if not self.items:
            doc_lines.append(
                f"<div style='color:{theme.MUTED}; margin:18px 6px;'>"
                f"<p style='font-size:15px; color:{theme.TEXT};'><b>Tulpa AI</b></p>"
                "<p>Ask about Tulpa, your code, the simulator or your robot. The open file and your selection "
                "are attached when the boxes below are ticked.</p>"
                "<p>Switch to an <b>Agent</b> mode to have Tulpa AI write and check code with the real compiler, "
                "then review and apply its changes.</p>"
                "<p>Shortcuts: <b>Ctrl+Alt+B</b> show/hide · <b>Ctrl+Shift+L</b> ask about the selection.</p></div>")
            self.view.setHtml("".join(doc_lines))
            return
        sb = self.view.verticalScrollBar()
        follow = sb.value() >= sb.maximum() - 24      # keep the user's place if they scrolled up
        keep = sb.value()
        self.view.clear()
        cur = self.view.textCursor()
        for i, it in enumerate(self.items):
            role = it["role"]
            if i:
                cur.insertBlock()           # breathing room between turns
            if role == "user":
                chip = f"<span style='color:{theme.CYAN_DIM};'>  📎 {html.escape(it['chip'])}</span>" if it.get("chip") else ""
                cur.insertHtml(f"<p style='margin-top:12px;'><b style='color:{theme.CYAN};'>You</b>{chip}</p>")
                cur.insertBlock()
                cur.insertHtml("<p>" + html.escape(it["text"]).replace("\n", "<br>") + "</p>")
                cur.insertBlock()
            elif role == "system":
                cur.insertHtml(f"<p style='color:{theme.AMBER}; margin-top:12px;'>⚠ </p>")
                cur.insertMarkdown(it["text"])
                cur.insertBlock()
            else:
                label = "Tulpa AI" + (" · agent" if role == "agent" else "")
                cur.insertHtml(f"<p style='margin-top:12px;'><b style='color:{theme.VIOLET};'>{label}</b></p>")
                cur.insertBlock()
                for s in it.get("steps", []):
                    cur.insertHtml(f"<p style='color:{theme.MUTED}; font-family:monospace;'>{html.escape(s)}</p>")
                    cur.insertBlock()
                text = it.get("text", "")
                if text:
                    cur.insertMarkdown(_sanitize_md(text))
                    cur.insertBlock()
                    links = []
                    for lang, code in _FENCE.findall(text):
                        n = len(self._codes)
                        self._codes.append(code.rstrip("\n"))
                        links.append(f"<a href='rav-ai:copy/{n}'>Copy</a> · <a href='rav-ai:insert/{n}'>Insert at cursor</a>"
                                     f" <span style='color:{theme.MUTED};'>(block {n + 1}{', ' + html.escape(lang) if lang else ''})</span>")
                    if links and not it.get("pending"):
                        cur.insertHtml("<p>" + "<br>".join(links) + "</p>")
                        cur.insertBlock()
                if it.get("tools"):
                    cur.insertHtml(f"<p style='color:{theme.MUTED};'>tools used: {html.escape(', '.join(it['tools'][:12]))}</p>")
                    cur.insertBlock()
                res = it.get("result")
                if res:
                    ok = res.get("verified")
                    cur.insertHtml(f"<p style='color:{theme.GREEN if ok else theme.AMBER};'>"
                                   f"{'✓ verified by the Tulpa toolchain' if ok else '⚠ not verified — review carefully'}"
                                   f" · {int(res.get('iterations') or 0)} iteration(s)</p>")
                    cur.insertBlock()
                    for ch in res.get("changes") or []:
                        n = len(self._changes)
                        self._changes.append({**ch, "root": it.get("root")})
                        path = html.escape(str(ch.get("path", "?")))
                        action = html.escape(str(ch.get("action", "modify")))
                        cur.insertHtml(f"<p>• <code>{path}</code> ({action}) — <a href='rav-ai:review/{n}'>Review &amp; apply</a></p>")
                        cur.insertBlock()
                if it.get("pending"):
                    secs = time.monotonic() - it.get("t0", time.monotonic())
                    cur.insertHtml(f"<p style='color:{theme.MUTED};'>{'…' if text else 'thinking…'} {secs:.0f}s</p>")
                    cur.insertBlock()
                    self._render_timer.start(500)
                if it.get("stopped"):
                    cur.insertHtml(f"<p style='color:{theme.MUTED};'>(stopped)</p>")
                    cur.insertBlock()
                if it.get("error"):
                    cur.insertHtml(f"<p style='color:{theme.RED};'>✗ </p>")
                    cur.insertMarkdown(it["error"])
                    cur.insertBlock()
        self.view.setTextCursor(cur)
        sb.setValue(sb.maximum() if follow else keep)

    # ---------------------------------------------------------------- links
    def _anchor(self, url: QUrl) -> None:
        s = url.toString()
        if s == "rav-ai:settings":
            self.open_settings()
            return
        m = re.fullmatch(r"rav-ai:(copy|insert|review)/(\d+)", s)
        if m:
            kind, n = m.group(1), int(m.group(2))
            if kind == "copy" and n < len(self._codes):
                QGuiApplication.clipboard().setText(self._codes[n])
                self.status.emit("code copied")
            elif kind == "insert" and n < len(self._codes):
                if not self._insert(self._codes[n]):
                    self.status.emit("open a file in the editor first")
            elif kind == "review" and n < len(self._changes):
                self._review(self._changes[n])
            return
        if url.scheme() == "https":
            r = QMessageBox.question(self, "Open link", f"Open this link in your browser?\n\n{s[:300]}")
            if r == QMessageBox.Yes:
                QDesktopServices.openUrl(url)

    def _review(self, ch: dict) -> None:
        rel = str(ch.get("path") or "")
        dest = safe_project_path(ch.get("root"), rel)
        if dest is None:
            QMessageBox.warning(self, "Tulpa AI", f"Refused: '{rel}' is outside the open project or not a text "
                                "source file.")
            return
        if (ch.get("action") or "").lower() == "delete":
            QMessageBox.information(self, "Tulpa AI", f"Tulpa AI suggests deleting {rel}. Delete it yourself in "
                                    "the Explorer if you agree.")
            return
        after = ch.get("after")
        if not isinstance(after, str):
            QMessageBox.warning(self, "Tulpa AI", "This change has no file contents to apply.")
            return
        before = ""
        if dest.is_file():
            try:
                before = dest.read_text(encoding="utf-8")
            except OSError:
                before = ""
        if DiffDialog(rel, before, after, self).exec():
            if self._apply_change(dest, after):
                self.status.emit(f"applied Tulpa AI change to {rel}")


def _sanitize_md(text: str) -> str:
    """Drop markdown images/raw HTML from model output (the transcript never loads resources anyway)."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"[image: \1]", text)
    return re.sub(r"<(/?)(script|style|iframe|img|object|embed)[^>]*>", "", text, flags=re.I)
