"""Packages view: browse the Tulpa registry, manage a project's dependencies, publish packages.

* The **side bar page** (:class:`PackagesView`) has three sections: *Browse* (search, sort,
  filter), *Installed* (the project's locked packages with updates, pins and conflicts) and
  *Publish* (your publisher identity and the publish flow).
* A package opens as an editor-area tab (:class:`PackageDetail`): README, versions, changelog,
  dependencies, license, author, downloads and platforms, with install/update/pin/remove.
* A developer opens as an editor-area tab too (:class:`AuthorPage`).
* :class:`PublishDialog` validates, runs the tests, previews the listing and, only after an
  explicit confirmation, publishes.

All registry and project work goes through :mod:`tulpa_bridge.packages` (``tulpa pkg``), off the
GUI thread. Nothing here edits ``tulpa.json`` or ``tulpa.lock`` directly.
"""

from __future__ import annotations

import datetime as _dt
import html
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget,
                               QTabBar, QTabWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QCheckBox)

from gui.ide import theme
from tulpa_bridge.packages import (KINDS, SORTS, PackageClient, PackageError, Result, conflict_text, human_count,
                                   installed_rows, check_price, fee_text, price_label)

SORT_LABELS = {"downloads": "Most downloaded", "recent": "Recently updated", "new": "Newest",
               "name": "Name", "rating": "Top rated"}


# --------------------------------------------------------------------------- background jobs
class _Signals(QObject):
    ok = Signal(object)
    err = Signal(object)


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.fn = fn
        self.s = _Signals()

    def run(self) -> None:  # runs on a pool thread
        try:
            r = self.fn()
        except PackageError as e:
            self.s.err.emit(e)
            return
        except Exception as e:  # noqa: BLE001 - surface anything else as a message, never crash the IDE
            self.s.err.emit(PackageError(f"{type(e).__name__}: {e}"))
            return
        self.s.ok.emit(r)


class Jobs(QObject):
    """Runs callables off the GUI thread; results come back on the GUI thread.

    ``synchronous=True`` runs inline (tests)."""

    busy_changed = Signal(bool)

    def __init__(self, parent=None, synchronous: bool = False) -> None:
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self.synchronous = synchronous
        self._n = 0
        self._live: set = set()

    def submit(self, fn: Callable[[], Any], ok: Callable[[Any], None],
               err: Optional[Callable[[PackageError], None]] = None) -> None:
        if self.synchronous:
            try:
                r = fn()
            except PackageError as e:
                if err:
                    err(e)
                return
            ok(r)
            return
        job = _Job(fn)
        self._live.add(job)
        self._n += 1
        self.busy_changed.emit(True)

        def done(cb, x):
            self._live.discard(job)
            self._n -= 1
            if self._n == 0:
                self.busy_changed.emit(False)
            if cb:
                cb(x)
        job.s.ok.connect(lambda r: done(ok, r))
        job.s.err.connect(lambda e: done(err, e))
        self.pool.start(job)

    def wait(self, ms: int = 30000) -> None:
        self.pool.waitForDone(ms)


# --------------------------------------------------------------------------- small widgets
def _open_url(url: str) -> None:
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtCore import QUrl
    QDesktopServices.openUrl(QUrl(url))


def _muted(text: str = "") -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet(f"color:{theme.MUTED};")
    return lab


def _when(ts: Any) -> str:
    try:
        return _dt.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return ""


def _author_of(row: dict) -> str:
    hs = row.get("owner_handles") or []
    if hs:
        return "@" + hs[0]
    profs = row.get("owner_profiles") or []
    for p in profs:
        if p.get("handle"):
            return "@" + p["handle"]
    owners = row.get("owners") or []
    return (owners[0][:12] + "…") if owners else ""


def _author_id(row: dict) -> Optional[str]:
    hs = row.get("owner_handles") or [p.get("handle") for p in row.get("owner_profiles") or [] if p.get("handle")]
    if hs:
        return hs[0]
    owners = row.get("owners") or []
    return owners[0] if owners else None


class Banner(QFrame):
    """One-line status strip: info / offline / error, with an optional action button."""

    action = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.button = QPushButton()
        self.button.clicked.connect(self.action)
        lay.addWidget(self.label, 1)
        lay.addWidget(self.button)
        self.kind = ""
        self.hide()

    def show_message(self, text: str, kind: str = "info", action: Optional[str] = None) -> None:
        color = {"error": theme.RED, "offline": theme.AMBER, "ok": theme.GREEN}.get(kind, theme.CYAN_DIM)
        self.kind = kind
        self.setStyleSheet(f"Banner {{ border-left:3px solid {color}; background:{theme.BG2}; }}")
        self.label.setText(text)
        self.button.setVisible(bool(action))
        if action:
            self.button.setText(action)
        self.show()

    def clear(self) -> None:
        self.kind = ""
        self.hide()


class _SellMixin:
    """Selling and purchase actions on the Publish page of :class:`PackagesView`."""

    def refresh_seller(self) -> None:
        c = self.client
        if not c.sells():
            self.seller_info.setText("This Tulpa toolchain can't buy or sell packages yet. Update Tulpa.")
            return
        self.seller_info.setText("checking…")
        self.jobs.submit(c.seller_status, self._show_seller,
                         lambda e: self.seller_info.setText(f"Seller status unavailable: {e}"))

    def _show_seller(self, r: Result) -> None:
        d = r.data or {}
        if d.get("cert"):
            self.seller_info.setText(f"✓ Selling as {d.get('plan')} · payouts to {d.get('account')}\n{fee_text(d)}")
            self.seller_setup.setText("Payouts…")
        else:
            self.seller_info.setText(f"Not selling yet: {d.get('reason') or 'set up selling first.'}\n{fee_text(d)}")
            self.seller_setup.setText("Set up selling…")

    def _seller_setup(self) -> None:
        c = self.client
        self.jobs.submit(c.seller_link, lambda url: url and (_open_url(url), self.seller_info.setText(
            "Finish in your browser (sign in, confirm your plan, set up Stripe payouts), then press Seller status.")),
            lambda e: self.seller_info.setText(str(e)))

    def _restore_purchases(self) -> None:
        c = self.client
        self.jobs.submit(lambda: c.entitlements(restore=True),
                         self._restored, self._error)

    def _restored(self, r: Result) -> None:
        self.banner.show_message(f"Restored {(r.data or {}).get('restored', 0)} purchase(s); "
                                 f"{len((r.data or {}).get('entitlements') or [])} on this key.", "ok")
        self.purchases_changed.emit()   # open package pages re-check what this key owns

    def _publish_bundle(self) -> None:
        name = self.bundle_name.text().strip()
        pkgs = [x.strip() for x in self.bundle_pkgs.text().replace(" ", ",").split(",") if x.strip()]
        price = self.bundle_price.text().strip()
        title = self.bundle_title.text().strip()
        why = check_price(price, bundle=True) or (None if name else "name the bundle") or \
            (None if len(pkgs) >= 2 else "list at least two of your packages")
        if why:
            self.banner.show_message(why, "error")
            return
        c = self.client
        self.jobs.submit(lambda: c.bundle_publish(name, pkgs, price, title),
                         lambda r: self.banner.show_message(f"Bundle {name} published at {price_label(round(float(price.lstrip('$')) * 100))}", "ok"),
                         self._error)


