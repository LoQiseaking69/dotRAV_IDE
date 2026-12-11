"""VS Code-style activity bar (the icon strip at the far left) and the side bar it drives.

The activity bar holds two kinds of buttons:

* **views** (Explorer, Search, Run) switch the page shown in the side bar. Clicking the view
  that is already showing collapses the side bar; clicking any view re-opens it.
* **toggles** (Simulator, Tulpa AI, Panel) show/hide docks elsewhere in the window and stay
  in sync with them through ``set_toggle_checked``.
"""

from __future__ import annotations

import fnmatch
import os
import re
import threading
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QSplitter, QStackedWidget,
                               QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from gui.ide import icons, theme

BAR_W = 48


class ActivityBar(QFrame):
    view_selected = Signal(str)          # a view button was clicked (side bar should show it)
    collapse_requested = Signal()        # the active view was clicked again
    toggle_changed = Signal(str, bool)   # a toggle button changed (user click only)
    menu_requested = Signal(str, object)  # a menu button was clicked: (key, global QPoint)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("activityBar")
        self.setFixedWidth(BAR_W)
        self.setStyleSheet(f"""
            QFrame#activityBar {{ background:{theme.BG0}; border-right:1px solid {theme.LINE}; }}
            QFrame#activityBar QToolButton {{ border:none; border-left:2px solid transparent; border-radius:0;
                                              padding:10px 0; margin:0; }}
            QFrame#activityBar QToolButton:hover {{ background:transparent; }}
            QFrame#activityBar QToolButton:checked {{ border-left:2px solid {theme.CYAN}; background:{theme.BG1}; }}
        """)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 4, 0, 4)
        self._lay.setSpacing(2)
        self._top = QVBoxLayout()
        self._top.setSpacing(2)
        self._bottom = QVBoxLayout()
        self._bottom.setSpacing(2)
        self._lay.addLayout(self._top)
        self._lay.addStretch(1)
        self._lay.addLayout(self._bottom)
        self._views = QButtonGroup(self)
        self._views.setExclusive(False)   # we manage exclusivity so the active view can un-check
        self.buttons: dict[str, QToolButton] = {}
        self._toggles: set[str] = set()
        self.current: Optional[str] = None

    def _button(self, key: str, icon_name: str, tip: str, bottom: bool) -> QToolButton:
        b = QToolButton(self)
        b.setObjectName(f"activity_{key}")
        b.setIcon(icons.icon(icon_name))
        b.setIconSize(QSize(24, 24))
        b.setToolTip(tip)
        b.setAccessibleName(tip.split(" (")[0])
        b.setFixedSize(BAR_W, 46)
        b.setFocusPolicy(Qt.TabFocus)
        (self._bottom if bottom else self._top).addWidget(b)
        self.buttons[key] = b
        return b

    def add_view(self, key: str, icon_name: str, tip: str) -> None:
        b = self._button(key, icon_name, tip, bottom=False)
        b.setCheckable(True)
        self._views.addButton(b)
        b.clicked.connect(lambda _=False, k=key: self._view_clicked(k))

    def add_toggle(self, key: str, icon_name: str, tip: str, bottom: bool = False) -> None:
        b = self._button(key, icon_name, tip, bottom)
        b.setCheckable(True)
        self._toggles.add(key)
        b.clicked.connect(lambda on, k=key: self.toggle_changed.emit(k, on))

    def add_menu(self, key: str, icon_name: str, tip: str) -> None:
        b = self._button(key, icon_name, tip, bottom=True)
        b.clicked.connect(lambda _=False, k=key, b=b: self.menu_requested.emit(
            k, b.mapToGlobal(b.rect().topRight())))

    def _view_clicked(self, key: str) -> None:
        if key == self.current and self.buttons[key].isChecked() is False:
            # second click on the active view: collapse the side bar
            self.current = None
            self.collapse_requested.emit()
            return
        self.select(key)
        self.view_selected.emit(key)

    def select(self, key: Optional[str]) -> None:
        """Mark ``key`` active (None = side bar collapsed). Does not emit."""
        self.current = key
        for k, b in self.buttons.items():
            if k not in self._toggles and b.isCheckable():
                b.setChecked(k == key)

    def set_toggle_checked(self, key: str, on: bool) -> None:
        b = self.buttons.get(key)
        if b is not None and b.isChecked() != on:
            b.blockSignals(True)
            b.setChecked(on)
            b.blockSignals(False)


