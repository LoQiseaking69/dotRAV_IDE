"""Activity bar, side bar, Tulpa AI column and layout persistence in the real IDE window."""

from pathlib import Path

import pytest

pytest.importorskip("mujoco")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    # QSettings(org, app) uses the native format; on Linux/macOS CI that is a file we can redirect
    for fmt in (QSettings.NativeFormat, QSettings.IniFormat):
        QSettings.setPath(fmt, QSettings.UserScope, str(tmp_path))
    monkeypatch.delenv("TULPA_AI_API_KEY", raising=False)
    from gui.ide.window import IdeWindow
    w = IdeWindow(project=str(ROOT / "workspace" / "kestrel"))
    qtbot.addWidget(w)
    w.resize(1500, 900)
    w.show()
    qtbot.waitExposed(w)
    yield w
    w.ai.shutdown()
    w.search.shutdown()


def test_activity_bar_drives_side_bar(window, qtbot):
    a = window.activity
    assert set(a.buttons) >= {"explorer", "search", "run", "sim", "ai", "panel", "settings"}
    assert window.d_side.isVisible() and a.current == "explorer"
    a.buttons["search"].click()
    assert a.current == "search" and window.sidebar.stack.currentWidget() is window.search
    a.buttons["search"].click()                       # clicking the active view collapses
    assert not window.d_side.isVisible() and a.current is None
    a.buttons["run"].click()                          # any view re-opens it
    assert window.d_side.isVisible() and window.sidebar.stack.currentWidget() is window.runpanel
    assert window.runpanel.configs.count() == window.config_combo.count()


def test_ai_column_is_collapsible(window, qtbot):
    assert window.d_ai.isVisible() and window.activity.buttons["ai"].isChecked()
    # the chat sits to the right of the simulator column
    assert window.d_ai.geometry().left() >= window.d_sim.geometry().right()
    window.toggle_ai()
    assert not window.d_ai.isVisible() and not window.activity.buttons["ai"].isChecked()
    window.activity.buttons["ai"].click()
    assert window.d_ai.isVisible()
    window.ai.collapse_requested.emit()
    assert not window.d_ai.isVisible()


def test_toggles_and_layout_persist(window, qtbot, tmp_path):
    window.activity.buttons["panel"].click()
    assert not window.d_console.isVisible()
    window.toggle_panel()
    assert window.d_console.isVisible()
    window.toggle_ai()
    window._save_layout()
    from gui.ide.window import IdeWindow
    w2 = IdeWindow(project=str(ROOT / "workspace" / "kestrel"))
    qtbot.addWidget(w2)
    w2.show()
    qtbot.waitExposed(w2)
    assert not w2.d_ai.isVisible() and not w2.activity.buttons["ai"].isChecked()
    w2.reset_layout()
    assert w2.d_ai.isVisible() and w2.d_side.isVisible()
    w2.ai.shutdown()
    w2.search.shutdown()


def test_ai_context_and_apply(window, tmp_path):
    ed = window.editor()
    assert ed is not None
    c = window._ai_context()
    assert c["file"] == ed.path and c["text"] == ed.toPlainText() and c["project_name"]
    assert any(p.endswith("main.rav") for p in c["open_files"])
    before = ed.toPlainText()
    assert window._ai_apply(Path(ed.path).resolve(), "print(1)\n")
    assert ed.toPlainText() == "print(1)\n" and ed.document().isModified()
    ed.undo()
    assert ed.toPlainText() == before
    ed.document().setModified(False)


def test_first_launch_is_centred_with_margin(window, qtbot):
    from PySide6.QtGui import QGuiApplication
    window.settings.remove("window/geometry")
    window.place_centered()
    avail = (QGuiApplication.screenAt(window.frameGeometry().center()) or QGuiApplication.primaryScreen()).availableGeometry()
    g = window.frameGeometry()
    assert avail.contains(g)
    left, right = g.left() - avail.left(), avail.right() - g.right()
    top, bottom = g.top() - avail.top(), avail.bottom() - g.bottom()
    assert abs(left - right) <= 2 and abs(top - bottom) <= 2          # centred
    if avail.width() >= 1280:
        assert left >= avail.width() * 0.05 and top >= avail.height() * 0.05   # visible margin
    assert g.width() <= window.MAX_SIZE[0] + 16


def test_offscreen_saved_geometry_is_recentred(window, qtbot):
    window.move(-20000, -20000)
    assert not window._on_a_screen()
    window.place_centered()
    assert window._on_a_screen()


def test_window_fits_small_screens(window, qtbot):
    # never wider than a 1024×768 screen, whatever is open
    hint = window.minimumSizeHint()
    assert hint.width() <= 1024 and hint.height() <= 700
    from PySide6.QtCore import QRect

    class Small:                                        # a 1280×800 laptop / VM screen
        def availableGeometry(self):
            return QRect(0, 0, 1280, 760)

    window._target_screen = lambda: Small()
    window.reset_layout()
    qtbot.wait(50)
    assert window.isMaximized()
    assert not window._sim_shown()                      # simulator starts closed: one click away
    assert window.d_ai.isVisible()                      # Tulpa AI stays open
    assert window.activity.buttons["sim"].isChecked() is False
    window._activity_toggle("sim", True)                # and opens from the activity bar
    assert window._sim_shown()


def test_help_menu_offers_loqi(window, qtbot, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QDesktopServices
    from gui.ide import loqi
    help_menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "&Help")
    texts = [a.text() for a in help_menu.actions()]
    assert "LoQi Workspace && Plans…" in texts and "Get HermiTech Support…" in texts
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda u: opened.append(u.toString()) or True))
    QTimer.singleShot(0, lambda: window._loqi_box.buttons()[0].click())
    window.show_loqi()
    assert "$15/mo" in window._loqi_box.text()
    assert opened == [loqi.DEFAULT_LOQI_URL + "/settings"]