# --------------------------------------------------------------------------- side bar view
class PackagesView(QWidget, _SellMixin):
    """The Packages side bar page."""

    open_package = Signal(str)
    open_author = Signal(str)
    publish_requested = Signal(str)        # package folder
    status = Signal(str)
    changed = Signal()                     # the project's dependencies changed
    purchases_changed = Signal()           # restored purchases: open package pages re-check ownership

    def __init__(self, client_fn: Callable[[], PackageClient], jobs: Optional[Jobs] = None, parent=None) -> None:
        super().__init__(parent)
        self._client_fn = client_fn
        self.jobs = jobs or Jobs(self)
        self._gen = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sections = QTabBar()
        self.sections.setExpanding(True)
        self.sections.setDocumentMode(True)
        for t in ("Browse", "Installed", "Publish"):
            self.sections.addTab(t)
        lay.addWidget(self.sections)
        self.banner = Banner()
        self.banner.action.connect(self.refresh)
        lay.addWidget(self.banner)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.stack.addWidget(self._browse_page())
        self.stack.addWidget(self._installed_page())
        self.stack.addWidget(self._publish_page())
        self.sections.currentChanged.connect(self._section)
        self.rows: list[dict] = []
        self.installed: list[dict] = []
        self.identity: dict = {}
        self._loaded = set()

    # --- pages ------------------------------------------------------------------------------
    def _browse_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)
        self.query = QLineEdit(placeholderText="Search packages, keywords, @authors")
        self.query.setClearButtonEnabled(True)
        lay.addWidget(self.query)
        row = QHBoxLayout()
        self.sort = QComboBox()
        for k in SORTS:
            self.sort.addItem(SORT_LABELS[k], k)
        self.sort.setToolTip("Sort by")
        self.kind = QComboBox()
        self.kind.addItem("All kinds", "")
        for k in KINDS:
            self.kind.addItem(k, k)
        row.addWidget(self.sort, 1)
        row.addWidget(self.kind, 1)
        lay.addLayout(row)
        self.summary = _muted()
        lay.addWidget(self.summary)
        self.results = QListWidget()
        self.results.setWordWrap(True)
        self.results.setAlternatingRowColors(True)
        self.results.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.results.itemActivated.connect(self._open_item)
        self.results.itemClicked.connect(self._open_item)
        self.results.setContextMenuPolicy(Qt.CustomContextMenu)
        self.results.customContextMenuRequested.connect(self._results_menu)
        lay.addWidget(self.results, 1)
        self._debounce = QTimer(self, singleShot=True, interval=300, timeout=self.search)
        self.query.textChanged.connect(lambda _=None: self._debounce.start())
        self.query.returnPressed.connect(self.search)
        self.sort.currentIndexChanged.connect(lambda _=None: self.search())
        self.kind.currentIndexChanged.connect(lambda _=None: self.search())
        return w

    def _installed_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)
        bar = QHBoxLayout()
        self.update_all = QPushButton("Update all")
        self.update_all.setToolTip("tulpa pkg update: newest versions your requirements allow (pins stay)")
        self.update_all.clicked.connect(lambda: self._mutate("update", None))
        self.install_btn = QPushButton("Install")
        self.install_btn.setToolTip("tulpa pkg install: install exactly what tulpa.lock says")
        self.install_btn.clicked.connect(lambda: self._mutate("install", None))
        refresh = QToolButton()
        refresh.setText("⟳")
        refresh.setToolTip("Refresh")
        refresh.clicked.connect(self.refresh_installed)
        bar.addWidget(self.update_all)
        bar.addWidget(self.install_btn)
        bar.addStretch()
        bar.addWidget(refresh)
        lay.addLayout(bar)
        self.conflicts = QLabel()
        self.conflicts.setWordWrap(True)
        self.conflicts.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.conflicts.setStyleSheet(f"color:{theme.RED}; border-left:3px solid {theme.RED}; padding:4px 6px;"
                                     f"background:{theme.BG2};")
        self.conflicts.hide()
        lay.addWidget(self.conflicts)
        self.inst_summary = _muted()
        lay.addWidget(self.inst_summary)
        self.inst = QTreeWidget()
        self.inst.setHeaderLabels(["Package", "Installed", "Latest"])
        self.inst.setRootIsDecorated(False)
        self.inst.setUniformRowHeights(True)
        self.inst.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.inst.header().setStretchLastSection(False)
        self.inst.itemActivated.connect(lambda it, _c: self.open_package.emit(it.data(0, Qt.UserRole)["name"]))
        self.inst.setContextMenuPolicy(Qt.CustomContextMenu)
        self.inst.customContextMenuRequested.connect(self._installed_menu)
        lay.addWidget(self.inst, 1)
        self.no_project = QWidget()
        nl = QVBoxLayout(self.no_project)
        nl.addWidget(_muted("This project has no tulpa.json, so it has no package dependencies yet."))
        self.init_btn = QPushButton("Create tulpa.json")
        self.init_btn.clicked.connect(self._init_project)
        nl.addWidget(self.init_btn)
        nl.addStretch()
        lay.addWidget(self.no_project)
        self.no_project.hide()
        return w

    def _publish_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        w = QWidget()
        scroll.setWidget(w)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        lay.addWidget(QLabel("<b>Publisher</b>"))
        self.who = _muted("…")
        self.who.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.who)
        form = QFormLayout()
        self.handle = QLineEdit(placeholderText="your-handle")
        self.display = QLineEdit(placeholderText="Display name")
        self.url = QLineEdit(placeholderText="https://…")
        form.addRow("Handle", self.handle)
        form.addRow("Name", self.display)
        form.addRow("URL", self.url)
        lay.addLayout(form)
        self.save_profile = QPushButton("Save profile")
        self.save_profile.clicked.connect(self._save_profile)
        lay.addWidget(self.save_profile)
        lay.addWidget(_muted("Your identity is an Ed25519 publisher key on this computer (tulpa pkg key). "
                             "There's no password: every publish is signed with it. Back the key file up."))
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        lay.addWidget(line)
        lay.addWidget(QLabel("<b>Publish a package</b>"))
        prow = QHBoxLayout()
        self.pkg_dir = QLineEdit()
        self.pkg_dir.setPlaceholderText("package folder (with tulpa.json)")
        browse = QToolButton()
        browse.setText("…")
        browse.clicked.connect(self._choose_dir)
        prow.addWidget(self.pkg_dir, 1)
        prow.addWidget(browse)
        lay.addLayout(prow)
        self.publish_btn = QPushButton("Check && preview…")
        self.publish_btn.setObjectName("primary")
        self.publish_btn.clicked.connect(lambda: self.publish_requested.emit(self.pkg_dir.text().strip()))
        lay.addWidget(self.publish_btn)
        lay.addWidget(_muted("Publishing validates the manifest, runs the package's tests and the security "
                             "scan, and shows the listing. Nothing is uploaded until you confirm."))
        line2 = QFrame()
        line2.setFrameShape(QFrame.HLine)
        lay.addWidget(line2)
        lay.addWidget(QLabel("<b>Sell packages</b>"))
        lay.addWidget(_muted('Set "price" in tulpa.json (up to $3.00) to sell a package, or sell several of your '
                             "packages together as a library bundle (up to $10.00). Selling needs a Developer Pro, "
                             "AI Suite or commercial license plan. HermiTech runs checkout and pays you through "
                             "Stripe; its fee is 15% of your last 90 days of sales under $1,000, 10% up to "
                             "$10,000 and 5% above, plus card processing (2.9% + 30¢)."))
        self.seller_info = _muted("")
        self.seller_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.seller_info)
        srow = QHBoxLayout()
        self.seller_btn = QPushButton("Seller status")
        self.seller_btn.clicked.connect(self.refresh_seller)
        self.seller_setup = QPushButton("Set up selling…")
        self.seller_setup.clicked.connect(self._seller_setup)
        self.restore_btn = QPushButton("Restore purchases")
        self.restore_btn.clicked.connect(self._restore_purchases)
        for b in (self.seller_btn, self.seller_setup, self.restore_btn):
            srow.addWidget(b)
        srow.addStretch()
        lay.addLayout(srow)
        bform = QFormLayout()
        self.bundle_name = QLineEdit(placeholderText="bundle-name")
        self.bundle_pkgs = QLineEdit(placeholderText="your-package, another-package")
        self.bundle_price = QLineEdit(placeholderText="9.99")
        self.bundle_title = QLineEdit(placeholderText="Title shown to buyers")
        bform.addRow("Bundle", self.bundle_name)
        bform.addRow("Packages", self.bundle_pkgs)
        bform.addRow("Price (USD)", self.bundle_price)
        bform.addRow("Title", self.bundle_title)
        lay.addLayout(bform)
        self.bundle_btn = QPushButton("Publish bundle")
        self.bundle_btn.clicked.connect(self._publish_bundle)
        lay.addWidget(self.bundle_btn)
        lay.addStretch()
        return scroll

    # --- state ------------------------------------------------------------------------------
    @property
    def client(self) -> PackageClient:
        return self._client_fn()

    def _section(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        key = ("browse", "installed", "publish")[i]
        if key not in self._loaded:
            self._loaded.add(key)
            self.refresh()

    def show_section(self, key: str) -> None:
        self.sections.setCurrentIndex(("browse", "installed", "publish").index(key))
        self._section(self.sections.currentIndex())

    def activate(self) -> None:
        """Called when the view is shown: first load, or refresh on project change."""
        self._section(self.sections.currentIndex())

    def project_changed(self) -> None:
        self._loaded.clear()
        proj = self.client.project
        if proj and (Path(proj) / "tulpa.json").is_file():
            self.pkg_dir.setText(proj)
        if self.isVisible():
            self.activate()

    def invalidate(self) -> None:
        """Dependencies changed elsewhere (a package tab): reload Installed when it's next shown."""
        self._loaded.discard("installed")
        if self.sections.currentIndex() == 1 and self.isVisible():
            self._loaded.add("installed")
            self.refresh_installed()

    def refresh(self) -> None:
        why = self.client.available()
        if why:
            self.banner.show_message(why, "error")
            return
        self.banner.clear()
        i = self.sections.currentIndex()
        (self.search, self.refresh_installed, self.refresh_identity)[i]()

    def _error(self, e: PackageError, retry: bool = True) -> None:
        if e.offline:
            self.banner.show_message(f"Registry unreachable — {e}", "offline", "Retry" if retry else None)
        else:
            self.banner.show_message(str(e), "error", "Retry" if retry else None)
        self.status.emit(str(e).splitlines()[0])

    def _offline_note(self, r: Result) -> None:
        if r.offline:
            self.banner.show_message("Offline: showing the last registry data cached on this computer.",
                                     "offline", "Retry")
        elif self.banner.kind in ("offline", "error"):
            self.banner.clear()

    # --- browse -----------------------------------------------------------------------------
    def search(self) -> None:
        self._gen += 1
        gen = self._gen
        q = self.query.text().strip()
        author = ""
        words = []
        for w in q.split():
            if w.startswith("@") and len(w) > 1:
                author = w[1:]
            else:
                words.append(w)
        sort, kind = self.sort.currentData(), self.kind.currentData()
        c = self.client
        self.summary.setText("searching…")
        self.jobs.submit(lambda: c.search(" ".join(words), sort=sort, kind=kind, author=author),
                         lambda r: self._show_results(gen, r),
                         lambda e: gen == self._gen and (self.summary.setText(""), self._error(e)))

    def _show_results(self, gen: int, r: Result) -> None:
        if gen != self._gen:
            return
        self._offline_note(r)
        self.rows = list(r.data or [])
        self.results.clear()
        for p in self.rows:
            stats = [s for s in (price_label(p.get("price_cents")), _author_of(p), f"↓ {human_count(p.get('downloads'))}",
                                 f"★ {p['rating']}" if p.get("rating") else "", p.get("license") or "") if s]
            it = QListWidgetItem(f"{p.get('name')}   {p.get('latest') or '–'}\n"
                                 f"{'  ·  '.join(stats)}\n{p.get('description') or ''}")
            it.setData(Qt.UserRole, p)
            it.setToolTip(f"{p.get('name')} — {p.get('kind') or ''}\n{p.get('description') or ''}")
            self.results.addItem(it)
        n = len(self.rows)
        self.summary.setText(f"{n} package{'s' if n != 1 else ''}" if n else
                             "No packages match." if self.query.text().strip() else "The registry has no packages yet.")

    def _open_item(self, it: QListWidgetItem) -> None:
        p = it.data(Qt.UserRole)
        if p:
            self.open_package.emit(p["name"])

    def _results_menu(self, pos) -> None:
        it = self.results.itemAt(pos)
        if not it:
            return
        p = it.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction("Open", lambda: self.open_package.emit(p["name"]))
        if self.client.has_project():
            m.addAction(f"Add to project", lambda: self._mutate("add", p["name"]))
        aid = _author_id(p)
        if aid:
            m.addAction(f"Author page ({_author_of(p)})", lambda: self.open_author.emit(aid))
        m.exec(self.results.mapToGlobal(pos))

    # --- installed --------------------------------------------------------------------------
    def refresh_installed(self) -> None:
        c = self.client
        has = c.has_project()
        self.no_project.setVisible(not has)
        self.init_btn.setEnabled(bool(c.project))
        for wdg in (self.inst, self.update_all, self.install_btn, self.inst_summary):
            wdg.setVisible(has)
        if not has:
            self.conflicts.hide()
            return
        lock = Path(c.project) / "tulpa.lock"
        manifest = c.manifest()
        if not lock.is_file():
            deps = manifest.get("dependencies") or {}
            self.inst.clear()
            self.inst_summary.setText(f"{len(deps)} dependenc{'y' if len(deps) == 1 else 'ies'} declared, "
                                      "none installed yet. Click Install." if deps else
                                      "No dependencies yet. Browse the registry and add one.")
            self._check_conflicts()
            return
        self.inst_summary.setText("checking for updates…")

        def work():
            return c.outdated()
        self.jobs.submit(work, lambda r: self._show_installed(r, manifest),
                         lambda e: self._installed_failed(e, manifest))
        self._check_conflicts()

    def _installed_failed(self, e: PackageError, manifest: dict) -> None:
        self._error(e)
        # still show what the lockfile says, read-only, so the list isn't empty offline
        c = self.client
        try:
            import json
            lock = json.loads((Path(c.project) / "tulpa.lock").read_text(encoding="utf-8"))
            rows = [{"name": p["name"], "current": p["version"], "wanted": None, "latest": None}
                    for p in lock.get("packages", [])]
        except (OSError, ValueError, KeyError, TypeError):
            rows = []
        self._show_installed(Result(rows, offline=True), manifest, checked=False)

    def _check_conflicts(self) -> None:
        c = self.client
        self.jobs.submit(c.resolve, lambda r: self._show_conflict(conflict_text(r.data)),
                         lambda e: self._show_conflict(None))

    def _show_conflict(self, text: Optional[str]) -> None:
        if text:
            self.conflicts.setText("Dependency conflict:\n" + text)
            self.conflicts.show()
        else:
            self.conflicts.hide()

    def _show_installed(self, r: Result, manifest: dict, checked: bool = True) -> None:
        if checked:
            self._offline_note(r)
        self.installed = installed_rows(list(r.data or []), manifest)
        self.inst.clear()
        ups = 0
        for row in self.installed:
            badges = []
            if row.get("pinned"):
                badges.append("📌")
            if not row["direct"]:
                badges.append("(dependency)")
            name = row["name"] + ("  " + " ".join(badges) if badges else "")
            latest = row.get("latest") or ("?" if not checked else "–")
            if row["update"]:
                ups += 1
                latest = f"↑ {row.get('wanted')}" + (f" (latest {row['latest']})" if row["major"] else "")
            elif row["major"]:
                latest = f"{row['latest']} (outside your range)"
            it = QTreeWidgetItem([name, row.get("current") or "", latest])
            it.setData(0, Qt.UserRole, row)
            if row["update"]:
                it.setForeground(2, Qt.cyan)
            self.inst.addTopLevelItem(it)
        self.inst.resizeColumnToContents(1)
        n = len(self.installed)
        self.inst_summary.setText(f"{n} installed" + (f", {ups} update{'s' if ups != 1 else ''} available" if ups else
                                                       ", all up to date" if checked and n else ""))

    def _installed_menu(self, pos) -> None:
        it = self.inst.itemAt(pos)
        if not it:
            return
        row = it.data(0, Qt.UserRole)
        n = row["name"]
        m = QMenu(self)
        m.addAction("Open", lambda: self.open_package.emit(n))
        if row["direct"]:
            if row["update"]:
                m.addAction(f"Update to {row.get('wanted')}", lambda: self._mutate("update", n))
            if row.get("pinned"):
                m.addAction("Unpin", lambda: self._mutate("unpin", n))
            else:
                m.addAction(f"Pin at {row.get('current')}", lambda: self._mutate("pin", n))
            m.addSeparator()
            m.addAction("Remove from project", lambda: self._mutate("remove", n))
        m.exec(self.inst.viewport().mapToGlobal(pos))

    def _init_project(self) -> None:
        self._mutate("init", None)

    def _mutate(self, op: str, name: Optional[str], arg: Optional[str] = None) -> None:
        """Every project change runs one ``tulpa pkg`` command, then reloads the Installed list."""
        c = self.client
        if op == "remove" and QMessageBox.question(
                self, "Remove package", f"Remove {name} from this project?\n\n"
                f"This runs `tulpa pkg remove {name}`, which edits tulpa.json and tulpa.lock.") != QMessageBox.Yes:
            return
        fn = {"add": lambda: c.add(name, arg), "remove": lambda: c.remove(name), "update": lambda: c.update(name),
              "pin": lambda: c.pin(name, arg), "unpin": lambda: c.unpin(name), "install": c.install,
              "init": c.init}[op]
        label = f"{op} {name or ''}".strip()
        self.status.emit(f"tulpa pkg {label}…")
        self.inst_summary.setText(f"tulpa pkg {label}…")

        def ok(r: Result) -> None:
            last = [ln.strip() for ln in (r.data or "").strip().splitlines() if ln.strip()]
            self.status.emit(last[-1] if last else f"{label}: done")
            self.banner.show_message(last[-1] if last else f"{label}: done", "ok")
            self.changed.emit()
            self._loaded.discard("installed")
            if self.sections.currentIndex() == 1:
                self._loaded.add("installed")
                self.refresh_installed()
        self.jobs.submit(fn, ok, lambda e: (self._error(e, retry=False), self.refresh_installed()))

    # --- publish ----------------------------------------------------------------------------
    def refresh_identity(self) -> None:
        c = self.client
        if not self.pkg_dir.text() and c.has_project():
            self.pkg_dir.setText(c.project)
        self.who.setText("…")
        self.jobs.submit(c.whoami, self._show_identity, lambda e: (self.who.setText(""), self._error(e)))

    def _show_identity(self, r: Result) -> None:
        self._offline_note(r)
        self.identity = r.data or {}
        prof = self.identity.get("profile") or {}
        key = self.identity.get("key", "")
        h = prof.get("handle")
        reg = self.identity.get("registry", "")
        if h:
            self.who.setText(f"Signed in as <b>@{html.escape(h)}</b> on {html.escape(reg)}<br>"
                             f"key <code>{key[:16]}…</code>")
        else:
            self.who.setText(f"Key <code>{key[:16]}…</code> has no author handle on {html.escape(reg)} yet. "
                             "Pick one below so people can find your packages.")
        if not self.handle.text():
            self.handle.setText(h or "")
        if not self.display.text():
            self.display.setText(prof.get("display_name") or "")
        if not self.url.text():
            self.url.setText(prof.get("url") or "")

    def _save_profile(self) -> None:
        c = self.client
        fields = {"handle": self.handle.text().strip(), "display_name": self.display.text().strip(),
                  "url": self.url.text().strip()}
        self.jobs.submit(lambda: c.set_profile(**fields),
                         lambda r: (self.banner.show_message("Profile saved.", "ok"), self.refresh_identity()),
                         lambda e: self._error(e, retry=False))

    def _choose_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Package folder", self.pkg_dir.text() or str(Path.home()))
        if d:
            self.pkg_dir.setText(d)


# --------------------------------------------------------------------------- package tab
class PackageDetail(QWidget):
    """A package page in the editor area."""

    open_author = Signal(str)
    open_package = Signal(str)
    status = Signal(str)
    changed = Signal()

    def __init__(self, name: str, client_fn: Callable[[], PackageClient], jobs: Optional[Jobs] = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.name = name
        self._client_fn = client_fn
        self.jobs = jobs or Jobs(self)
        self.page: dict = {}
        self.docs: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 8)
        lay.setSpacing(8)
        self.banner = Banner()
        self.banner.action.connect(self.reload)
        lay.addWidget(self.banner)
        head = QHBoxLayout()
        self.title = QLabel(f"<span style='font-size:20px;font-weight:700'>{html.escape(name)}</span>")
        head.addWidget(self.title)
        head.addStretch()
        self.version_pick = QComboBox()
        self.version_pick.setToolTip("Version to install or pin")
        self.version_pick.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.version_pick.setMinimumContentsLength(10)
        self.add_btn = QPushButton("Install")
        self.add_btn.setObjectName("primary")
        self.add_btn.clicked.connect(self._install)
        self.pin_btn = QPushButton("Pin")
        self.pin_btn.clicked.connect(self._pin)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.clicked.connect(self._remove)
        # paid packages: Buy opens HermiTech checkout; "I've paid" collects the entitlement
        self.price_cents: Optional[int] = None
        self.owned = False
        self._own_gen = 0                  # bumps on every ownership change; stale reads are dropped
        self._session: Optional[str] = None
        self.buy_btn = QPushButton("Buy")
        self.buy_btn.setObjectName("primary")
        self.buy_btn.clicked.connect(self._buy)
        self.paid_btn = QPushButton("I've paid")
        self.paid_btn.clicked.connect(self._claim)
        for wdg in (self.buy_btn, self.paid_btn, self.version_pick, self.add_btn, self.pin_btn, self.remove_btn):
            head.addWidget(wdg)
        lay.addLayout(head)
        self.no_project = _muted("Open a project with a tulpa.json to install this package "
                                 "(Packages ▸ Installed ▸ Create tulpa.json).")
        lay.addWidget(self.no_project)
        self.meta = QLabel()
        self.meta.setWordWrap(True)
        self.meta.setTextFormat(Qt.RichText)
        self.meta.setOpenExternalLinks(False)
        self.meta.linkActivated.connect(self._link)
        lay.addWidget(self.meta)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.readme = QTextBrowser()
        self.readme.setOpenExternalLinks(True)
        self.changelog = QTextBrowser()
        self.changelog.setOpenExternalLinks(True)
        self.versions = QTableWidget(0, 6)
        self.versions.setHorizontalHeaderLabels(["Version", "Channel", "Published", "Tulpa", "Platforms", "Capabilities"])
        self.versions.verticalHeader().hide()
        self.versions.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.versions.horizontalHeader().setStretchLastSection(True)
        self.deps = QTreeWidget()
        self.deps.setHeaderLabels(["Dependency", "Requirement"])
        self.deps.setRootIsDecorated(False)
        self.deps.itemActivated.connect(lambda it, _c: self.open_package.emit(it.text(0)))
        self.api = QTextBrowser()
        self.license = QTextBrowser()
        for w, t in ((self.readme, "Readme"), (self.versions, "Versions"), (self.changelog, "Changelog"),
                     (self.deps, "Dependencies"), (self.api, "API"), (self.license, "License")):
            self.tabs.addTab(w, t)
        lay.addWidget(self.tabs, 1)
        self._set_actions()
        self.reload()

    @property
    def title_text(self) -> str:
        return f"📦 {self.name}"

    def title_for_tab(self) -> str:
        return self.title_text

    @property
    def client(self) -> PackageClient:
        return self._client_fn()

    def reload(self) -> None:
        c = self.client
        self.banner.clear()
        self.jobs.submit(lambda: c.info(self.name), self._show_info, self._failed)

    def _failed(self, e: PackageError) -> None:
        self.banner.show_message(str(e), "offline" if e.offline else "error", "Retry")

    def _show_info(self, r: Result) -> None:
        if r.offline:
            self.banner.show_message("Offline: this page comes from the registry data cached on this computer.",
                                     "offline", "Retry")
        p = self.page = r.data or {}
        versions = [v for v in (p.get("versions") or [])]
        versions.sort(key=lambda v: v.get("published") or 0, reverse=True)
        latest = next((v for v in versions if not v.get("yanked") and v.get("channel") == "stable"),
                      versions[0] if versions else {})
        owners = p.get("owner_profiles") or [{"key": k} for k in p.get("owners") or []]
        who = []
        for o in owners:
            ident = o.get("handle") or o.get("key", "")
            label = "@" + o["handle"] if o.get("handle") else ident[:12] + "…"
            badge = " ✓" if o.get("verified") else ""
            who.append(f"<a href='author:{html.escape(ident)}'>{html.escape(label)}</a>{badge}")
        cents = p.get("price_cents")
        self.price_cents = cents if isinstance(cents, int) and cents > 0 else None
        if self.price_cents:
            self.recheck_owned()
        parts = [
            (f"<b>{price_label(self.price_cents)}</b> paid package" if self.price_cents else ""),
            html.escape(p.get("description") or ""),
            f"by {', '.join(who)}" if who else "",
            f"<b>{html.escape(str(latest.get('version', '–')))}</b> latest",
            f"license <b>{html.escape(str(p.get('license') or 'unspecified'))}</b>",
            f"kind {html.escape(str(p.get('kind') or ''))}",
            f"↓ {human_count(p.get('downloads'))}" if p.get("downloads") is not None else "",
            f"★ {p['rating']} ({p.get('review_count', 0)})" if p.get("rating") else "",
            "platforms " + html.escape(", ".join(latest.get("platforms") or []) or "any"),
            "capabilities " + html.escape(", ".join(latest.get("capabilities") or []) or "none"),
        ]
        if p.get("repository"):
            parts.append(f"<a href='{html.escape(p['repository'])}'>repository</a>")
        adv = p.get("advisories") or []
        if adv:
            parts.append(f"<span style='color:{theme.RED}'>⚠ {len(adv)} security advisor"
                         f"{'y' if len(adv) == 1 else 'ies'}</span>")
        self.meta.setText(" · ".join(x for x in parts if x))
        self.version_pick.clear()
        self.version_pick.addItem("Latest compatible", None)
        for v in versions:
            if not v.get("yanked"):
                self.version_pick.addItem(f"{v['version']}" + ("" if v.get("channel") == "stable" else f" ({v['channel']})"),
                                          v["version"])
        self.versions.setRowCount(len(versions))
        for i, v in enumerate(versions):
            cells = [v.get("version", "") + (" (yanked)" if v.get("yanked") else ""), v.get("channel", ""),
                     _when(v.get("published")), v.get("tulpa", ""), ", ".join(v.get("platforms") or []),
                     ", ".join(v.get("capabilities") or [])]
            for j, t in enumerate(cells):
                self.versions.setItem(i, j, QTableWidgetItem(str(t)))
        self.versions.resizeColumnsToContents()
        self.deps.clear()
        for n, req in (latest.get("deps") or {}).items():
            req_s = req if isinstance(req, str) else f"{req.get('version')} ({req.get('registry')})"
            self.deps.addTopLevelItem(QTreeWidgetItem([n, req_s]))
        if not latest.get("deps"):
            self.deps.addTopLevelItem(QTreeWidgetItem(["(no dependencies)", ""]))
        self._set_actions()
        ver = latest.get("version")
        if ver:
            c = self.client
            self.readme.setPlainText("loading README…")
            self.jobs.submit(lambda: c.docs(self.name, ver), self._show_docs,
                             lambda e: self.readme.setMarkdown(f"_README unavailable: {e}_"))

    def recheck_owned(self) -> None:
        """Ask which purchases this key holds. A read that finishes after a newer ownership change
        (a claim, an owned Buy, another re-check) is ignored; a failed read shows Retry instead of Buy."""
        if not self.price_cents:
            return
        self._own_gen += 1
        gen, c, name = self._own_gen, self.client, self.name

        def ok(owned: bool) -> None:
            if gen == self._own_gen:
                self.owned = bool(owned)
                self._set_actions()

        def err(e) -> None:
            if gen == self._own_gen:
                self.banner.show_message(f"Couldn't check whether you own {name}: {e}", "error", "Retry")
        self.jobs.submit(lambda: c.owns(name), ok, err)

    def _set_owned(self, owned: bool) -> None:
        self._own_gen += 1                 # invalidates any ownership read still in flight
        self.owned = bool(owned)
        self._set_actions()

    def _buy(self) -> None:
        c = self.client

        def ok(r: Result) -> None:
            d = r.data or {}
            if d.get("owned"):
                self._set_owned(True)
                self.banner.show_message(f"You already own {self.name}.", "ok")
                return
            if str(d.get("url", "")).startswith("https://"):
                self._session = d.get("session")
                _open_url(d["url"])
                self.banner.show_message("Checkout opened in your browser. Press “I've paid” when you're done.", "info")
                self._set_actions()
            else:
                self.banner.show_message("Checkout didn't return a link.", "error")
        self.jobs.submit(lambda: c.buy(self.name), ok, lambda e: self.banner.show_message(str(e), "error"))

    def _claim(self) -> None:
        if not self._session:
            return
        c, sid = self.client, self._session

        def ok(r: Result) -> None:
            if (r.data or {}).get("paid"):
                self._session = None
                self._set_owned(True)
                self.banner.show_message(f"{self.name} is yours. Install it into this project.", "ok")
            else:
                self.banner.show_message("Payment hasn't gone through yet. Try again in a moment.", "info")
        self.jobs.submit(lambda: c.claim(self.name, sid), ok, lambda e: self.banner.show_message(str(e), "error"))

    def _show_docs(self, r: Result) -> None:
        d = self.docs = r.data or {}
        self.readme.setMarkdown(d.get("readme") or "_This package has no README._")
        self.changelog.setMarkdown(d.get("changelog") or "_No CHANGELOG.md in this version._")
        self.license.setPlainText(d.get("license_text") or f"License: {self.page.get('license') or 'unspecified'}\n\n"
                                  "(no LICENSE file in the package)")
        api = d.get("api") or []
        md = "\n".join(f"### `{a.get('signature')}`\n\n{a.get('doc') or ''}\n" for a in api)
        ex = d.get("examples") or []
        if ex:
            md += "\n## Examples\n" + "\n".join(f"\n**{e['file']}**\n\n```tulpa\n{e['source']}\n```" for e in ex)
        self.api.setMarkdown(md or "_No documented API._")

    def _link(self, href: str) -> None:
        if href.startswith("author:"):
            self.open_author.emit(href[len("author:"):])
        else:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl(href))

    # --- actions ----------------------------------------------------------------------------
    def _installed_req(self) -> Optional[str]:
        deps = (self.client.manifest().get("dependencies") or {})
        d = deps.get(self.name)
        return d if isinstance(d, str) else (d or {}).get("version") if d else None

    def _set_actions(self) -> None:
        c = self.client
        proj = c.has_project()
        req = self._installed_req() if proj else None
        locked = bool(self.price_cents) and not self.owned
        for wdg in (self.add_btn, self.version_pick):
            wdg.setVisible(proj and not locked)
        self.buy_btn.setVisible(locked)
        self.buy_btn.setText(f"Buy {price_label(self.price_cents)}" if self.price_cents else "Buy")
        self.paid_btn.setVisible(locked and bool(self._session))
        self.no_project.setVisible(not proj)
        self.add_btn.setText("Update" if req else "Install")
        self.remove_btn.setVisible(proj and bool(req))
        self.pin_btn.setText("Unpin" if req and req.startswith("=") else "Pin")
        self.pin_btn.setVisible(proj and bool(req))

    def _run(self, label: str, fn: Callable[[], Result]) -> None:
        self.status.emit(f"tulpa pkg {label}…")
        self.banner.show_message(f"tulpa pkg {label}…", "info")

        def ok(r: Result) -> None:
            lines = [ln.strip() for ln in (r.data or "").strip().splitlines() if ln.strip()]
            self.banner.show_message(lines[-1] if lines else "done", "ok")
            self.changed.emit()
            self._set_actions()
        self.jobs.submit(fn, ok, lambda e: self.banner.show_message(str(e), "error"))

    def _install(self) -> None:
        c, v = self.client, self.version_pick.currentData()
        if self._installed_req():
            if v:
                self._run(f"pin {self.name} {v}", lambda: c.pin(self.name, v))
            else:
                self._run(f"update {self.name}", lambda: c.update(self.name))
        else:
            req = f"^{v}" if v else None
            self._run(f"add {self.name}", lambda: c.add(self.name, req))

    def _pin(self) -> None:
        c = self.client
        req = self._installed_req() or ""
        if req.startswith("="):
            self._run(f"unpin {self.name}", lambda: c.unpin(self.name))
        else:
            v = self.version_pick.currentData()
            self._run(f"pin {self.name}", lambda: c.pin(self.name, v))

    def _remove(self) -> None:
        if QMessageBox.question(self, "Remove package", f"Remove {self.name} from this project?") != QMessageBox.Yes:
            return
        c = self.client
        self._run(f"remove {self.name}", lambda: c.remove(self.name))