class SideBar(QWidget):
    """Header (view title) + stacked pages. Lives in the left dock."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.stack = QStackedWidget()
        # size to the page on show, not to the widest page (Packages), so the side bar can stay narrow
        self.stack.currentChanged.connect(self._size_to_current)
        lay.addWidget(self.stack)
        self.pages: dict[str, int] = {}
        self.titles: dict[str, str] = {}

    def add_page(self, key: str, title: str, w: QWidget) -> None:
        self.pages[key] = self.stack.addWidget(w)
        self.titles[key] = title
        self._size_to_current(self.stack.currentIndex())

    def show_page(self, key: str) -> str:
        self.stack.setCurrentIndex(self.pages[key])
        return self.titles[key]

    def _size_to_current(self, index: int) -> None:
        from PySide6.QtWidgets import QSizePolicy
        for i in range(self.stack.count()):
            w = self.stack.widget(i)
            pol = QSizePolicy.Preferred if i == index else QSizePolicy.Ignored
            w.setSizePolicy(pol, pol)
            if i == index:
                w.adjustSize()
        self.stack.updateGeometry()


def section_header(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setStyleSheet(f"color:{theme.MUTED}; font-weight:700; letter-spacing:1px; padding:8px 10px 4px 10px;"
                      f"font-size:11px;")
    return lab


def explorer_page(tree: QWidget, outline: QWidget) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    split = QSplitter(Qt.Vertical)
    split.setChildrenCollapsible(False)
    split.setHandleWidth(1)
    split.addWidget(tree)
    o = QWidget()
    ol = QVBoxLayout(o)
    ol.setContentsMargins(0, 0, 0, 0)
    ol.setSpacing(0)
    ol.addWidget(section_header("Outline"))
    ol.addWidget(outline)
    split.addWidget(o)
    split.setSizes([600, 260])
    lay.addWidget(split)
    return w


# --------------------------------------------------------------------------- search in files
SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", "node_modules", "target", "build", "dist", ".venv", "venv",
             "weights", ".mypy_cache", ".pytest_cache"}
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_RESULTS = 2000


def search_files(root: str, pattern: str, *, regex: bool = False, case: bool = False,
                 include: str = "", cancel: Optional[threading.Event] = None) -> tuple[list, bool, Optional[str]]:
    """Returns (matches, truncated, error). A match is (path, line, col, text).

    Pure function (no Qt) so it can be unit-tested; skips VCS/build dirs, binaries and big files.
    """
    if not pattern:
        return [], False, None
    flags = 0 if case else re.IGNORECASE
    try:
        rx = re.compile(pattern if regex else re.escape(pattern), flags)
    except re.error as exc:
        return [], False, f"invalid regular expression: {exc}"
    globs = [g.strip() for g in include.split(",") if g.strip()]
    out: list = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            if cancel is not None and cancel.is_set():
                return out, True, None
            if globs and not any(fnmatch.fnmatch(fn, g) for g in globs):
                continue
            p = os.path.join(dirpath, fn)
            try:
                if os.path.islink(p) or os.path.getsize(p) > MAX_FILE_BYTES:
                    continue
                with open(p, "rb") as fh:
                    raw = fh.read()
            except OSError:
                continue
            if b"\0" in raw[:4096]:
                continue
            text = raw.decode("utf-8", errors="replace")
            for i, line in enumerate(text.splitlines(), 1):
                m = rx.search(line)
                if m:
                    out.append((p, i, m.start() + 1, line.strip()[:240]))
                    if len(out) >= MAX_RESULTS:
                        return out, True, None
    return out, False, None


class _SearchWorker(QObject):
    done = Signal(int, list, bool, object)

    def run(self, gen: int, root: str, pattern: str, regex: bool, case: bool, include: str,
            cancel: threading.Event) -> None:
        res, trunc, err = search_files(root, pattern, regex=regex, case=case, include=include, cancel=cancel)
        self.done.emit(gen, res, trunc, err)


class SearchPanel(QWidget):
    """Find in files across the open project (runs off the GUI thread, debounced)."""

    location_clicked = Signal(str, int, int)
    _kick = Signal(int, str, str, bool, bool, str, object)

    def __init__(self, root_fn: Callable[[], Optional[str]], parent=None) -> None:
        super().__init__(parent)
        self._root_fn = root_fn
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(6)
        self.query = QLineEdit(placeholderText="Search")
        self.query.setClearButtonEnabled(True)
        lay.addWidget(self.query)
        opts = QHBoxLayout()
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Match case")
        self.regex = QCheckBox(".*")
        self.regex.setToolTip("Use regular expression")
        opts.addWidget(self.case)
        opts.addWidget(self.regex)
        opts.addStretch()
        lay.addLayout(opts)
        self.include = QLineEdit(placeholderText="files to include, e.g. *.rav, *.xml")
        lay.addWidget(self.include)
        self.summary = QLabel("")
        self.summary.setStyleSheet(f"color:{theme.MUTED};")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.results = QTreeWidget()
        self.results.setHeaderHidden(True)
        self.results.setUniformRowHeights(True)
        self.results.itemActivated.connect(self._open)
        self.results.itemClicked.connect(self._open)
        lay.addWidget(self.results, 1)

        self._gen = 0
        self._cancel: Optional[threading.Event] = None
        self._thread = QThread(self)
        self._worker = _SearchWorker()
        self._worker.moveToThread(self._thread)
        self._kick.connect(self._worker.run)
        self._worker.done.connect(self._show)
        self._thread.start()
        self._debounce = QTimer(self, singleShot=True, interval=300, timeout=self.search)
        for w in (self.query, self.include):
            w.textChanged.connect(lambda _=None: self._debounce.start())
        for c in (self.case, self.regex):
            c.toggled.connect(lambda _=None: self._debounce.start())
        self.query.returnPressed.connect(self.search)

    def focus(self, text: str = "") -> None:
        if text:
            self.query.setText(text)
        self.query.setFocus()
        self.query.selectAll()

    def search(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self._gen += 1
        self.results.clear()
        root = self._root_fn()
        pat = self.query.text()
        if not pat:
            self.summary.setText("")
            return
        if not root or not Path(root).is_dir():
            self.summary.setText("Open a folder or project to search in it.")
            return
        self.summary.setText("searching…")
        self._cancel = threading.Event()
        self._kick.emit(self._gen, root, pat, self.regex.isChecked(), self.case.isChecked(), self.include.text(),
                        self._cancel)

    def _show(self, gen: int, res: list, trunc: bool, err) -> None:
        if gen != self._gen:
            return
        if err:
            self.summary.setText(err)
            return
        root = self._root_fn() or ""
        files: dict[str, QTreeWidgetItem] = {}
        for path, line, col, text in res:
            parent = files.get(path)
            if parent is None:
                try:
                    rel = str(Path(path).relative_to(root))
                except ValueError:
                    rel = path
                parent = QTreeWidgetItem(self.results, [rel])
                parent.setForeground(0, Qt.cyan)
                parent.setExpanded(True)
                files[path] = parent
            it = QTreeWidgetItem(parent, [f"{line}: {text}"])
            it.setData(0, Qt.UserRole, (path, line, col))
            it.setToolTip(0, text)
        n = len(res)
        self.summary.setText(f"{n}{'+' if trunc else ''} result{'s' if n != 1 else ''} in {len(files)} file"
                             f"{'s' if len(files) != 1 else ''}" if n else "No results.")

    def _open(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        loc = item.data(0, Qt.UserRole)
        if loc:
            self.location_clicked.emit(*loc)

    def shutdown(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self._thread.quit()
        self._thread.wait(2000)


# --------------------------------------------------------------------------- run view
RUN_ACTIONS = [
    ("▶  Run current file", "run", "F5"),
    ("◈  Run in simulator", "cosim", "Shift+F5"),
    ("✓  Run tests", "test", "Ctrl+F5"),
    ("⚑  Verify contracts (fuzz)", "verify", "Ctrl+Shift+V"),
    ("∎  Prove contracts", "prove", "Ctrl+Alt+P"),
    ("⚙  Build native (LLVM)", "build", "Ctrl+B"),
    ("⚡  Run natively", "native", "Ctrl+Shift+F5"),
    ("▣  Run on the firmware VM", "vm", "Ctrl+Alt+F5"),
    ("⇪  Build firmware for board…", "firmware", "Ctrl+Shift+B"),
    ("⇲  Deploy project to board…", "deploy", ""),
    ("◇  State machine diagrams", "diagram", "Ctrl+Shift+G"),
]


class RunPanel(QWidget):
    """Run & configurations view: the project's run configurations plus every run action."""

    run_config = Signal(object)
    action = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 6, 8, 6)
        run = QPushButton("▶  Run")
        run.setObjectName("primary")
        run.setToolTip("Run the selected configuration (or the current file)")
        run.clicked.connect(self._run_selected)
        stop = QPushButton("■  Stop")
        stop.clicked.connect(lambda: self.action.emit("stop"))
        bar.addWidget(run, 1)
        bar.addWidget(stop)
        lay.addLayout(bar)
        lay.addWidget(section_header("Run configurations"))
        self.configs = QListWidget()
        self.configs.itemDoubleClicked.connect(lambda it: self.run_config.emit(it.data(Qt.UserRole)))
        lay.addWidget(self.configs, 2)
        lay.addWidget(section_header("Actions"))
        self.actions = QListWidget()
        for label, key, sc in RUN_ACTIONS:
            it = QListWidgetItem(label + (f"    {sc}" if sc else ""))
            it.setData(Qt.UserRole, key)
            self.actions.addItem(it)
        self.actions.itemActivated.connect(lambda it: self.action.emit(it.data(Qt.UserRole)))
        self.actions.itemDoubleClicked.connect(lambda it: self.action.emit(it.data(Qt.UserRole)))
        lay.addWidget(self.actions, 3)

    def set_configs(self, configs: list) -> None:
        self.configs.clear()
        cur = QListWidgetItem("Current file")
        cur.setData(Qt.UserRole, None)
        self.configs.addItem(cur)
        for c in configs:
            it = QListWidgetItem(f"{c.name}    · {c.kind}")
            it.setToolTip(c.file)
            it.setData(Qt.UserRole, c)
            self.configs.addItem(it)
        self.configs.setCurrentRow(0)

    def _run_selected(self) -> None:
        it = self.configs.currentItem()
        self.run_config.emit(it.data(Qt.UserRole) if it else None)
