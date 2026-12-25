"""Packages view: the toolchain client against a local registry, and the widgets against a fake client.

The registry tests use a real ``tulpa`` binary with a throwaway ``file://`` registry and an HTTP
``tulpa registry serve`` (the "mock registry"); every key, cache and registry lives under
``tmp_path``. They skip when no toolchain with the package commands is found.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path

import pytest

from tulpa_bridge import packages, toolchain
from tulpa_bridge.packages import PackageClient, PackageError, Result


# --------------------------------------------------------------------------- helpers
def _tc():
    tc = toolchain.find()
    if tc is None:
        return None
    c = PackageClient(tc)
    return tc if c.available() is None else None


TC = _tc()
needs_tulpa = pytest.mark.skipif(TC is None, reason="tulpa toolchain with `pkg outdated/author/pin` not found")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Per-test publisher key, caches and registry."""
    monkeypatch.setenv("TULPA_PUBLISHER_KEY", str(tmp_path / "me.key"))
    monkeypatch.setenv("TULPA_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("TULPA_LINK_HOME", str(tmp_path / "link"))
    monkeypatch.delenv("TULPA_REGISTRY", raising=False)
    monkeypatch.delenv("TULPA_OFFLINE", raising=False)
    return tmp_path


def make_package(root: Path, name: str, version: str, src: str = "fn hello() { 1 }\n", **extra) -> Path:
    d = root / f"{name}-{version}"
    d.mkdir(parents=True, exist_ok=True)
    m = {"name": name, "version": version, "description": f"{name}: a test package", "entry": "main.rav",
         "license": "Apache-2.0", "keywords": ["test"], **extra}
    (d / "tulpa.json").write_text(json.dumps(m, indent=2))
    (d / "main.rav").write_text(src)
    (d / "README.md").write_text(f"# {name}\n\nA package used by the .RAV IDE Packages tests.\n\n"
                                 f"```tulpa\nimport \"{name}\"\n```\n")
    (d / "CHANGELOG.md").write_text(f"## {version}\n\n- first release\n")
    (d / "LICENSE").write_text("Apache License 2.0 (test fixture)\n")
    return d


def publish(client: PackageClient, d: Path) -> None:
    client.publish(str(d))


@pytest.fixture
def serve(isolated):
    """`tulpa registry serve` on a free loopback port: the local mock registry."""
    root = isolated / "http-registry"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([str(TC.binary), "registry", "serve", "--root", str(root), "--port", str(port)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", p
    p.kill()
    p.wait()


# --------------------------------------------------------------------------- client (real toolchain)
@needs_tulpa
def test_browse_detail_author_and_project_lifecycle(isolated):
    reg = f"file://{isolated / 'registry'}"
    c = PackageClient(TC, registry=reg)
    c.set_profile(handle="LoQiseaking69", display_name="Test Dev")
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        publish(c, make_package(isolated / "src", "servo-kit", v, keywords=["servo"], platforms=["desktop", "android"]))
    publish(c, make_package(isolated / "src", "alpha-tools", "0.1.0"))

    rows = c.search("").data
    assert {r["name"] for r in rows} == {"servo-kit", "alpha-tools"}
    assert c.search("", sort="name").data[0]["name"] == "alpha-tools"
    assert [r["name"] for r in c.search("", author="loqiseaking69").data] == ["alpha-tools", "servo-kit"] or \
           {r["name"] for r in c.search("", author="loqiseaking69").data} == {"servo-kit", "alpha-tools"}
    assert c.search("servo").data[0]["owner_handles"] == ["LoQiseaking69"]

    page = c.info("servo-kit").data
    assert page["license"] == "Apache-2.0" and len(page["versions"]) == 3
    assert page["owner_profiles"][0]["handle"] == "LoQiseaking69"
    docs = c.docs("servo-kit", "2.0.0").data
    assert docs["readme"].startswith("# servo-kit") and "first release" in docs["changelog"]
    assert "Apache License" in docs["license_text"]
    author = c.author("LoQiseaking69").data
    assert {p["name"] for p in author["package_summaries"]} == {"servo-kit", "alpha-tools"}

    # a project: add, outdated, pin, unpin, remove — all through `tulpa pkg`
    app = isolated / "app"
    app.mkdir()
    pc = PackageClient(TC, str(app), registry=reg)
    pc.init("app")
    assert pc.has_project()
    pc.add("servo-kit", "^1.0")
    rows = packages.installed_rows(pc.outdated().data, pc.manifest())
    assert rows[0]["current"] == "1.1.0" and rows[0]["latest"] == "2.0.0" and rows[0]["major"]
    assert (app / "tulpa_modules" / "servo-kit" / "main.rav").is_file()
    pc.pin("servo-kit", "1.0.0")
    assert pc.manifest()["dependencies"]["servo-kit"] == "=1.0.0"
    assert pc.outdated().data[0]["pinned"] is True
    pc.unpin("servo-kit")
    assert pc.manifest()["dependencies"]["servo-kit"] == "^1.0.0"
    assert pc.resolve().data["ok"] is True
    pc.remove("servo-kit")
    assert not (app / "tulpa_modules" / "servo-kit").exists()


@needs_tulpa
def test_conflicts_are_reported_not_written(isolated):
    reg = f"file://{isolated / 'registry'}"
    c = PackageClient(TC, registry=reg)
    publish(c, make_package(isolated / "src", "motor", "1.0.0"))
    publish(c, make_package(isolated / "src", "motor", "2.0.0"))
    publish(c, make_package(isolated / "src", "left", "1.0.0", dependencies={"motor": "^1.0"}))
    publish(c, make_package(isolated / "src", "right", "1.0.0", dependencies={"motor": "^2.0"}))
    app = isolated / "app"
    app.mkdir()
    pc = PackageClient(TC, str(app), registry=reg)
    pc.init("app")
    pc.add("left")
    m = pc.manifest()
    m["dependencies"]["right"] = "^1.0"
    (app / "tulpa.json").write_text(json.dumps(m))
    text = packages.conflict_text(pc.resolve().data)
    assert text and "motor" in text
    with pytest.raises(PackageError) as e:
        pc.install()
    assert "motor" in str(e.value)


@needs_tulpa
def test_publish_preview_validates_and_publish_needs_yes(isolated):
    reg = f"file://{isolated / 'registry'}"
    c = PackageClient(TC, registry=reg)
    d = make_package(isolated / "src", "widget", "0.1.0", src="fn add(a, b) { a + b }\n")
    (d / "README.md").unlink()
    (d / "tests").mkdir()
    (d / "tests" / "add_test.rav").write_text('from "../main" import add\n'
                                              "define_test!(adds, { assert_eq!(add(1, 2), 4) })\n")
    l = c.publish_preview(str(d)).data
    assert any("README" in p for p in l["problems"])
    assert any("tests failed" in p for p in l["problems"])
    with pytest.raises(PackageError):
        c.publish(str(d))
    (d / "README.md").write_text("# widget\n\nAdds numbers, carefully, for the IDE tests.\n")
    (d / "tests" / "add_test.rav").write_text('from "../main" import add\n'
                                              "define_test!(adds, { assert_eq!(add(1, 2), 3) })\n")
    l = c.publish_preview(str(d)).data
    assert l["problems"] == [] and l["tests"]["passed"] is True
    assert c.search("widget").data == []          # preview never uploads
    # the CLI itself refuses to publish without confirmation when there's no terminal
    r = TC.run("pkg", "publish", cwd=str(d), extra_env={"TULPA_REGISTRY": reg})
    assert r.returncode != 0 and "confirmation" in (r.stderr + r.stdout)
    c.publish(str(d))
    assert c.search("widget").data[0]["name"] == "widget"


@needs_tulpa
def test_http_mock_registry_and_offline_cache(serve):
    url, proc = serve
    c = PackageClient(TC, registry=url)
    c.set_profile(handle="dev-one")
    publish(c, make_package(Path(os.environ["TULPA_CACHE"]).parent / "src", "radio", "1.0.0"))
    assert c.search("radio").data[0]["owner_handles"] == ["dev-one"]
    assert c.info("radio").offline is False
    c.docs("radio", "1.0.0")
    proc.kill()
    proc.wait()
    r = c.info("radio")
    assert r.offline and r.data["name"] == "radio"
    assert c.search("radio").offline
    with pytest.raises(PackageError) as e:
        c.info("never-fetched")
    assert e.value.offline
    with pytest.raises(PackageError) as e:
        c.set_profile(handle="x-y")
    assert "unreachable" in str(e.value)


def test_missing_or_old_toolchain_is_explained():
    assert "wasn't found" in PackageClient(None).available()


def test_json_payload_and_helpers():
    assert packages._json_payload('  installing…\n{"a": 1}\n') == {"a": 1}
    assert packages._json_payload("[1, 2]") == [1, 2]
    assert packages.human_count(1500) == "1.5k" and packages.human_count(2_000_000) == "2M"
    assert packages.human_count(None) == "0"
    rows = packages.installed_rows(
        [{"name": "b", "current": "1.0.0", "wanted": "1.2.0", "latest": "2.0.0"},
         {"name": "a", "current": "1.0.0", "wanted": "1.0.0", "latest": "1.0.0", "direct": False}],
        {"dependencies": {"b": "^1.0"}})
    assert [r["name"] for r in rows] == ["b", "a"]
    assert rows[0]["update"] and rows[0]["major"] and not rows[1]["update"]
    assert packages.conflict_text({"ok": False, "error": "x"}) == "x"
    assert packages.conflict_text({"ok": True}) is None


# --------------------------------------------------------------------------- widgets (fake client)
class FakeClient:
    """Stands in for PackageClient; records calls."""

    def __init__(self, project=None, offline=False, fail=None):
        self.project = project
        self.calls = []
        self.offline = offline
        self.fail = fail or {}
        self.deps = {"servo-kit": "^1.0.0", "pinned-one": "=0.3.0"}

    def _r(self, name, data):
        self.calls.append(name)
        if name in self.fail:
            raise PackageError(self.fail[name], offline=self.offline)
        return Result(data, self.offline)

    def available(self):
        return None

    def has_project(self):
        return self.project is not None

    def manifest(self):
        return {"name": "app", "dependencies": dict(self.deps)} if self.project else {}

    def search(self, q="", sort="downloads", kind="", author="", tag="", category="", offline=False):
        self.calls.append(("search", q, sort, kind, author))
        rows = [{"name": "servo-kit", "latest": "2.0.0", "owner_handles": ["LoQiseaking69"], "downloads": 1200,
                 "description": "Servo helpers", "license": "Apache-2.0", "owners": ["ab" * 32]},
                {"name": "lidar", "latest": "0.4.0", "owners": ["cd" * 32], "downloads": 5, "description": "LiDAR"}]
        return Result([r for r in rows if not q or q in r["name"]], self.offline)

    def info(self, name, offline=False):
        return self._r("info", {
            "name": name, "description": "Servo helpers", "license": "Apache-2.0", "kind": "robotics",
            "downloads": 42, "owner_profiles": [{"key": "ab" * 32, "handle": "LoQiseaking69", "verified": False}],
            "versions": [
                {"version": "1.0.0", "channel": "stable", "published": 1, "platforms": ["desktop"], "capabilities": [],
                 "deps": {}, "tulpa": ">=3.6"},
                {"version": "2.0.0", "channel": "stable", "published": 2, "platforms": ["desktop", "android"],
                 "capabilities": ["hw"], "deps": {"pid-utils": "^0.3"}, "tulpa": ">=3.6"}]})

    def docs(self, name, version=None, offline=False):
        return self._r("docs", {"readme": "# servo-kit\n\nHello **world**", "changelog": "## 2.0.0\n- big",
                                "license_text": "Apache License", "api": [{"signature": "fn go()", "doc": "Goes."}],
                                "examples": []})

    def author(self, ident, offline=False):
        return self._r("author", {"handle": "LoQiseaking69", "display_name": "Ant", "key": "ab" * 32,
                                  "total_downloads": 1205, "verified": False,
                                  "package_summaries": [{"name": "servo-kit", "latest": "2.0.0", "downloads": 1200}]})

    def whoami(self):
        return self._r("whoami", {"key": "ab" * 32, "registry": "file:///r", "profile": {"handle": "LoQiseaking69"}})

    def outdated(self, offline=False):
        return self._r("outdated", [
            {"name": "servo-kit", "current": "1.0.0", "wanted": "1.2.0", "latest": "2.0.0", "pinned": False},
            {"name": "pinned-one", "current": "0.3.0", "wanted": "0.3.0", "latest": "0.4.0", "pinned": True},
            {"name": "transitive", "current": "1.0.0", "wanted": "1.0.0", "latest": "1.0.0", "pinned": False}])

    def resolve(self):
        return self._r("resolve", {"ok": False, "error": "left 1.0.0 needs motor ^1.0; right 1.0.0 needs motor ^2.0"})

    def add(self, name, req=None):
        return self._r(f"add {name} {req}", "added")

    def remove(self, name):
        return self._r(f"remove {name}", "removed")

    def update(self, name=None):
        return self._r(f"update {name}", "updated")

    def pin(self, name, version=None):
        return self._r(f"pin {name} {version}", "pinned")

    def unpin(self, name):
        return self._r(f"unpin {name}", "unpinned")

    def install(self, offline=False):
        return self._r("install", "installed")

    def init(self, name=None):
        return self._r("init", "created")

    def set_profile(self, **fields):
        return self._r(f"profile {sorted(fields.items())}", "ok")

    def publish_preview(self, d, run_tests=True):
        ready = getattr(self, "ready", True)
        return self._r("preview", {
            "name": "servo-kit", "version": "2.1.0", "registry": "file:///r", "readme": "# servo-kit",
            "publisher": {"key": "ab" * 32, "handle": "LoQiseaking69"}, "tests": {"ran": run_tests, "passed": True,
                                                                               "summary": "total: 3 passed, 0 failed"},
            "problems": [] if ready else ["add a README.md"], "warnings": ["no \"authors\" in tulpa.json"],
            "files": ["main.rav"], "size": 10})

    def publish(self, d, run_tests=True):
        return self._r("publish", "published servo-kit 2.1.0 (stable channel) to file:///r")


@pytest.fixture
def jobs(qtbot):
    from gui.ide.packages_panel import Jobs
    return Jobs(synchronous=True)


def test_browse_lists_sorts_and_filters_by_author(qtbot, jobs):
    from gui.ide.packages_panel import PackagesView
    c = FakeClient()
    v = PackagesView(lambda: c, jobs)
    qtbot.addWidget(v)
    v.show_section("browse")
    assert v.results.count() == 2
    assert "@LoQiseaking69" in v.results.item(0).text() and "1.2k" in v.results.item(0).text()
    v.sort.setCurrentIndex(v.sort.findData("recent"))
    assert c.calls[-1][2] == "recent"
    v.query.setText("@LoQiseaking69 servo")
    v.search()
    assert c.calls[-1][1:5] == ("servo", "recent", "", "LoQiseaking69")
    opened = []
    v.open_package.connect(opened.append)
    v._open_item(v.results.item(0))
    assert opened == ["servo-kit"]


def test_offline_and_error_banners(qtbot, jobs):
    from gui.ide.packages_panel import PackagesView
    c = FakeClient(offline=True)
    v = PackagesView(lambda: c, jobs)
    qtbot.addWidget(v)
    v.show_section("browse")
    assert v.banner.kind == "offline" and "cached" in v.banner.label.text()
    c2 = FakeClient(offline=True, fail={"whoami": "registry https://x is unreachable (connection refused)"})
    v2 = PackagesView(lambda: c2, jobs)
    qtbot.addWidget(v2)
    v2.show_section("publish")
    assert v2.banner.kind == "offline" and "unreachable" in v2.banner.label.text()
    assert v2.banner.button.isVisibleTo(v2)  # Retry


def test_installed_shows_updates_pins_and_conflicts(qtbot, jobs, tmp_path, monkeypatch):
    from gui.ide.packages_panel import PackagesView
    (tmp_path / "tulpa.json").write_text("{}")
    (tmp_path / "tulpa.lock").write_text("{}")
    c = FakeClient(project=str(tmp_path))
    v = PackagesView(lambda: c, jobs)
    qtbot.addWidget(v)
    v.show_section("installed")
    assert v.inst.topLevelItemCount() == 3
    items = {v.inst.topLevelItem(i).data(0, 0x0100)["name"]: v.inst.topLevelItem(i) for i in range(3)}
    first = items["servo-kit"]
    assert first.text(0) == "servo-kit" and first.text(2).startswith("↑ 1.2.0") and "latest 2.0.0" in first.text(2)
    pinned = [v.inst.topLevelItem(i) for i in range(3) if "📌" in v.inst.topLevelItem(i).text(0)]
    assert len(pinned) == 1
    assert "(dependency)" in v.inst.topLevelItem(2).text(0)
    assert "1 update available" in v.inst_summary.text()
    assert v.conflicts.isVisibleTo(v) and "motor" in v.conflicts.text()
    v._mutate("update", "servo-kit")
    v._mutate("pin", "servo-kit")
    v._mutate("unpin", "pinned-one")
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    v._mutate("remove", "servo-kit")             # declined: nothing runs
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    v._mutate("remove", "servo-kit")
    ops = [x for x in c.calls if isinstance(x, str) and x.split()[0] in ("update", "pin", "unpin", "remove")]
    assert ops == ["update servo-kit", "pin servo-kit None", "unpin pinned-one", "remove servo-kit"]


def test_no_project_offers_init(qtbot, jobs, tmp_path):
    from gui.ide.packages_panel import PackagesView
    c = FakeClient(project=None)
    c.project = None
    v = PackagesView(lambda: c, jobs)
    qtbot.addWidget(v)
    v.show_section("installed")
    assert v.no_project.isVisibleTo(v) and not v.inst.isVisibleTo(v)


def test_package_detail_renders_and_acts(qtbot, jobs, tmp_path):
    from gui.ide.packages_panel import PackageDetail
    (tmp_path / "tulpa.json").write_text("{}")
    c = FakeClient(project=str(tmp_path))
    w = PackageDetail("servo-kit", lambda: c, jobs)
    qtbot.addWidget(w)
    meta = w.meta.text()
    assert "Apache-2.0" in meta and "@LoQiseaking69" in meta and "android" in meta and "hw" in meta
    assert "Hello" in w.readme.toPlainText() and "big" in w.changelog.toPlainText()
    assert w.versions.rowCount() == 2 and w.versions.item(0, 0).text() == "2.0.0"
    assert w.deps.topLevelItem(0).text(0) == "pid-utils"
    assert "fn go()" in w.api.toPlainText() and "Apache License" in w.license.toPlainText()
    assert w.add_btn.text() == "Update" and w.remove_btn.isVisibleTo(w)
    w.version_pick.setCurrentIndex(w.version_pick.findData("1.0.0"))
    w._install()                                # installed + explicit version = pin to it
    assert "pin servo-kit 1.0.0" in c.calls
    authors = []
    w.open_author.connect(authors.append)
    w._link("author:LoQiseaking69")
    assert authors == ["LoQiseaking69"]


def test_author_page(qtbot, jobs):
    from gui.ide.packages_panel import AuthorPage
    c = FakeClient()
    w = AuthorPage("LoQiseaking69", lambda: c, jobs)
    qtbot.addWidget(w)
    assert "@LoQiseaking69" in w.head.text() and "Ant" in w.head.text()
    assert w.list.count() == 1 and w.title_for_tab() == "👤 @LoQiseaking69"


def test_publish_dialog_previews_and_always_confirms(qtbot, jobs):
    from gui.ide.packages_panel import PublishDialog
    c = FakeClient()
    asked = []
    answer = {"v": False}

    def confirm(text):
        asked.append(text)
        return answer["v"]
    d = PublishDialog("/pkg", c, jobs, confirm=confirm)
    qtbot.addWidget(d)
    d.check()
    assert d.publish_btn.isEnabled()
    texts = [d.checks.item(i).text() for i in range(d.checks.count())]
    assert any("tests: total: 3 passed" in t for t in texts) and any(t.startswith("!") for t in texts)
    d._publish()                                  # declined
    assert asked and "permanent" in asked[0] and "@LoQiseaking69" in asked[0]
    assert "publish" not in c.calls
    answer["v"] = True
    got = []
    d.published.connect(lambda n, v: got.append((n, v)))
    d._publish()
    assert "publish" in c.calls and got == [("servo-kit", "2.1.0")]
    # a package with problems can't be published at all
    c2 = FakeClient()
    c2.ready = False
    d2 = PublishDialog("/pkg", c2, jobs, confirm=lambda t: True)
    qtbot.addWidget(d2)
    d2.check()
    assert not d2.publish_btn.isEnabled()
    d2._publish()
    assert "publish" not in c2.calls


@needs_tulpa
def test_view_end_to_end_with_real_toolchain(qtbot, jobs, isolated):
    """The side bar view driving the real `tulpa pkg` against a local registry."""
    from gui.ide.packages_panel import PackagesView, PublishDialog
    reg = f"file://{isolated / 'registry'}"
    app = isolated / "app"
    app.mkdir()
    c = PackageClient(TC, str(app), registry=reg)
    c.set_profile(handle="LoQiseaking69")
    pkg = make_package(isolated / "src", "e2e-kit", "1.0.0")
    d = PublishDialog(str(pkg), c, jobs, confirm=lambda t: True)
    qtbot.addWidget(d)
    d.check()
    assert d.publish_btn.isEnabled(), [d.checks.item(i).text() for i in range(d.checks.count())]
    d._publish()
    v = PackagesView(lambda: c, jobs)
    qtbot.addWidget(v)
    v.show_section("browse")
    assert v.results.count() == 1 and "@LoQiseaking69" in v.results.item(0).text()
    v.show_section("installed")
    v._mutate("init", None)
    v._results_menu  # (context menus are exercised through _mutate)
    v._mutate("add", "e2e-kit")
    v.refresh_installed()
    assert v.inst.topLevelItemCount() == 1 and v.inst.topLevelItem(0).text(1) == "1.0.0"


def test_packages_view_in_the_ide_window(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("mujoco")
    from PySide6.QtCore import QSettings
    for fmt in (QSettings.NativeFormat, QSettings.IniFormat):
        QSettings.setPath(fmt, QSettings.UserScope, str(tmp_path))
    monkeypatch.delenv("TULPA_AI_API_KEY", raising=False)
    from gui.ide.window import IdeWindow
    root = Path(__file__).resolve().parents[1]
    w = IdeWindow(project=str(root / "workspace" / "kestrel"))
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    try:
        assert "packages" in w.activity.buttons
        w.activity.buttons["packages"].click()
        assert w.sidebar.stack.currentWidget() is w.packages and w.d_side.windowTitle() == "Packages"
        fake = FakeClient()
        w.package_client = lambda: fake
        w.packages._client_fn = lambda: fake
        w.open_package("servo-kit")
        assert w.tabs.tabText(w.tabs.currentIndex()) == "📦 servo-kit"
        n = w.tabs.count()
        w.open_package("servo-kit")                 # re-focuses, doesn't duplicate
        assert w.tabs.count() == n
        w.open_author("LoQiseaking69")
        assert w.tabs.currentWidget().pkg_tab == ("author", "LoQiseaking69")
    finally:
        w.pkg_jobs.wait()
        w.ai.shutdown()
        w.search.shutdown()


# --------------------------------------------------------------------------- paid packages
def test_price_helpers_match_the_registry_rules():
    assert packages.price_label(250) == "$2.50" and packages.price_label(123456) == "$1,234.56"
    assert packages.price_label(None) == "" and packages.price_label(0) == ""
    assert packages.check_price("2.5") is None and packages.check_price("$3") is None
    assert packages.check_price("") is None                          # blank = free
    assert "between $0.50 and $3.00" in packages.check_price("3.01")
    assert "between $0.50 and $3.00" in packages.check_price("0.49")
    assert "isn't a USD amount" in packages.check_price("1.234")
    assert packages.check_price("10", bundle=True) is None
    assert "between $0.50 and $10.00" in packages.check_price("10.01", bundle=True)
    assert packages.check_price("", bundle=True) == "a bundle needs a price"
    assert "10%" in packages.fee_text({"fee_percent": 10, "trailing_90d_cents": 150000,
                                       "next_tier": {"at_cents": 1000000, "fee_percent": 5}})
    assert "15%" in packages.fee_text({})


class PaidClient(FakeClient):
    """A paid package (servo-pro, $2.50) and a HermiTech checkout."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.paid = False
        self.owned_ = False

    def info(self, name, offline=False):
        r = super().info(name, offline)
        r.data["price_cents"] = 250
        return r

    def owns(self, name):
        self.calls.append(f"owns {name}")
        return self.owned_

    def buy(self, name, bundle=False):
        return self._r(f"buy {name}", {"url": "https://checkout.stripe.test/cs_1", "session": "cs_1",
                                       "price_cents": 250, "owned": False})

    def claim(self, name, session, bundle=False):
        return self._r(f"claim {name} {session}", {"paid": self.paid})

    def sells(self):
        return True

    def seller_status(self):
        return self._r("seller", {"eligible": True, "plan": "developer-pro", "account": "acct_1", "cert": {"v": 1},
                                  "fee_percent": 15, "trailing_90d_cents": 0,
                                  "next_tier": {"at_cents": 100000, "fee_percent": 10}})

    def seller_link(self):
        self.calls.append("seller link")
        return "https://hermi-tech-web.vercel.app/pages/portal/?sell=abc"

    def entitlements(self, restore=False):
        return self._r(f"entitlements {restore}", {"entitlements": [{"item": "pkg:servo-pro"}], "restored": 1})

    def bundle_publish(self, name, pkgs, price, title="", description=""):
        return self._r(f"bundle {name} {','.join(pkgs)} {price}", "ok")


def test_paid_package_page_buys_then_installs(qtbot, jobs, tmp_path, monkeypatch):
    from gui.ide import packages_panel as pp
    opened = []
    monkeypatch.setattr(pp, "_open_url", opened.append)
    (tmp_path / "tulpa.json").write_text("{}")
    c = PaidClient(project=str(tmp_path))
    c.deps = {}
    w = pp.PackageDetail("servo-pro", lambda: c, jobs)
    qtbot.addWidget(w)
    assert "$2.50" in w.meta.text() and "owns servo-pro" in c.calls
    assert w.buy_btn.isVisibleTo(w) and w.buy_btn.text() == "Buy $2.50"
    assert not w.add_btn.isVisibleTo(w) and not w.paid_btn.isVisibleTo(w)
    w._buy()
    assert opened == ["https://checkout.stripe.test/cs_1"] and w.paid_btn.isVisibleTo(w)
    w._claim()                                    # not paid yet: still locked
    assert "claim servo-pro cs_1" in c.calls and w.buy_btn.isVisibleTo(w)
    c.paid = True
    w._claim()
    assert w.owned and not w.buy_btn.isVisibleTo(w) and w.add_btn.isVisibleTo(w)
    w._install()
    assert "add servo-pro None" in c.calls


def test_owned_paid_package_installs_directly(qtbot, jobs, tmp_path):
    from gui.ide.packages_panel import PackageDetail
    (tmp_path / "tulpa.json").write_text("{}")
    c = PaidClient(project=str(tmp_path))
    c.owned_ = True
    w = PackageDetail("servo-pro", lambda: c, jobs)
    qtbot.addWidget(w)
    assert not w.buy_btn.isVisibleTo(w) and w.add_btn.isVisibleTo(w)


def test_sell_panel_status_setup_restore_and_bundles(qtbot, jobs, monkeypatch):
    from gui.ide import packages_panel as pp
    opened = []
    monkeypatch.setattr(pp, "_open_url", opened.append)
    c = PaidClient()
    v = pp.PackagesView(lambda: c, jobs)
    qtbot.addWidget(v)
    v.refresh_seller()
    assert "developer-pro" in v.seller_info.text() and "15%" in v.seller_info.text()
    v._seller_setup()
    assert opened == ["https://hermi-tech-web.vercel.app/pages/portal/?sell=abc"]
    v._restore_purchases()
    assert "entitlements True" in c.calls and "Restored 1" in v.banner.label.text()
    v.bundle_name.setText("servo-kit")
    v.bundle_pkgs.setText("servo-pro, servo-extras")
    v.bundle_price.setText("12.00")
    v._publish_bundle()                           # over the $10 cap: refused before calling tulpa
    assert not any(str(x).startswith("bundle") for x in c.calls)
    v.bundle_price.setText("7.99")
    v._publish_bundle()
    assert "bundle servo-kit servo-pro,servo-extras 7.99" in c.calls


def test_search_results_show_prices(qtbot, jobs):
    from gui.ide.packages_panel import PackagesView

    class C(FakeClient):
        def search(self, *a, **k):
            r = super().search(*a, **k)
            r.data[0]["price_cents"] = 199
            return r
    v = PackagesView(lambda: C(), jobs)
    qtbot.addWidget(v)
    v.search()
    assert v.results.item(0).text().splitlines()[1].startswith("$1.99")


class _HeldJobs:
    """Jobs that hold every submission until released, to run callbacks out of order."""

    def __init__(self):
        self.held = []

    def submit(self, fn, ok=None, err=None):
        self.held.append((fn, ok, err))

    def run(self, i):
        fn, ok, err = self.held[i]
        try:
            v = fn()
        except Exception as e:  # noqa: BLE001 - mirrors Jobs
            err and err(e)
        else:
            ok and ok(v)


def test_stale_ownership_read_does_not_undo_a_purchase(qtbot, tmp_path):
    from gui.ide.packages_panel import PackageDetail
    (tmp_path / "tulpa.json").write_text("{}")
    c = PaidClient(project=str(tmp_path))
    j = _HeldJobs()
    w = PackageDetail("servo-pro", lambda: c, j)
    qtbot.addWidget(w)
    j.run(0)                                      # the page's info load submits the ownership read
    read = len(j.held) - 1
    w._set_owned(True)                            # a claim lands first
    j.run(read)                                   # then the older read (owns -> False) finishes
    assert w.owned and w.add_btn.isVisibleTo(w)


def test_failed_ownership_read_shows_retry(qtbot, jobs, tmp_path):
    from gui.ide.packages_panel import PackageDetail
    from tulpa_bridge.packages import PackageError

    class Broken(PaidClient):
        def owns(self, name):
            raise PackageError("timed out")
    (tmp_path / "tulpa.json").write_text("{}")
    w = PackageDetail("servo-pro", lambda: Broken(project=str(tmp_path)), jobs)
    qtbot.addWidget(w)
    assert "timed out" in w.banner.label.text() and w.banner.button.text() == "Retry"


def test_owns_raises_when_entitlements_cannot_be_read():
    from tulpa_bridge.packages import PackageClient, PackageError

    class C(PackageClient):
        def entitlements(self, restore=False):
            raise PackageError("timed out")
    with pytest.raises(PackageError):
        C.__new__(C).owns("servo-pro")


def test_restore_rechecks_open_pages_and_bundle_title_is_captured(qtbot, jobs, tmp_path):
    from gui.ide import packages_panel as pp
    (tmp_path / "tulpa.json").write_text("{}")
    c = PaidClient(project=str(tmp_path))
    page = pp.PackageDetail("servo-pro", lambda: c, jobs)
    v = pp.PackagesView(lambda: c, jobs)
    qtbot.addWidget(page)
    qtbot.addWidget(v)
    assert not page.owned
    v.purchases_changed.connect(page.recheck_owned)   # what the IDE window wires for open tabs
    c.owned_ = True
    v._restore_purchases()
    assert page.owned and page.add_btn.isVisibleTo(page)

    titles = []
    c.bundle_publish = lambda name, pkgs, price, title="", description="": titles.append(title) or c._r("bundle", "ok")
    hj = _HeldJobs()
    v.jobs = hj
    v.bundle_name.setText("servo-kit")
    v.bundle_pkgs.setText("servo-pro, servo-extras")
    v.bundle_price.setText("7.99")
    v.bundle_title.setText("Servo kit")
    v._publish_bundle()
    v.bundle_title.setText("edited while queued")
    hj.run(0)
    assert titles == ["Servo kit"]