# --------------------------------------------------------------------------- author tab
class AuthorPage(QWidget):
    open_package = Signal(str)

    def __init__(self, ident: str, client_fn: Callable[[], PackageClient], jobs: Optional[Jobs] = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.ident = ident
        self._client_fn = client_fn
        self.jobs = jobs or Jobs(self)
        self.profile: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 8)
        self.banner = Banner()
        self.banner.action.connect(self.reload)
        lay.addWidget(self.banner)
        self.head = QLabel()
        self.head.setTextFormat(Qt.RichText)
        self.head.setWordWrap(True)
        self.head.setOpenExternalLinks(True)
        self.head.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(self.head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.itemActivated.connect(lambda it: self.open_package.emit(it.data(Qt.UserRole)))
        self.list.itemClicked.connect(lambda it: self.open_package.emit(it.data(Qt.UserRole)))
        lay.addWidget(self.list, 1)
        self.reload()

    def title_for_tab(self) -> str:
        h = self.profile.get("handle")
        return f"👤 @{h}" if h else f"👤 {self.ident[:12]}"

    def reload(self) -> None:
        c = self.client_fn()
        self.banner.clear()
        self.jobs.submit(lambda: c.author(self.ident), self._show,
                         lambda e: self.banner.show_message(str(e), "offline" if e.offline else "error", "Retry"))

    def client_fn(self) -> PackageClient:
        return self._client_fn()

    def _show(self, r: Result) -> None:
        if r.offline:
            self.banner.show_message("Offline: cached registry data.", "offline", "Retry")
        p = self.profile = r.data or {}
        h = p.get("handle")
        name = p.get("display_name") or ""
        pkgs = p.get("package_summaries") or []
        bits = [f"<span style='font-size:20px;font-weight:700'>{html.escape('@' + h if h else self.ident[:16])}</span>"
                + (f" &nbsp;<span style='color:{theme.GREEN}'>✓ verified</span>" if p.get("verified") else "")]
        if name:
            bits.append(f"<b>{html.escape(name)}</b>")
        if p.get("bio"):
            bits.append(html.escape(p["bio"]))
        if p.get("url"):
            bits.append(f"<a href='{html.escape(p['url'])}'>{html.escape(p['url'])}</a>")
        bits.append(f"<span style='color:{theme.MUTED}'>{len(pkgs)} package{'s' if len(pkgs) != 1 else ''} · "
                    f"↓ {human_count(p.get('total_downloads'))} · key {html.escape(p.get('key', '')[:16])}…</span>")
        self.head.setText("<br>".join(bits))
        self.list.clear()
        for s in pkgs:
            it = QListWidgetItem(f"{s.get('name')}   {s.get('latest') or '–'}   ↓ {human_count(s.get('downloads'))}\n"
                                 f"{s.get('description') or ''}")
            it.setData(Qt.UserRole, s.get("name"))
            self.list.addItem(it)
        if not pkgs:
            self.list.addItem("No packages yet.")


# --------------------------------------------------------------------------- publish dialog
class PublishDialog(QDialog):
    """Validate → test → preview → confirm → publish. Publishing needs two explicit clicks."""

    published = Signal(str, str)     # name, version

    def __init__(self, package_dir: str, client: PackageClient, jobs: Optional[Jobs] = None,
                 confirm: Optional[Callable[[str], bool]] = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Publish package")
        self.resize(860, 720)
        self.dir = package_dir
        self.client = client
        self.jobs = jobs or Jobs(self)
        self._confirm = confirm or self._ask
        self.listing: dict = {}
        lay = QVBoxLayout(self)
        self.head = QLabel(f"Checking <code>{html.escape(package_dir)}</code>…")
        self.head.setTextFormat(Qt.RichText)
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.checks = QListWidget()
        self.checks.setMaximumHeight(170)
        lay.addWidget(self.checks)
        self.tabs = QTabWidget()
        self.readme = QTextBrowser()
        self.details = QTextBrowser()
        self.tests = QPlainTextEdit()
        self.tests.setReadOnly(True)
        self.tests.setFont(theme.mono_font(10))
        self.tabs.addTab(self.readme, "Listing preview")
        self.tabs.addTab(self.details, "Details")
        self.tabs.addTab(self.tests, "Test output")
        lay.addWidget(self.tabs, 1)
        self.run_tests = QCheckBox("Run the package's tests")
        self.run_tests.setChecked(True)
        self.run_tests.toggled.connect(lambda _=None: self.check())
        lay.addWidget(self.run_tests)
        self.buttons = QDialogButtonBox()
        self.recheck = self.buttons.addButton("Re-check", QDialogButtonBox.ActionRole)
        self.recheck.clicked.connect(self.check)
        self.publish_btn = self.buttons.addButton("Publish…", QDialogButtonBox.AcceptRole)
        self.publish_btn.setObjectName("primary")
        self.publish_btn.setEnabled(False)
        self.publish_btn.clicked.connect(self._publish)
        self.buttons.addButton(QDialogButtonBox.Close).clicked.connect(self.reject)
        lay.addWidget(self.buttons)
        QTimer.singleShot(0, self.check)

    def check(self) -> None:
        self.publish_btn.setEnabled(False)
        self.checks.clear()
        self.checks.addItem("… validating manifest, README and license, running the security scan"
                            + (" and tests" if self.run_tests.isChecked() else ""))
        tests = self.run_tests.isChecked()
        self.jobs.submit(lambda: self.client.publish_preview(self.dir, tests), self._show,
                         lambda e: (self.checks.clear(), self.checks.addItem(f"✗ {e}")))

    def _show(self, r: Result) -> None:
        l = self.listing = r.data or {}
        problems, warnings = l.get("problems") or [], l.get("warnings") or []
        self.checks.clear()
        pub = l.get("publisher") or {}
        who = "@" + pub["handle"] if pub.get("handle") else (pub.get("key") or "")[:16] + "…"
        self.head.setText(f"<span style='font-size:16px;font-weight:700'>{html.escape(str(l.get('name')))} "
                          f"{html.escape(str(l.get('version')))}</span> → {html.escape(str(l.get('registry')))}"
                          f"<br>published by <b>{html.escape(who)}</b>"
                          + (" · <i>new package name</i>" if l.get("new_package") else ""))
        ok_items = ["manifest is valid", "README.md and license present", "security scan passed"]
        t = l.get("tests") or {}
        if t.get("ran"):
            ok_items.append(f"tests: {t.get('summary') or ('passed' if t.get('passed') else 'failed')}")
        for p in problems:
            self.checks.addItem(f"✗ {p}")
        if not problems:
            for s in ok_items:
                self.checks.addItem(f"✓ {s}")
        for w in warnings:
            self.checks.addItem(f"! {w}")
        self.readme.setMarkdown(l.get("readme") or "_No README.md_")
        rows = [("Price", price_label(l.get("price_cents")) or "free"),
                ("Kind", l.get("kind")), ("License", l.get("license")), ("Channel", l.get("channel")),
                ("Tulpa", l.get("tulpa")), ("Platforms", ", ".join(l.get("platforms") or []) or "any"),
                ("Capabilities", ", ".join(l.get("capabilities") or []) or "none"),
                ("Keywords", ", ".join(l.get("keywords") or [])), ("Authors", ", ".join(l.get("authors") or [])),
                ("Dependencies", ", ".join(f"{k} {v}" for k, v in (l.get("dependencies") or {}).items()) or "none"),
                ("Files", f"{len(l.get('files') or [])} ({l.get('size')} bytes)"), ("SHA-256", l.get("sha256"))]
        self.details.setHtml("<table cellpadding=4>" + "".join(
            f"<tr><td><b>{k}</b></td><td>{html.escape(str(v or ''))}</td></tr>" for k, v in rows) + "</table>")
        self.tests.setPlainText(t.get("output") or ("Tests weren't run." if not t.get("ran") else ""))
        self.publish_btn.setEnabled(not problems)

    def _ask(self, text: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Confirm publish")
        box.setText(text)
        box.setStandardButtons(QMessageBox.Cancel)
        go = box.addButton("Publish", QMessageBox.AcceptRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        return box.clickedButton() is go

    def confirmation_text(self) -> str:
        l = self.listing
        pub = l.get("publisher") or {}
        who = "@" + pub["handle"] if pub.get("handle") else pub.get("key", "")[:16]
        return (f"Publish {l.get('name')} {l.get('version')} to {l.get('registry')} as {who}?\n\n"
                "Published versions are permanent: you can yank a version, but never replace or delete it.")

    def _publish(self) -> None:
        if not self.listing or self.listing.get("problems"):
            return
        if not self._confirm(self.confirmation_text()):
            return
        self.publish_btn.setEnabled(False)
        self.checks.addItem("… publishing")
        tests = self.run_tests.isChecked()
        name, ver = str(self.listing.get("name")), str(self.listing.get("version"))

        def ok(r: Result) -> None:
            self.checks.addItem("✓ " + ((r.data or "").strip().splitlines() or ["published"])[-1])
            self.published.emit(name, ver)
        self.jobs.submit(lambda: self.client.publish(self.dir, tests), ok,
                         lambda e: (self.checks.addItem(f"✗ {e}"), self.publish_btn.setEnabled(True)))
