""".RAV IDE main window — Tulpa editor + MuJoCo simulator in one workspace."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence, QPixmap, QTextCursor
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog,
                               QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSlider, QTabWidget, QTextBrowser,
                               QToolBar, QToolButton, QVBoxLayout, QWidget)

from gui.ide import loqi, theme
from gui.ide.activity import ActivityBar, RunPanel, SearchPanel, SideBar, explorer_page
from gui.ide.editor import CodeEditor, FindBar
from gui.ide.machine_view import MachinesView
from gui.ide.panels import (Console, CsvView, NetworkPanel, OutlinePanel, ProblemsPanel, ProjectTree,
                            ProofsPanel, parse_location)
from gui.ide.plots import TelemetryPanel
from gui.ide.run_manager import KINDS, RunConfig, RunManager
from gui.ide.vcd_view import VcdViewer
from tulpa_bridge import telemetry as tlm
from tulpa_bridge import toolchain

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"
from gui.ide import userdata  # noqa: E402
NEW_FILE = '''# New Tulpa program
#   Run ▸ Run (F5)  ·  Run ▸ Run in Simulator (Shift+F5) connects cosim::connect() to the model

fn main() {
    let sim = cosim::connect()
    let o = sim.reset()
    print(f"model has {sim.info().nu} actuators")
    for k in 0..200 {
        o = sim.step([0.0; len(o.ctrl)], 5)
        tlm::plot("com_z", o.com[2], o.time)
    }
}

main()
'''


class _Bridge(QWidget):
    """Re-emits LSP callbacks (reader thread) on the GUI thread."""
    diagnostics = Signal(str, list)
    symbols = Signal(str, list)


class WelcomePage(QScrollArea):
    open_project = Signal(str)
    action = Signal(str)

    def __init__(self, projects: list[dict], recent: list[str], tc_text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        body.setObjectName("welcomeBody")
        body.setStyleSheet(f"QWidget#welcomeBody {{ background:{theme.BG1}; }}")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(60, 40, 60, 40)
        lay.setSpacing(18)
        hero = QHBoxLayout()
        logo = QLabel()
        pm = QPixmap(str(ASSETS / "logo" / "ravide-mark-256.png"))
        if not pm.isNull():
            logo.setPixmap(pm.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        hero.addWidget(logo)
        txt = QVBoxLayout()
        t = QLabel(".RAV IDE")
        t.setObjectName("heroTitle")
        s = QLabel("Simulation suite & IDE for Tulpa — write robot software with units, contracts and "
                   "state machines, then fly it against MuJoCo physics, RTL models and real hardware.")
        s.setObjectName("heroSub")
        s.setWordWrap(True)
        tcl = QLabel(tc_text)
        tcl.setStyleSheet(f"color:{theme.CYAN_DIM}; font-family:monospace;")
        txt.addWidget(t)
        txt.addWidget(s)
        txt.addWidget(tcl)
        hero.addLayout(txt, 1)
        lay.addLayout(hero)
        acts = QHBoxLayout()
        for label, key, primary in [("Open Kestrel project", "kestrel", True), ("Open Gym classics", "gym", False),
                                    ("Open Autonomy lab", "autonomy", False),
                                    ("Open Firmware VM lab", "firmware_vm", False),
                                    ("Open Morty (legacy)", "morty", False),
                                    ("New Tulpa file", "new", False),
                                    ("Open folder…", "folder", False), ("Open model…", "model", False),
                                    ("New firmware project…", "firmware", False), ("Language guide", "guide", False)]:
            b = QPushButton(label)
            if primary:
                b.setObjectName("primary")
            b.clicked.connect(lambda _=False, k=key: self.action.emit(k))
            acts.addWidget(b)
        acts.addStretch()
        lay.addLayout(acts)
        h = QLabel("PROJECTS")
        h.setObjectName("sectionTitle")
        lay.addWidget(h)
        grid = QGridLayout()
        grid.setSpacing(14)
        for i, p in enumerate(projects):
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            name = QLabel(p.get("name", "?"))
            name.setStyleSheet("font-size:16px; font-weight:700;")
            desc = QLabel(p.get("description", ""))
            desc.setWordWrap(True)
            desc.setStyleSheet(f"color:{theme.MUTED};")
            btn = QPushButton("Open")
            btn.clicked.connect(lambda _=False, d=p["dir"]: self.open_project.emit(d))
            cl.addWidget(name)
            cl.addWidget(desc)
            cl.addWidget(btn, alignment=Qt.AlignLeft)
            grid.addWidget(card, i // 2, i % 2)
        lay.addLayout(grid)
        if recent:
            h2 = QLabel("RECENT")
            h2.setObjectName("sectionTitle")
            lay.addWidget(h2)
            for r in recent[:8]:
                b = QPushButton(r)
                b.setStyleSheet("text-align:left; border:none; color:%s;" % theme.CYAN_DIM)
                b.clicked.connect(lambda _=False, f=r: self.action.emit("file:" + f))
                lay.addWidget(b)
        lay.addStretch()
        self.setWidget(body)

    @property
    def title(self) -> str:
        return "Welcome"


class SimPanel(QWidget):
    """3-D viewport + live sim readouts + disturbance buttons."""

    def __init__(self, simulation, runs: RunManager, parent=None) -> None:
        super().__init__(parent)
        from gui.object_renderer import ObjectRenderer
        self.simulation, self.runs = simulation, runs
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.view = ObjectRenderer(simulation)
        self.view.setMinimumSize(280, 200)
        lay.addWidget(self.view, 1)
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 6, 8, 6)
        self.status = QLabel("idle")
        self.status.setStyleSheet(f"color:{theme.MUTED}; font-family:monospace;")
        bar.addWidget(self.status, 1)
        self.cam = QComboBox()
        self.cam.addItem("Free camera", None)
        self.cam.currentIndexChanged.connect(lambda _: self.view.set_camera(self.cam.currentData()))
        bar.addWidget(self.cam)
        frame = QPushButton("⌖ Frame")
        frame.setToolTip("Frame the model (or double-click the viewport)")
        frame.clicked.connect(lambda: (self.cam.setCurrentIndex(0), self.view.frame_model()))
        bar.addWidget(frame)
        lay.addLayout(bar)
        # shove controls: label + a 2×2 pad, so the column stays narrow enough for small screens
        push = QHBoxLayout()
        push.setContentsMargins(8, 0, 8, 8)
        push.addWidget(QLabel("Shove pelvis:"), 0, Qt.AlignTop)
        pad = QGridLayout()
        pad.setHorizontalSpacing(4)
        pad.setVerticalSpacing(4)
        for i, (label, f) in enumerate([("◀ back", (-120, 0, 0)), ("fwd ▶", (120, 0, 0)),
                                        ("▲ left", (0, 130, 0)), ("right ▼", (0, -130, 0))]):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, f=f: self._push(f))
            pad.addWidget(b, i // 2, i % 2)
        push.addLayout(pad)
        push.addStretch()
        lay.addLayout(push)
        simulation.model_loaded.connect(self._cams)
        runs.sim_frame.connect(self._frame)

    def _cams(self, _info) -> None:
        import mujoco
        self.cam.blockSignals(True)
        self.cam.clear()
        self.cam.addItem("Free camera", None)
        m = self.simulation.engine.model
        for i in range(m.ncam):
            n = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_CAMERA, i)
            if n:
                self.cam.addItem(n, n)
        self.cam.blockSignals(False)

    def _push(self, f) -> None:
        if self.runs.session is None:
            self.status.setText("shoves apply while a program runs in the simulator")
            return
        body = "pelvis" if "pelvis" in self.runs.session._info()["bodies"] else self.runs.session._info()["bodies"][1]
        self.runs.push(body, f, 0.2)
        self.status.setText(f"shove {f} N → {body}")

    def _frame(self, fr: dict) -> None:
        self.status.setText(f"co-sim  t = {fr['time']:8.3f} s   steps {fr['steps']}")


class IdeWindow(QMainWindow):
    def __init__(self, project: Optional[str] = None) -> None:
        super().__init__()
        from physics_engine.simulation import Simulation
        # settings key kept from the HermiSim era so existing preferences carry over
        self.settings = QSettings("HermiTech", "HermiSim")
        self.setWindowTitle(".RAV IDE — Tulpa")
        icon = ASSETS / "logo" / "ravide.ico"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.resize(1600, 980)
        self.simulation = Simulation()
        self.runs = RunManager(self.simulation, self)
        self.runs.ensure_toolchain(self.settings.value("toolchain/path", "") or None)
        self.project_dir: Optional[str] = None
        self.project: dict = {}
        self.lsp = None
        self._bridge = _Bridge()
        self._bridge.diagnostics.connect(self._on_diagnostics)
        self._bridge.symbols.connect(self._on_symbols)

        # centre: editor tabs
        centre = QWidget()
        cl = QVBoxLayout(centre)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.findbar = FindBar(self.editor)
        cl.addWidget(self.findbar)
        cl.addWidget(self.tabs)
        self.setCentralWidget(centre)

        # docks
        self.tree = ProjectTree()
        self.tree.file_activated.connect(self.open_file)
        self.outline = OutlinePanel()
        self.outline.symbol_clicked.connect(lambda ln: self.editor() and self.editor().goto(ln))
        self.console = Console()
        from gui.ide.terminal import TulpaTerminal
        self.terminal = TulpaTerminal(lambda: self.runs.tc)
        self.console.location_clicked.connect(self.goto_location)
        self.problems = ProblemsPanel()
        self.problems.location_clicked.connect(self.goto_location)
        self.proofs = ProofsPanel()
        self.proofs.location_clicked.connect(self.goto_location)
        self.network = NetworkPanel(self.runs.ensure_toolchain)
        self.plots = TelemetryPanel()
        from gui.tabs.log_tab import LogTab
        from gui.tabs.sensor_tab import SensorTab
        self.logs = LogTab()
        self.simpanel = SimPanel(self.simulation, self.runs)
        self.sensors = SensorTab(self.simulation)
        from gui.ide.robotics_panel import RoboticsPanel
        self.robotics = RoboticsPanel(self.simulation)
        self.robotics.status.connect(lambda m: self.statusBar().showMessage(m, 4000))

        # side bar (left) driven by the activity bar: Explorer (+ Outline), Search, Run
        self.search = SearchPanel(lambda: self.project_dir)
        self.search.location_clicked.connect(self.goto_location)
        self.runpanel = RunPanel()
        self.runpanel.run_config.connect(self._run_from_panel)
        self.runpanel.action.connect(self._run_panel_action)
        self.sidebar = SideBar()
        self.sidebar.add_page("explorer", "Explorer", explorer_page(self.tree, self.outline))
        self.sidebar.add_page("search", "Search", self.search)
        self.sidebar.add_page("run", "Run", self.runpanel)
        # Packages: the Tulpa registry and this project's dependencies, all through `tulpa pkg`
        from gui.ide.packages_panel import Jobs, PackagesView
        self.pkg_jobs = Jobs(self)
        self.packages = PackagesView(self.package_client, self.pkg_jobs)
        self.packages.open_package.connect(self.open_package)
        self.packages.open_author.connect(self.open_author)
        self.packages.publish_requested.connect(self.publish_package)
        self.packages.status.connect(lambda m: self.statusBar().showMessage(m, 6000))
        self.packages.changed.connect(self._packages_changed)
        self.packages.purchases_changed.connect(self._purchases_changed)
        self.sidebar.add_page("packages", "Packages", self.packages)
        self.d_side = self._dock("Explorer", self.sidebar, Qt.LeftDockWidgetArea)
        self.d_side.setObjectName("SideBar")
        self.d_side.setFeatures(QDockWidget.DockWidgetClosable)   # pinned next to the activity bar
        self.d_side.visibilityChanged.connect(self._side_visibility)
        self.d_explorer = self.d_outline = self.d_side              # old names, kept for callers

        self.d_sim = self._dock("Simulator", self.simpanel, Qt.RightDockWidgetArea)
        # Tulpa AI chat: its own column on the far right, collapsible (Ctrl+Alt+B). Split before the
        # simulator docks are tabified: Qt can't put a neighbour next to a dock inside a tab group.
        from gui.ide.ai_chat import AiChatPanel
        self.ai = AiChatPanel(self.settings, context=self._ai_context, insert=self._ai_insert,
                              apply_change=self._ai_apply)
        self.ai.collapse_requested.connect(lambda: self.d_ai.hide())
        self.ai.status.connect(lambda m: self.statusBar().showMessage(m, 4000))
        self.d_ai = self._dock("Tulpa AI", self.ai, Qt.RightDockWidgetArea)
        self.d_ai.setTitleBarWidget(QWidget())        # the panel draws its own header
        self.splitDockWidget(self.d_sim, self.d_ai, Qt.Horizontal)
        self.d_sensors = self._dock("Sensors", self.sensors, Qt.RightDockWidgetArea)
        self.tabifyDockWidget(self.d_sim, self.d_sensors)
        self.d_robotics = self._dock("Robotics", self.robotics, Qt.RightDockWidgetArea)
        self.tabifyDockWidget(self.d_sim, self.d_robotics)
        self.d_sim.raise_()
        self.d_console = self._dock("Console", self.console, Qt.BottomDockWidgetArea)
        self.d_terminal = self._dock("Tulpa Terminal", self.terminal, Qt.BottomDockWidgetArea)
        self.d_problems = self._dock("Problems", self.problems, Qt.BottomDockWidgetArea)
        self.d_plots = self._dock("Telemetry", self.plots, Qt.BottomDockWidgetArea)
        self.d_logs = self._dock("Logs", self.logs, Qt.BottomDockWidgetArea)
        self.d_proofs = self._dock("Proofs", self.proofs, Qt.BottomDockWidgetArea)
        self.d_network = self._dock("Network", self.network, Qt.BottomDockWidgetArea)
        for d in (self.d_terminal, self.d_problems, self.d_proofs, self.d_plots, self.d_network, self.d_logs):
            self.tabifyDockWidget(self.d_console, d)
        self.d_console.raise_()

        self.resizeDocks([self.d_side, self.d_sim, self.d_ai], [270, 460, 360], Qt.Horizontal)
        self.resizeDocks([self.d_console], [250], Qt.Vertical)

        self._build_activity_bar()
        self._build_actions()
        self._build_status()
        self.runs.stdout.connect(lambda s: self.console.append(s))
        self.runs.stderr.connect(self._on_stderr)
        self.runs.telemetry.connect(self._on_telemetry)
        self.runs.notify.connect(self._on_notify)
        self.runs.started.connect(self._on_started)
        self.runs.finished.connect(self._on_finished)
        self.simulation.time_updated.connect(lambda t: self.sb_sim.setText(f"sim {t:.3f}s"))

        self._restore_layout()
        self._start_lsp()
        self._load_default_model()
        if project in ("kestrel", "morty"):
            project = str(userdata.workspace() / project)
        if project and Path(project).is_file():
            # launched by double-clicking a .rav/.tulpa/.tlp file: open its project (nearest
            # ravide.json up the tree, else its folder), then the file itself
            f = Path(project).resolve()
            root = next((d for d in f.parents if toolchain.project_file(d)), f.parent)
            self.open_project(str(root), show_welcome=False)
            self.open_file(str(f))
        elif project:
            self.open_project(project)
        else:
            last = self.settings.value("project/last", "")
            self.show_welcome()
            if last and Path(last).is_dir():
                self.open_project(last, show_welcome=False)

    # ------------------------------------------------------------------ construction
    def _dock(self, title: str, w: QWidget, area) -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(title)
        d.setWidget(w)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
        self.addDockWidget(area, d)
        return d

    def _act(self, menu, text, fn, shortcut=None, tip=None) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if tip:
            a.setToolTip(tip)
        a.triggered.connect(fn)
        if menu is not None:
            menu.addAction(a)
        return a

    def _show_robotics(self, tab: int) -> None:
        self.d_robotics.show()
        self.d_robotics.raise_()
        self.robotics.tabs.setCurrentIndex(tab)

    def _build_actions(self) -> None:
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self._act(f, "New Tulpa File", self.new_file, "Ctrl+N")
        self._act(f, "Open File…", self.open_file_dialog, "Ctrl+O")
        self._act(f, "Open Folder / Project…", self.open_folder_dialog, "Ctrl+Shift+O")
        self._act(f, "Open Model (MJCF/URDF)…", self.open_model_dialog, "Ctrl+M")
        f.addSeparator()
        self._act(f, "Save", self.save, "Ctrl+S")
        self._act(f, "Save As…", self.save_as, "Ctrl+Shift+S")
        self._act(f, "Save All", self.save_all, "Ctrl+Alt+S")
        f.addSeparator()
        self._act(f, "Welcome", self.show_welcome)
        self._act(f, "Quit", self.close, "Ctrl+Q")

        e = mb.addMenu("&Edit")
        self._act(e, "Find", lambda: self.findbar.open(False), "Ctrl+F")
        self._act(e, "Replace", lambda: self.findbar.open(True), "Ctrl+H")
        self._act(e, "Toggle Comment", lambda: self.editor() and self.editor().toggle_comment())
        self._act(e, "Go to Line…", self.goto_line_dialog, "Ctrl+G")
        self._act(e, "Go to Definition", lambda: self.editor() and self.editor().goto_definition())

        r = mb.addMenu("&Run")
        self.a_run = self._act(r, "▶  Run", self.run_target, "F5")
        self.a_run.setToolTip("Run the selected target (F5). Programs that call cosim::connect() run in the simulator.")
        self.a_sim = self._act(r, "Run Current File in Simulator", lambda: self.run_kind("cosim"), "Shift+F5")
        self.a_stop = self._act(r, "■  Stop", self.runs.stop, "Ctrl+F2")
        self._act(r, "Send Selection to Tulpa Terminal", self._send_selection, "Ctrl+Return")
        self._act(r, "Focus Tulpa Terminal", self._focus_terminal, "Ctrl+`")
        r.addSeparator()
        self._act(r, "Run Tests", lambda: self.run_kind("test"), "Ctrl+F5")
        self._act(r, "Verify Contracts (fuzz)", lambda: self.run_kind("verify"), "Ctrl+Shift+V")
        self._act(r, "Check Syntax", lambda: self.run_kind("check"))
        self._act(r, "Build Native (LLVM .o + .h)", lambda: self.run_kind("build"), "Ctrl+B")
        self._act(r, "Run Natively (LLVM executable)", lambda: self.run_kind("native"), "Ctrl+Shift+F5",
                  tip="Compile the whole program with tulpa build --target sim --exe and run it")
        self._act(r, "Build Firmware for Board…", self.build_firmware, "Ctrl+Shift+B",
                  tip="tulpa build --target rp2040 / esp32 / esp32c3 / …")
        self._act(r, "Run on the Firmware VM", lambda: self.run_kind("vm"), "Ctrl+Alt+F5",
                  tip="Build the program onto the Tulpa VM for firmware (tulpa build --target sim --exe --dynamic) "
                      "and run it: exactly what a microcontroller runs when the program is outside the static subset")
        self._act(r, "New Firmware Project…", self.new_firmware_project)
        self._act(r, "Deploy Project to Board…", self.deploy_project,
                  tip="tulpa deploy: prove, check on the simulator, build with the board SDK, flash")
        self._act(r, "Link Bridge to Board…", self.link_bridge,
                  tip="tulpa link bridge: join a board whose Tulpa Link node uses a UART to the network (Linux)")
        self._act(r, "Bundle Standalone Executable", lambda: self.run_kind("bundle"),
                  tip="tulpa bundle: one executable with the whole language, for desktops and Linux boards")
        r.addSeparator()
        self._act(r, "Prove Contracts", self.prove_current, "Ctrl+Alt+P",
                  tip="tulpa prove: statically prove ensure/invariant/assert obligations, with counterexamples")
        self._act(r, "Show Bytecode", lambda: self.run_kind("bytecode"))
        self._act(r, "State Machine Diagrams", self.show_machines, "Ctrl+Shift+G")
        r.addSeparator()
        self.configs_menu = r.addMenu("Run Configurations")
        self._act(r, "Re-run Last", self.rerun, "Ctrl+R")

        s = mb.addMenu("&Simulator")
        self._act(s, "Free-run Physics (no program)", self._free_run, "F6")
        self._act(s, "Pause / Resume", self._toggle_pause, "F7")
        self._act(s, "Reset Model", self._reset_model, "F8")
        self._act(s, "Single Step", lambda: self.simulation.single_step())

        rob = mb.addMenu("Ro&botics")
        self._act(rob, "Load Model (MJCF/URDF)…", self.open_model_dialog)
        self._act(rob, "Start Simulation", self._free_run)
        self._act(rob, "Stop Simulation", lambda: self.simulation.stop())
        self._act(rob, "Inspect Robot", lambda: self._show_robotics(0), "Ctrl+Alt+I")
        self._act(rob, "Validate Model", lambda: (self._show_robotics(0), self.robotics.validate()), "Ctrl+Alt+M")
        self._act(rob, "Joint and Actuator Controls", lambda: self._show_robotics(1))
        self._act(rob, "Physics Settings", lambda: self._show_robotics(2))
        rob.addSeparator()
        self._act(rob, "Take Snapshot", lambda: (self._show_robotics(3), self.robotics.take_snapshot()), "Ctrl+Alt+N")
        self._act(rob, "Start / Stop Recording", lambda: (self._show_robotics(3), self.robotics.rec_btn.toggle()), "Ctrl+Alt+R")
        self._act(rob, "Export Simulation Data (CSV)…", lambda: (self._show_robotics(3), self.robotics._export()))
        rob.addSeparator()
        self._act(rob, "RL Experiments", lambda: (self._show_robotics(4), self.robotics.load_experiments()))

        v = mb.addMenu("&View")
        self._act(v, "Explorer", lambda: self.show_side("explorer", toggle=True), "Ctrl+Shift+E")
        self._act(v, "Search in Files", lambda: self.show_side("search", focus=True), "Ctrl+Shift+F")
        self._act(v, "Run && Configurations", lambda: self.show_side("run", toggle=True), "Ctrl+Shift+D")
        self._act(v, "Packages", lambda: self.show_side("packages", toggle=True), "Ctrl+Shift+X")
        self._act(v, "Toggle Side Bar", self.toggle_side, "Ctrl+Alt+E")
        self.a_ai = self._act(v, "Toggle Tulpa AI Chat", self.toggle_ai, "Ctrl+Alt+B")
        self._act(v, "Toggle Panel", lambda: self.toggle_panel(), "Ctrl+J")
        self.a_activity = QAction("Activity Bar", self, checkable=True, checked=True)
        self.a_activity.toggled.connect(lambda on: self.activity_tb.setVisible(on))
        v.addAction(self.a_activity)
        v.addSeparator()
        for d in (self.d_sim, self.d_sensors, self.d_robotics, self.d_console,
                  self.d_terminal, self.d_problems, self.d_proofs, self.d_plots, self.d_network, self.d_logs):
            v.addAction(d.toggleViewAction())
        v.addSeparator()
        self._act(v, "Model Builder", self.show_model_builder)
        self._act(v, "Reset Layout", self.reset_layout)

        ai = mb.addMenu("&Tulpa AI")
        self._act(ai, "Show Chat", lambda: self.show_ai(focus=True))
        self._act(ai, "Ask About Selection", self.ask_ai_selection, "Ctrl+Shift+L")
        self._act(ai, "Explain Current File", lambda: self._ai_quick("Explain what this program does, step by step."))
        self._act(ai, "Find Bugs in Current File", lambda: self._ai_quick(
            "Review this file for bugs, unit/contract mistakes and unsafe behaviour. Be specific, cite lines."))
        self._act(ai, "Fix Problems with Agent", self._ai_fix_problems)
        self._act(ai, "New Chat", lambda: (self.show_ai(), self.ai.new_chat()))
        ai.addSeparator()
        self._act(ai, "Tulpa AI Settings…", lambda: (self.show_ai(), self.ai.open_settings()))

        st = mb.addMenu("&Settings")
        self._act(st, "Tulpa Toolchain…", self.choose_toolchain)
        self._act(st, "Restart Language Server", self._start_lsp)
        self._act(st, "Package Registry…", self.choose_registry)
        self._act(st, "Tulpa AI…", lambda: (self.show_ai(), self.ai.open_settings()))

        h = mb.addMenu("&Help")
        self._act(h, "Tulpa Language Guide", lambda: self._open_doc("language_guide.md"))
        self._act(h, "Tulpa Libraries (nn, rl, rtl, eda, …)", lambda: self._open_doc("libraries.md"))
        self._act(h, "Autonomy: Planning && Missions", lambda: self._open_doc("autonomy.md"))
        self._act(h, "Tulpa Link Middleware", lambda: self._open_doc("link.md"))
        self._act(h, "Simulation && Verification", lambda: self._open_doc("simulation.md"))
        self._act(h, "Proving Safety", lambda: self._open_doc("safety.md"))
        self._act(h, "Driver SDK", lambda: self._open_doc("drivers.md"))
        self._act(h, "Native && Embedded Targets", lambda: self._open_doc("embedded.md"))
        h.addSeparator()
        self._act(h, "LoQi Workspace && Plans…", self.show_loqi,
                  tip="Cloud sandboxes, encrypted team spaces and Dev Hub bounties")
        self._act(h, "Get HermiTech Support…", lambda: QDesktopServices.openUrl(QUrl(loqi.SUPPORT_URL)))
        h.addSeparator()
        self._act(h, "Diagnostics (toolchain, 3-D, co-sim)…", self.doctor)
        self._act(h, "Open-Source Licenses", self.show_licenses)
        self._act(h, "About .RAV IDE", self.about)

        tb = self.addToolBar("Run")
        tb.setObjectName("runbar")
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        self.config_combo = QComboBox()
        self.config_combo.setMinimumWidth(190)
        self.config_combo.setToolTip("Run target: the file in the editor, or one of the project's run configurations")
        self.config_combo.addItem("Current file", None)
        tb.addWidget(self.config_combo)
        for act, name in [(self.a_run, "runButton"), (self.a_stop, "stopButton")]:
            tb.addAction(act)
            tb.widgetForAction(act).setObjectName(name)
        tb.addSeparator()
        for label, kind in [("Test", "test"), ("Verify", "verify"), ("Build", "build"), ("Native", "native")]:
            b = QToolButton(text=label)
            b.clicked.connect(lambda _=False, k=kind: self.run_kind(k))
            tb.addWidget(b)
        pb = QToolButton(text="Prove")
        pb.clicked.connect(self.prove_current)
        tb.addWidget(pb)
        g = QToolButton(text="Diagram")
        g.clicked.connect(self.show_machines)
        tb.addWidget(g)
        tb.addSeparator()
        tb.addWidget(QLabel("  speed "))
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(0, 40)
        self.speed.setValue(10)
        self.speed.setFixedWidth(130)
        self.speed.setToolTip("Co-sim pacing: 0 = as fast as possible, 10 = real time, 40 = 4×")
        self.speed_lbl = QLabel("1.0×")
        self.speed.valueChanged.connect(self._speed_changed)
        tb.addWidget(self.speed)
        tb.addWidget(self.speed_lbl)
        self.pause_btn = QToolButton(text="⏸")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(lambda on: self.runs.set_pause(on))
        tb.addWidget(self.pause_btn)

    def _build_status(self) -> None:
        sb = self.statusBar()
        self.sb_run = QLabel("ready")
        self.sb_tc = QLabel(self.runs.tc.version if self.runs.tc else "tulpa: not found")
        self.sb_sim = QLabel("sim —")
        self.sb_pos = QLabel("")
        self.sb_tlm = QLabel("")
        for w in (self.sb_run, self.sb_tlm):
            sb.addWidget(w)
        for w in (self.sb_sim, self.sb_pos, self.sb_tc):
            sb.addPermanentWidget(w)

    # ------------------------------------------------------------------ language server
    def _start_lsp(self) -> None:
        from tulpa_bridge.lsp_client import LspClient
        if self.lsp:
            self.lsp.stop()
        tc = self.runs.tc
        if tc is None:
            self.lsp = None
            return
        self.lsp = LspClient(tc.cmd("lsp"), tc.env(), on_diagnostics=lambda p, d: self._bridge.diagnostics.emit(p, d))
        try:
            self.lsp.start(self.project_dir or str(ROOT))
        except OSError as exc:
            logger.warning("could not start tulpa lsp: %s", exc)
            self.lsp = None
            return
        for ed in self.editors():
            ed.attach_lsp(self.lsp)

    def _on_diagnostics(self, path: str, diags: list) -> None:
        for ed in self.editors():
            if ed.path and Path(ed.path).resolve() == Path(path).resolve():
                ed.set_diagnostics(diags)
        self.problems.set_diagnostics(path, diags)
        n = self.problems.count()
        self.d_problems.setWindowTitle(f"Problems ({n})" if n else "Problems")

    def _refresh_outline(self) -> None:
        ed = self.editor()
        if ed and self.lsp and ed.path:
            p = ed.path
            self.lsp.symbols(p, lambda r: self._bridge.symbols.emit(p, r or []))
        else:
            self.outline.clear()

    def _on_symbols(self, path: str, syms: list) -> None:
        ed = self.editor()
        if ed and ed.path == path:
            self.outline.set_symbols(syms)

    # ------------------------------------------------------------------ projects & files
    def discover_projects(self) -> list[dict]:
        out = []
        for base in (userdata.workspace(), Path(self.settings.value("project/last", "") or ROOT).parent):
            if not base.is_dir():
                continue
            for p in sorted(base.iterdir()):
                f = toolchain.project_file(p)
                if f:
                    try:
                        d = json.loads(f.read_text())
                        d["dir"] = str(p)
                        if all(x["dir"] != d["dir"] for x in out):
                            out.append(d)
                    except json.JSONDecodeError:
                        pass
        return out

    def show_welcome(self) -> None:
        for i in range(self.tabs.count()):
            if isinstance(self.tabs.widget(i), WelcomePage):
                self.tabs.setCurrentIndex(i)
                return
        tc = self.runs.tc
        tc_text = f"{tc.version} · {tc.binary}" if tc else "⚠ tulpa toolchain not found — Settings ▸ Tulpa Toolchain"
        w = WelcomePage(self.discover_projects(), self.settings.value("files/recent", []) or [], tc_text)
        w.open_project.connect(self.open_project)
        w.action.connect(self._welcome_action)
        self.tabs.insertTab(0, w, "⌂ Welcome")
        self.tabs.setCurrentIndex(0)

    def _welcome_action(self, key: str) -> None:
        if key == "morty":
            self.open_project(str(userdata.workspace() / "morty"))
        elif key == "autonomy":
            self.open_project(str(userdata.workspace() / "autonomy"))
            self.open_file(str(userdata.workspace() / "autonomy" / "safety.rav"))
        elif key == "firmware_vm":
            self.open_project(str(userdata.workspace() / "firmware_vm"))
            self.open_file(str(userdata.workspace() / "firmware_vm" / "rover.rav"))
        elif key == "kestrel":
            self.open_project(str(userdata.workspace() / "kestrel"))
        elif key == "gym":
            self.open_project(str(userdata.workspace() / "gym"))
            self.open_file(str(userdata.workspace() / "gym" / "walker.rav"))
        elif key == "new":
            self.new_file()
        elif key == "folder":
            self.open_folder_dialog()
        elif key == "firmware":
            self.new_firmware_project()
        elif key == "model":
            self.open_model_dialog()
        elif key == "guide":
            self._open_doc("language_guide.md")
        elif key.startswith("file:"):
            self.open_file(key[5:])

    def open_project(self, path: str, show_welcome: bool = True) -> None:
        p = Path(path)
        cfg = toolchain.project_file(p)
        self.project_dir = str(p)
        self.project = json.loads(cfg.read_text()) if cfg else {"name": p.name}
        self.tree.set_root(str(p), self.project.get("name"))
        self.console.base_dir = str(p)
        self.terminal.start(str(p))
        self.settings.setValue("project/last", str(p))
        self.setWindowTitle(f"{self.project.get('name', p.name)} — .RAV IDE")
        model = self.project.get("model")
        if model:
            mp = (p / model).resolve()
            if mp.is_file() and getattr(self.simulation, "model_path", None) != str(mp):
                self._load_model(str(mp))
        self._populate_configs()
        if hasattr(self, "packages"):
            self.packages.project_changed()
        entry = self.project.get("entry")
        if entry and (p / entry).is_file():
            self.open_file(str(p / entry))
        self._start_lsp()

    def _populate_configs(self) -> None:
        self.config_combo.clear()
        self.config_combo.addItem("Current file", None)
        self.configs_menu.clear()
        base = Path(self.project_dir or ".")
        for c in self.project.get("run_configurations", []):
            cfg = RunConfig(name=c["name"], kind=c.get("kind", "run"), file=str(base / c["file"]),
                            args=c.get("args", []), realtime=c.get("realtime", 1.0), target=c.get("target"),
                            model=str((base / self.project["model"]).resolve()) if self.project.get("model") else None,
                            cwd=str(base))
            self.config_combo.addItem(cfg.name, cfg)
            self._act(self.configs_menu, cfg.name, lambda _=False, cfg=cfg: self.start(cfg))
        self.runpanel.set_configs([self.config_combo.itemData(i) for i in range(1, self.config_combo.count())])

    def editors(self) -> list[CodeEditor]:
        return [self.tabs.widget(i) for i in range(self.tabs.count()) if isinstance(self.tabs.widget(i), CodeEditor)]

    def editor(self) -> Optional[CodeEditor]:
        w = self.tabs.currentWidget()
        return w if isinstance(w, CodeEditor) else None

    def open_file(self, path: str, line: Optional[int] = None, col: int = 1):
        path = str(Path(path).resolve())
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if getattr(w, "path", None) and str(Path(w.path).resolve()) == path:
                self.tabs.setCurrentIndex(i)
                if isinstance(w, CodeEditor) and line:
                    w.goto(line, col)
                elif hasattr(w, "reload"):
                    w.reload()
                return w
        suffix = Path(path).suffix.lower()
        if suffix == ".vcd":
            w = VcdViewer(path)
        elif suffix == ".csv":
            w = CsvView(path)
        elif suffix in (".png", ".jpg", ".jpeg"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            return None
        else:
            w = CodeEditor(path)
            try:
                w.load(path)
            except OSError as exc:
                QMessageBox.warning(self, "Open", str(exc))
                return None
            w.modified_changed.connect(lambda _m, w=w: self._retitle(w))
            w.cursor_moved.connect(lambda l, c: self.sb_pos.setText(f"Ln {l}, Col {c}"))
            w.goto_requested.connect(self.goto_location)
            w.setContextMenuPolicy(Qt.CustomContextMenu)
            w.customContextMenuRequested.connect(lambda pos, w=w: self._editor_menu(w, pos))
            w.attach_lsp(self.lsp)
            if suffix in (".xml", ".mjcf", ".urdf"):
                w.setToolTip("MJCF/URDF model — File ▸ Open Model to load it into the simulator")
        idx = self.tabs.addTab(w, w.title)
        self.tabs.setTabToolTip(idx, path)
        self.tabs.setCurrentIndex(idx)
        if isinstance(w, CodeEditor) and line:
            w.goto(line, col)
        rec = [path] + [r for r in (self.settings.value("files/recent", []) or []) if r != path]
        self.settings.setValue("files/recent", rec[:12])
        return w

    def _retitle(self, w) -> None:
        i = self.tabs.indexOf(w)
        if i >= 0:
            self.tabs.setTabText(i, ("● " if w.document().isModified() else "") + w.title)

    def _tab_changed(self, _i) -> None:
        ed = self.editor()
        self.console.current_file = ed.path if ed else None
        self._refresh_outline()

    def close_tab(self, i: int) -> None:
        w = self.tabs.widget(i)
        if isinstance(w, CodeEditor) and w.document().isModified():
            r = QMessageBox.question(self, "Unsaved changes", f"Save {w.title}?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                return
            if r == QMessageBox.Save and not self._save_editor(w):
                return
        if isinstance(w, CodeEditor) and self.lsp and w.path:
            self.lsp.close(w.path)
        self.tabs.removeTab(i)
        w.deleteLater()

    def new_file(self) -> None:
        w = CodeEditor(None)
        w.setPlainText(NEW_FILE)
        w.modified_changed.connect(lambda _m, w=w: self._retitle(w))
        self.tabs.setCurrentIndex(self.tabs.addTab(w, w.title))

    def open_file_dialog(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Open", self.project_dir or str(ROOT),
                                           "Tulpa (*.rav *.tulpa *.tlp);;Waveforms (*.vcd);;CSV (*.csv);;Models (*.xml *.urdf);;All (*)")
        if p:
            self.open_file(p)

    def open_folder_dialog(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Open folder", self.project_dir or str(ROOT))
        if p:
            self.open_project(p)

    def _save_editor(self, w: CodeEditor) -> bool:
        if not w.path:
            p, _ = QFileDialog.getSaveFileName(self, "Save", self.project_dir or str(ROOT), "Tulpa (*.rav)")
            if not p:
                return False
            w.path = p
            w.attach_lsp(self.lsp)
        w.save()
        self._retitle(w)
        return True

    def save(self) -> None:
        ed = self.editor()
        if ed:
            self._save_editor(ed)

    def save_as(self) -> None:
        ed = self.editor()
        if ed:
            p, _ = QFileDialog.getSaveFileName(self, "Save As", ed.path or "", "Tulpa (*.rav)")
            if p:
                ed.save(p)
                self._retitle(ed)

    def save_all(self) -> None:
        for ed in self.editors():
            if ed.document().isModified():
                self._save_editor(ed)

    def goto_location(self, path: str, line: int, col: int = 1) -> None:
        w = self.open_file(path, line, col)
        if isinstance(w, CodeEditor):
            w.mark_error_line(line)

    def goto_line_dialog(self) -> None:
        ed = self.editor()
        if ed:
            n, ok = QInputDialog.getInt(self, "Go to line", "Line:", 1, 1, ed.blockCount())
            if ok:
                ed.goto(n)

    # ------------------------------------------------------------------ models
    def _load_default_model(self) -> None:
        last = self.settings.value("model/last", "")
        for p in (last, str(userdata.models() / "kestrel.xml"), str(userdata.models() / "morty.xml"),
                  str(userdata.models() / "starter_model.xml")):
            if p and Path(p).is_file():
                self._load_model(p)
                return

    def _load_model(self, path: str) -> None:
        try:
            self.simulation.load_model(path)
            self.settings.setValue("model/last", path)
            self.console.append(f"model loaded: {path}", "sys")
            self.d_sim.setWindowTitle(f"Simulator — {Path(path).stem}")
        except Exception as exc:
            self.console.append(f"model load failed: {exc}", "err")

    def open_model_dialog(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Open model", str(userdata.models()), "MJCF / URDF (*.xml *.mjcf *.urdf)")
        if p:
            self._load_model(p)

    def _free_run(self) -> None:
        if self.runs.running:
            return
        try:
            self.simulation.start()
        except Exception as exc:
            self.console.append(str(exc), "err")

    def _toggle_pause(self) -> None:
        if self.runs.running:
            self.pause_btn.toggle()
        elif self.simulation.is_running:
            self.simulation.pause()
        else:
            self._free_run()

    def _reset_model(self) -> None:
        if not self.runs.running:
            self.simulation.reset()

    def show_model_builder(self) -> None:
        from gui.tabs.model_builder_tab import ModelBuilderTab
        w = ModelBuilderTab(self.simulation)
        self.tabs.setCurrentIndex(self.tabs.addTab(w, "Model Builder"))

    # ------------------------------------------------------------------ running
    def _speed_changed(self, v: int) -> None:
        rt = v / 10.0
        self.speed_lbl.setText("max" if v == 0 else f"{rt:.1f}×")
        self.runs.set_speed(rt)

    def _board_choices(self) -> list[tuple[str, str]]:
        tc = self.runs.ensure_toolchain()
        boards = toolchain.native_targets(tc) if tc else []
        if not boards:
            self.console.append("this Tulpa toolchain has no embedded targets — update it to 3.3 or newer", "err")
        return boards

    def _pick_board(self, title: str, boards: list[tuple[str, str]], exclude=()) -> Optional[str]:
        items = [f"{n}  —  {d}" for n, d in boards if n not in exclude]
        names = [n for n, _ in boards if n not in exclude]
        last = self.settings.value("firmware/target", "rp2040")
        cur = names.index(last) if last in names else 0
        item, ok = QInputDialog.getItem(self, title, "Target:", items, cur, False)
        if not ok:
            return None
        name = names[items.index(item)]
        self.settings.setValue("firmware/target", name)
        return name

    def build_firmware(self) -> None:
        boards = self._board_choices()
        if not boards:
            return
        target = self._pick_board("Build firmware", boards, exclude=("sim", "linux"))
        if target:
            self.run_kind("firmware", target=target)

    def new_firmware_project(self) -> None:
        boards = self._board_choices()
        if not boards:
            return
        board = self._pick_board("New firmware project", boards, exclude=("sim", "cortex-m0", "cortex-m4f", "riscv32"))
        if not board:
            return
        d = QFileDialog.getExistingDirectory(self, "Create the project inside…", self.project_dir or str(Path.home()))
        if not d:
            return
        name, ok = QInputDialog.getText(self, "New firmware project", "Project name:", text=f"{board}-app")
        if not ok or not name.strip():
            return
        dest = Path(d) / name.strip()
        r = self.runs.tc.run("new", str(dest), "--board", board)
        self.console.append((r.stdout + r.stderr).strip(), "sys" if r.returncode == 0 else "err")
        if r.returncode == 0:
            self.open_project(str(dest))
            if (dest / "app.rav").is_file():
                self.open_file(str(dest / "app.rav"))

    def prove_current(self) -> None:
        """Runs `tulpa prove` on the current file and shows the obligations in the Proofs dock."""
        ed = self.editor()
        if ed is None:
            self.console.append("open a .rav file first", "warn")
            return
        if ed.document().isModified() or not ed.path:
            if not self._save_editor(ed):
                return
        tc = self.runs.ensure_toolchain()
        if tc is None:
            self.console.append("tulpa toolchain not found", "err")
            return
        report = toolchain.prove(tc, ed.path)
        if report is None:
            msg = toolchain.last_error or "this Tulpa toolchain has no `prove` command — update it to 3.4 or newer"
            self.console.append(msg, "err")
            return
        self.proofs.set_report(ed.path, report)
        self.d_proofs.show()
        self.d_proofs.raise_()
        kind = "err" if report.get("refuted") else ("warn" if report.get("unproved") else "sys")
        self.console.append(f"prove {Path(ed.path).name}: {self.proofs.summary()}", kind)

    def deploy_project(self) -> None:
        """`tulpa deploy` for the open firmware project (a folder created by New Firmware Project)."""
        root = Path(self.project_dir) if self.project_dir else None
        if root is None or not (root / "app.rav").is_file():
            self.console.append("Deploy needs a firmware project open (Run ▸ New Firmware Project…)", "warn")
            return
        modes = ["Dry run (show the steps)", "Build only (no flash)", "Build and flash"]
        choice, ok = QInputDialog.getItem(self, "Deploy to board", "Mode:", modes, 0, False)
        if not ok:
            return
        args = [["--dry-run"], ["--no-flash"], []][modes.index(choice)]
        if choice == modes[2]:
            port, ok = QInputDialog.getText(self, "Deploy to board", "Serial port / UF2 drive / user@host (blank = auto):")
            if not ok:
                return
            port = port.strip()
            if port:
                args = ["--host" if "@" in port else "--port", port]
        self.start(RunConfig(name="deploy", kind="deploy", file=str(root / "app.rav"), args=args, cwd=str(root)))

    def link_bridge(self) -> None:
        """`tulpa link bridge PORT`: runs until stopped; the board's node then shows in the Network dock."""
        tc = self.runs.ensure_toolchain()
        if tc is None or not toolchain.help_mentions(tc, "tulpa link bridge"):
            self.console.append("the link bridge needs Tulpa 3.5 or newer (Settings ▸ Toolchain)", "warn")
            return
        last = self.settings.value("bridge/port", "/dev/ttyUSB0")
        port, ok = QInputDialog.getText(self, "Link bridge", "Serial port of the board:", text=str(last))
        port = port.strip()
        if not ok or not port:
            return
        baud, ok = QInputDialog.getInt(self, "Link bridge", "Baud rate:", int(self.settings.value("bridge/baud", 115200)), 1200, 4_000_000)
        if not ok:
            return
        self.settings.setValue("bridge/port", port)
        self.settings.setValue("bridge/baud", baud)
        self.start(RunConfig(name="bridge", kind="bridge", file=port, args=["--baud", str(baud)],
                             cwd=str(self.project_dir or Path.home())))
        self.d_network.raise_()

    def run_kind(self, kind: str, target: Optional[str] = None) -> None:
        ed = self.editor()
        if ed is None:
            self.console.append("open a .rav file first", "warn")
            return
        if ed.document().isModified() or not ed.path:
            if not self._save_editor(ed):
                return
        args = []
        matched: Optional[RunConfig] = None
        if kind in ("run", "cosim", "native"):
            # reuse the args of a matching run configuration, if any
            for i in range(self.config_combo.count()):
                c: Optional[RunConfig] = self.config_combo.itemData(i)
                if c is not None and Path(c.file).resolve() == Path(ed.path).resolve() and c.kind in ("run", "cosim"):
                    args, matched = c.args, c
                    break
        if kind == "run" and (
            (matched is not None and matched.kind == "cosim") or "cosim::connect" in ed.toPlainText()
        ):
            # A program that calls cosim::connect() can only run against the simulator: plain Run
            # would start it without a physics server and it would die on connect.
            self.console.append(f"{Path(ed.path).name} uses cosim::connect() — running it in the simulator", "sys")
            kind = "cosim"
        model = getattr(self.simulation, "model_path", None)
        if kind == "cosim" and matched is not None and matched.model:
            model = matched.model
        cwd = None
        if self.project_dir and Path(ed.path).resolve().is_relative_to(Path(self.project_dir).resolve()):
            cwd = self.project_dir          # project programs run from the project root (out/, weights/)
        self.start(RunConfig(name=kind, kind=kind, file=ed.path, args=args, realtime=self.speed.value() / 10.0,
                             model=model, cwd=cwd, target=target))

    def _focus_terminal(self) -> None:
        self.d_terminal.show()
        self.d_terminal.raise_()
        self.terminal.input.setFocus()

    def _send_selection(self) -> None:
        ed = self.editor()
        if ed is None:
            return
        cur = ed.textCursor()
        text = cur.selectedText().replace("\u2029", "\n") if cur.hasSelection() else cur.block().text()
        self._focus_terminal()
        self.terminal.run_in_terminal(text)

    def run_target(self) -> None:
        """▶ Run: the selected run configuration, or the file in the editor ("Current file")."""
        if self.config_combo.currentData() is None:
            self.run_kind("run")
        else:
            self.run_selected_config()

    def run_selected_config(self) -> None:
        cfg = self.config_combo.currentData()
        if cfg is None:
            self.run_kind("run")
            return
        self.save_all()
        self.start(cfg)

    def rerun(self) -> None:
        if self.runs.last_config:
            self.save_all()
            self.start(self.runs.last_config)

    def start(self, cfg: RunConfig) -> None:
        if cfg.kind == "cosim":
            self.speed.blockSignals(True)
            self.speed.setValue(int(cfg.realtime * 10))
            self.speed_lbl.setText("max" if cfg.realtime == 0 else f"{cfg.realtime:.1f}×")
            self.speed.blockSignals(False)
            self.plots.clear()
            self.d_sim.raise_()
        for ed in self.editors():
            ed.mark_error_line(None)
        self.console.current_file = cfg.file
        self.console.base_dir = cfg.cwd or str(Path(cfg.file).parent)
        self.d_console.raise_()
        self.runs.start(cfg)

    def _on_started(self, text: str) -> None:
        self.console.append(f"━━ {text}", "sys")
        self.sb_run.setText("● " + text)
        self.sb_run.setStyleSheet(f"color:{theme.GREEN};")
        self.pause_btn.setChecked(False)

    def _on_finished(self, code: int, secs: float) -> None:
        ok = code == 0
        self.console.append(f"━━ exited with code {code} after {secs:.2f}s", "ok" if ok else "err")
        self.sb_run.setText("ready" if ok else f"exit {code}")
        self.sb_run.setStyleSheet(f"color:{theme.MUTED if ok else theme.RED};")
        self.tree.model.setRootPath(self.tree.root or "")

    def _on_stderr(self, line: str) -> None:
        self.console.append(line, "err")
        loc = parse_location(line, self.console.current_file, self.console.base_dir)
        if loc and Path(loc[0]).is_file():
            for ed in self.editors():
                if ed.path and Path(ed.path).resolve() == Path(loc[0]).resolve():
                    ed.mark_error_line(loc[1])

    def _on_telemetry(self, rec: dict) -> None:
        k = rec.get("k")
        if k == "plot":
            for name, t, v in tlm.scalars(rec):
                self.plots.add(name, t, v, rec.get("unit"))
        elif k == "status":
            self.sb_tlm.setText(rec.get("text", ""))
        elif k == "event":
            self.console.append(f"⚑ {rec.get('name')} {rec.get('data') if rec.get('data') is not None else ''}", "warn")
        elif k == "artifact":
            p = rec.get("path", "")
            self.console.append(f"⇲ artifact: {p}  (double-click in Explorer to open)", "sys")
            if p.endswith(".vcd") and Path(p).is_file():
                QTimer.singleShot(0, lambda: self.open_file(p))

    def _on_notify(self, method: str, params: dict) -> None:
        if method == "log":
            self.console.append("[sim] " + str(params.get("text", "")), "sys")
        elif method == "plot":
            v = params.get("v")
            if isinstance(v, (int, float)):
                self.plots.add(params.get("name", "?"), self.simulation.engine.simulation_time, float(v))

    def show_machines(self) -> None:
        ed = self.editor()
        if not ed or not ed.path or self.runs.tc is None:
            return
        if ed.document().isModified():
            self._save_editor(ed)
        r = self.runs.tc.run("graph", ed.path)
        if r.returncode != 0:
            self.console.append(r.stderr.strip(), "err")
            return
        w = MachinesView(Path(ed.path).name, r.stdout)
        self.tabs.setCurrentIndex(self.tabs.addTab(w, w.title))

    # ------------------------------------------------------------------ settings / help
    def choose_toolchain(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Locate the tulpa binary", str(Path.home()),
                                           "tulpa (tulpa tulpa.exe);;All (*)")
        if p:
            self.settings.setValue("toolchain/path", p)
            self.runs.tc = None
            tc = self.runs.ensure_toolchain(p)
            self.sb_tc.setText(tc.version if tc else "tulpa: not found")
            self._start_lsp()

    def doctor(self) -> None:
        """Help ▸ Diagnostics: toolchain, OpenGL render probe and a loopback co-sim test."""
        import os
        import platform
        from PySide6.QtGui import QGuiApplication
        from physics_engine import gl_backend
        from tulpa_bridge.runner import selftest_cosim
        tc = self.runs.tc
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            try:
                import mujoco
                mj = mujoco.__version__
            except ImportError:
                mj = "not installed"
            render_ok, render = gl_backend.probe()
            cosim_ok, cosim = selftest_cosim(tc) if tc else (False, "tulpa not found")
        finally:
            QApplication.restoreOverrideCursor()
        mark = lambda ok: "OK  " if ok else "FAIL"  # noqa: E731
        report = (
            f".RAV IDE diagnostics\n"
            f"platform: {platform.platform()}  python {platform.python_version()}\n"
            f"tulpa:    {tc.binary if tc else 'NOT FOUND'}  ({tc.version if tc else '-'})\n"
            f"stdlib:   {tc.stdlib if tc else '-'}\n"
            f"MuJoCo:   {mj}   MUJOCO_GL={os.environ.get('MUJOCO_GL', '(default)')}\n"
            f"LSP:      {'running' if self.lsp and self.lsp.alive else 'stopped'}\n\n"
            f"[{mark(render_ok)}] 3-D rendering: {render.strip()}\n\n"
            f"[{mark(cosim_ok)}] Co-simulation: {cosim.strip()}\n"
        )
        if render_ok:
            self.simpanel.view.retry()
        box = QMessageBox(self)
        box.setWindowTitle("Diagnostics")
        box.setIcon(QMessageBox.Information if render_ok and cosim_ok else QMessageBox.Warning)
        box.setText("All checks passed." if render_ok and cosim_ok else "Some checks failed. Copy the report when asking for help.")
        box.setDetailedText(report)
        copy = box.addButton("Copy report", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is copy:
            QGuiApplication.clipboard().setText(report)
        self.console.append(report, "sys")

    def _open_doc(self, name: str) -> None:
        tc = self.runs.tc
        cands = []
        if tc:
            cands += [tc.binary.parent.parent / "share" / "doc" / "tulpa" / name,
                      tc.binary.parent.parent.parent / "docs" / name]
        cands.append(ROOT / "toolchain" / "share" / "doc" / "tulpa" / name)
        for c in cands:
            if c.is_file():
                self.open_file(str(c))
                return
        QDesktopServices.openUrl(QUrl("https://github.com/LoQiseaking69/Tulpa/tree/main/docs"))

    def show_loqi(self) -> None:
        """What LoQi adds, its plans and support, with links to sign up and to support."""
        box = QMessageBox(self)
        box.setWindowTitle("LoQi Workspace")
        box.setIcon(QMessageBox.Information)
        box.setTextFormat(Qt.RichText)
        box.setText(loqi.offer_html())
        open_btn = box.addButton("Open LoQi plans", QMessageBox.AcceptRole)
        support_btn = box.addButton("See support plans", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Close)
        self._loqi_box = box  # kept for tests
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl(loqi.plans_url(self.settings.value("loqi/url", "") or None)))
        elif box.clickedButton() is support_btn:
            QDesktopServices.openUrl(QUrl(loqi.SUPPORT_URL))

    def about(self) -> None:
        QMessageBox.about(self, "About .RAV IDE",
                          "<h3>.RAV IDE</h3><p>Simulation suite and development environment for Tulpa "
                          "(formerly HermiSim).</p>"
                          f"<p>{self.runs.tc.version if self.runs.tc else 'tulpa not found'} · MuJoCo physics · "
                          "Qt for Python (PySide6, LGPLv3)</p>"
                          "<p>© HermiTech LLC — Business Source License 1.1</p>"
                          "<p>Uses open-source components under their own licenses — Help ▸ Open-Source Licenses.</p>")

    # ------------------------------------------------------------------ packages
    def package_client(self):
        """A client for the current project, toolchain and registry setting (cheap; made per use)."""
        from tulpa_bridge.packages import PackageClient
        tc = self.runs.tc or self.runs.ensure_toolchain(self.settings.value("toolchain/path", "") or None)
        key = (str(tc.binary) if tc else None, self.project_dir, self.settings.value("packages/registry", "") or None)
        if getattr(self, "_pkg_client_key", None) != key:
            self._pkg_client_key = key
            self._pkg_client = PackageClient(tc, self.project_dir, key[2])
        return self._pkg_client

    def _package_tab(self, kind: str, ident: str):
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if getattr(w, "pkg_tab", None) == (kind, ident):
                self.tabs.setCurrentIndex(i)
                return w
        return None

    def _purchases_changed(self) -> None:
        """Purchases were restored: every open package page re-checks what this key owns."""
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if getattr(w, "pkg_tab", (None,))[0] == "package" and hasattr(w, "recheck_owned"):
                w.recheck_owned()

    def open_package(self, name: str) -> None:
        if self._package_tab("package", name):
            return
        from gui.ide.packages_panel import PackageDetail
        w = PackageDetail(name, self.package_client, self.pkg_jobs)
        w.pkg_tab = ("package", name)
        w.open_author.connect(self.open_author)
        w.open_package.connect(self.open_package)
        w.status.connect(lambda m: self.statusBar().showMessage(m, 6000))
        w.changed.connect(self._packages_changed)
        self.tabs.setCurrentIndex(self.tabs.addTab(w, w.title_for_tab()))

    def open_author(self, ident: str) -> None:
        if self._package_tab("author", ident):
            return
        from gui.ide.packages_panel import AuthorPage
        w = AuthorPage(ident, self.package_client, self.pkg_jobs)
        w.pkg_tab = ("author", ident)
        w.open_package.connect(self.open_package)
        i = self.tabs.addTab(w, w.title_for_tab())
        self.tabs.setCurrentIndex(i)
        # retitle once the profile (and its handle) has loaded
        QTimer.singleShot(1500, lambda: self._retitle_pkg(w))

    def _retitle_pkg(self, w) -> None:
        i = self.tabs.indexOf(w)
        if i >= 0:
            self.tabs.setTabText(i, w.title_for_tab())

    def publish_package(self, folder: str = "") -> None:
        from gui.ide.packages_panel import PublishDialog
        folder = folder or (self.project_dir or "")
        if not folder or not (Path(folder) / "tulpa.json").is_file():
            d = QFileDialog.getExistingDirectory(self, "Package folder (with tulpa.json)", folder or str(Path.home()))
            if not d:
                return
            folder = d
            if not (Path(folder) / "tulpa.json").is_file():
                QMessageBox.warning(self, "Publish package", f"{folder} has no tulpa.json.\n\n"
                                    "Create one with Packages ▸ Installed ▸ Create tulpa.json, or `tulpa pkg init`.")
                return
        c = self.package_client()
        why = c.available()
        if why:
            QMessageBox.warning(self, "Publish package", why)
            return
        dlg = PublishDialog(folder, c, self.pkg_jobs, parent=self)
        dlg.published.connect(lambda n, v: (self.statusBar().showMessage(f"published {n} {v}", 8000),
                                            self.packages.search(), self.open_package(n)))
        dlg.exec()

    def choose_registry(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        cur = self.settings.value("packages/registry", "") or ""
        url, ok = QInputDialog.getText(
            self, "Package registry",
            "Registry URL for browsing and publishing (https://…, http://127.0.0.1:8470 or file:///path).\n"
            "Leave empty for the toolchain's default. A project's tulpa.json \"registry\" still wins for installs.",
            text=cur)
        if ok:
            self.settings.setValue("packages/registry", url.strip())
            self.packages.project_changed()

    def _packages_changed(self) -> None:
        # dependencies changed on disk: refresh the tree and restart the language server so imports resolve
        self.packages.invalidate()
        if self.project_dir:
            self.tree.set_root(self.project_dir, self.project.get("name"))
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if getattr(w, "pkg_tab", ("",))[0] == "package":
                w._set_actions()
        self._start_lsp()

    # ------------------------------------------------------------------ activity bar / side bar
    def _build_activity_bar(self) -> None:
        self.activity = ActivityBar()
        self.activity.add_view("explorer", "explorer", "Explorer (Ctrl+Shift+E)")
        self.activity.add_view("search", "search", "Search in files (Ctrl+Shift+F)")
        self.activity.add_view("run", "run", "Run & configurations (Ctrl+Shift+D)")
        self.activity.add_view("packages", "packages", "Packages (Ctrl+Shift+X)")
        self.activity.add_toggle("sim", "sim", "Simulator, sensors & robotics")
        self.activity.add_toggle("ai", "ai", "Tulpa AI chat (Ctrl+Alt+B)")
        self.activity.add_toggle("panel", "panel", "Panel: console, terminal, problems… (Ctrl+J)", bottom=True)
        self.activity.add_menu("settings", "settings", "Settings")
        self.activity.view_selected.connect(lambda k: self.show_side(k))
        self.activity.collapse_requested.connect(self.d_side.hide)
        self.activity.toggle_changed.connect(self._activity_toggle)
        self.activity.menu_requested.connect(self._activity_menu)
        tb = QToolBar("Activity Bar", self)
        tb.setObjectName("activityBarTb")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setContextMenuPolicy(Qt.PreventContextMenu)
        tb.setStyleSheet("QToolBar { border:none; padding:0; spacing:0; }")
        tb.addWidget(self.activity)
        self.addToolBar(Qt.LeftToolBarArea, tb)
        self.activity_tb = tb
        # keep the toggles in sync with their docks however they get shown or closed
        self.d_ai.visibilityChanged.connect(lambda _v: self.activity.set_toggle_checked("ai", self.d_ai.isVisible()))
        self.d_sim.visibilityChanged.connect(lambda _v: self.activity.set_toggle_checked("sim", self._sim_shown()))
        self.d_console.visibilityChanged.connect(lambda _v: self.activity.set_toggle_checked("panel", self._panel_shown()))
        self.activity.select("explorer")
        self.activity.set_toggle_checked("ai", True)
        self.activity.set_toggle_checked("sim", True)
        self.activity.set_toggle_checked("panel", True)

    def show_side(self, key: str, focus: bool = False, toggle: bool = False) -> None:
        if toggle and self.d_side.isVisible() and self.activity.current == key:
            # shortcut for the view already showing: collapse, like VS Code
            self.d_side.hide()
            return
        self.d_side.setWindowTitle(self.sidebar.show_page(key))
        self.activity.select(key)
        self.d_side.show()
        if key == "packages":
            self.packages.activate()
        if key == "search" or focus:
            ed = self.editor()
            sel = ed.textCursor().selectedText() if ed else ""
            self.search.focus(sel if sel and "\u2029" not in sel else "")

    def toggle_side(self) -> None:
        if self.d_side.isVisible():
            self.d_side.hide()
        else:
            self.show_side(self.activity.current or "explorer", focus=False)

    def _side_visibility(self, _v) -> None:
        if not self.d_side.isVisible():
            self.activity.select(None)
        elif self.activity.current is None:
            self.activity.select(self._side_key())

    def _side_key(self) -> str:
        i = self.sidebar.stack.currentIndex()
        return next((k for k, v in self.sidebar.pages.items() if v == i), "explorer")

    def _sim_docks(self):
        return (self.d_sim, self.d_sensors, self.d_robotics)

    def _sim_shown(self) -> bool:
        return any(d.isVisible() for d in self._sim_docks())

    def _panel_docks(self):
        return (self.d_console, self.d_terminal, self.d_problems, self.d_proofs, self.d_plots, self.d_network, self.d_logs)

    def _panel_shown(self) -> bool:
        return any(d.isVisible() for d in self._panel_docks())

    def _activity_toggle(self, key: str, on: bool) -> None:
        if key == "ai":
            self.show_ai(focus=on) if on else self.d_ai.hide()
        elif key == "sim":
            for d in self._sim_docks():
                d.setVisible(on)
            if on:
                self.d_sim.raise_()
        elif key == "panel":
            self.toggle_panel(on)

    def _activity_menu(self, key: str, pos) -> None:
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addAction("Tulpa Toolchain…", self.choose_toolchain)
        m.addAction("Package Registry…", self.choose_registry)
        m.addAction("Tulpa AI…", lambda: (self.show_ai(), self.ai.open_settings()))
        m.addAction("Restart Language Server", self._start_lsp)
        m.addSeparator()
        m.addAction("Reset Layout", self.reset_layout)
        m.addAction("Diagnostics…", self.doctor)
        m.addAction("Open-Source Licenses", self.show_licenses)
        m.exec(pos)

    def toggle_panel(self, on: Optional[bool] = None) -> None:
        if on is None:
            on = not self._panel_shown()
        for d in self._panel_docks():
            d.setVisible(on)
        if on:
            self.d_console.raise_()
        self.activity.set_toggle_checked("panel", on)

    def show_ai(self, focus: bool = False) -> None:
        self.d_ai.show()
        self.d_ai.raise_()
        self.activity.set_toggle_checked("ai", True)
        if focus:
            self.ai.focus_input()

    def toggle_ai(self) -> None:
        if self.d_ai.isVisible():
            self.d_ai.hide()
        else:
            self.show_ai(focus=True)

    def _run_from_panel(self, cfg) -> None:
        if cfg is None:
            self.run_kind("run")
        else:
            self.save_all()
            self.start(cfg)

    def _run_panel_action(self, key: str) -> None:
        handlers = {"stop": self.runs.stop, "prove": self.prove_current, "firmware": self.build_firmware,
                    "deploy": self.deploy_project, "diagram": self.show_machines}
        (handlers.get(key) or (lambda: self.run_kind(key)))()

    # ------------------------------------------------------------------ layout persistence
    LAYOUT_VERSION = 3

    def _save_layout(self) -> None:
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.setValue("window/state", self.saveState(self.LAYOUT_VERSION))
        self.settings.setValue("window/side", self.activity.current or "")

    def _restore_layout(self) -> None:
        self._default_state = self.saveState(self.LAYOUT_VERSION)
        geo, state = self.settings.value("window/geometry"), self.settings.value("window/state")
        restored = False
        try:
            if geo is not None:
                restored = bool(self.restoreGeometry(geo)) and self._on_a_screen()
            if state is not None:
                self.restoreState(state, self.LAYOUT_VERSION)
        except (TypeError, ValueError):
            restored = False
        if not restored:
            self.place_centered()
            self.fit_layout_to_screen()
        side = self.settings.value("window/side", "explorer")
        if side in self.sidebar.pages:
            self.d_side.setWindowTitle(self.sidebar.show_page(side))
        self.activity.select(side if side and self.d_side.isVisible() else None)
        self.activity_tb.setVisible(True)
        self.activity.set_toggle_checked("ai", self.d_ai.isVisible())
        self.activity.set_toggle_checked("sim", self._sim_shown())
        self.activity.set_toggle_checked("panel", self._panel_shown())

    # first launch (e.g. right after the installer): a comfortable window centred on the screen,
    # with a visible margin around it — not maximised, not edge to edge
    WINDOW_FRACTION = 0.84
    MAX_SIZE = (1720, 1060)
    MIN_SIZE = (1024, 680)

    # below these sizes the window opens maximised: a margin around it would only cost editor space
    COMPACT_BELOW = (1440, 860)
    # the simulator column opens on its own only when the editor still gets a usable width
    SIM_COLUMN_FROM = 1560

    def _avail(self):
        scr = self._target_screen()
        return scr.availableGeometry() if scr is not None else None

    def fit_layout_to_screen(self) -> None:
        """First launch / Reset Layout: proportion the columns to the screen so the editor stays the
        main area. On smaller screens the simulator starts closed (one click on the activity bar
        opens it) and Tulpa AI and the side bar take narrower columns."""
        avail = self._avail()
        if avail is None:
            return
        aw, ah = avail.width(), avail.height()
        if self.isVisible() and not self.isMaximized():
            aw, ah = min(aw, self.width()), min(ah, self.height())
        sim = aw >= self.SIM_COLUMN_FROM
        for d in self._sim_docks():
            d.setVisible(sim)
        if sim:
            self.d_sim.raise_()
        side_w = max(200, min(270, int(aw * 0.17)))
        ai_w = max(260, min(360, int(aw * 0.23)))
        docks, widths = [self.d_side, self.d_ai], [side_w, ai_w]
        if sim:
            docks.append(self.d_sim)
            widths.append(max(360, min(460, int(aw * 0.24))))
        self.resizeDocks(docks, widths, Qt.Horizontal)
        self.resizeDocks([self.d_console], [max(150, min(250, int(ah * 0.24)))], Qt.Vertical)
        # whatever is left open must fit: drop the side bar before anything else on tiny screens
        if self.minimumSizeHint().width() > aw and self.d_side.isVisible():
            self.d_side.hide()
        self.activity.set_toggle_checked("sim", self._sim_shown())
        self.activity.set_toggle_checked("ai", self.d_ai.isVisible())
        self.activity.select(self.activity.current if self.d_side.isVisible() else None)

    def _target_screen(self):
        from PySide6.QtGui import QCursor, QGuiApplication
        return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    def place_centered(self) -> None:
        scr = self._target_screen()
        if scr is None:
            self.resize(1440, 900)
            return
        avail = scr.availableGeometry()                      # excludes the taskbar
        if avail.width() < self.COMPACT_BELOW[0] or avail.height() < self.COMPACT_BELOW[1]:
            # small screen (laptop, VM window): use all of it, like any native app would
            self.resize(min(self.width(), avail.width()), min(self.height(), avail.height()))
            self.move(avail.topLeft())
            if self.isVisible():
                self.showMaximized()
            else:
                self.setWindowState(self.windowState() | Qt.WindowMaximized)
            return
        w = int(min(self.MAX_SIZE[0], max(min(self.MIN_SIZE[0], avail.width()), avail.width() * self.WINDOW_FRACTION)))
        h = int(min(self.MAX_SIZE[1], max(min(self.MIN_SIZE[1], avail.height()), avail.height() * self.WINDOW_FRACTION)))
        if self.isMaximized() or self.isFullScreen():
            self.showNormal()
        self.resize(w, h)
        # centre the frame (title bar included) once the native frame size is known
        fw = self.frameGeometry().width() - self.geometry().width()
        fh = self.frameGeometry().height() - self.geometry().height()
        w, h = self.width(), self.height()                   # after the minimum-size clamp
        x = avail.x() + (avail.width() - (w + fw)) // 2
        y = avail.y() + (avail.height() - (h + fh)) // 2
        # on a screen smaller than the window's minimum size, keep the title bar reachable
        self.move(max(avail.x(), x), max(avail.y(), y))

    def _on_a_screen(self) -> bool:
        """False when the saved geometry is off every monitor (e.g. a display was unplugged)."""
        from PySide6.QtGui import QGuiApplication
        g = self.frameGeometry()
        title = g.adjusted(0, 0, 0, -(g.height() - 40))      # the title bar strip must be reachable
        for scr in QGuiApplication.screens():
            a = scr.availableGeometry()
            inter = a.intersected(title)
            if inter.width() >= 120 and inter.height() >= 20 and g.width() <= a.width() + 16:
                return True
        return False

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if not getattr(self, "_placed", False):
            self._placed = True
            if self.settings.value("window/geometry") is None:
                # the native frame exists now: place again with the real title-bar size, then
                # proportion the columns to the window's final size
                QTimer.singleShot(0, self.place_centered)
                QTimer.singleShot(60, self.fit_layout_to_screen)

    def reset_layout(self) -> None:
        self.restoreState(self._default_state, self.LAYOUT_VERSION)
        for d in (self.d_side, self.d_ai, *self._sim_docks(), *self._panel_docks()):
            d.show()
        self.d_sim.raise_()
        self.d_console.raise_()
        self.show_side("explorer", focus=False)
        self.activity_tb.setVisible(True)
        self.a_activity.setChecked(True)
        for k in ("ai", "sim", "panel"):
            self.activity.set_toggle_checked(k, True)
        self.place_centered()
        self.fit_layout_to_screen()

    # ------------------------------------------------------------------ Tulpa AI glue
    def _ai_context(self, light: bool = False) -> dict:
        """What Tulpa AI may see. ``light`` skips the project scan (chat mode, status label)."""
        ed = self.editor()
        tc = self.runs.tc
        c = {"project_dir": self.project_dir, "project_name": self.project.get("name"),
             "tulpa_version": tc.version if tc else "", "file": None, "text": None, "selection": "",
             "language": "tulpa", "open_files": {}}
        if ed is not None:
            c["file"] = ed.path
            c["text"] = ed.toPlainText()
            cur = ed.textCursor()
            if cur.hasSelection():
                c["selection"] = cur.selectedText().replace("\u2029", "\n")
                c["selection_line"] = ed.document().findBlock(cur.selectionStart()).blockNumber() + 1
            suffix = Path(ed.path).suffix.lower() if ed.path else ".rav"
            c["language"] = {".xml": "xml", ".urdf": "xml", ".mjcf": "xml", ".json": "json",
                             ".md": "markdown"}.get(suffix, "tulpa")
            if ed.path and self.project_dir:
                try:
                    c["rel"] = str(Path(ed.path).resolve().relative_to(Path(self.project_dir).resolve()))
                except ValueError:
                    pass
        if light:
            return c
        for e in self.editors():
            if e.path:
                c["open_files"][e.path] = e.toPlainText()
        if self.project_dir:
            # the project's other Tulpa sources, so agent runs see imports that aren't open
            root = Path(self.project_dir)
            found = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in
                                     ("out", "build", "target", "weights", "node_modules", "__pycache__"))
                found += [Path(dirpath) / f for f in sorted(filenames) if f.endswith((".rav", ".tlp"))]
                if len(found) >= 40:
                    break
            for p in found[:40]:
                if str(p) not in c["open_files"] and p.stat().st_size < 64_000:
                    try:
                        c["open_files"][str(p)] = p.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        pass
        return c

    def _ai_insert(self, text: str) -> bool:
        ed = self.editor()
        if ed is None:
            return False
        ed.textCursor().insertText(text)
        ed.setFocus()
        return True

    def _ai_apply(self, dest: Path, text: str) -> bool:
        """Applies an approved agent change: into the open editor (undoable) or a new/closed file."""
        for ed in self.editors():
            if ed.path and Path(ed.path).resolve() == dest:
                cur = ed.textCursor()
                cur.beginEditBlock()
                cur.select(QTextCursor.Document)
                cur.insertText(text)
                cur.endEditBlock()
                self.tabs.setCurrentWidget(ed)
                return True
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".ravide-tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, dest)
        except OSError as exc:
            QMessageBox.warning(self, "Tulpa AI", f"Could not write {dest}: {exc}")
            return False
        self.open_file(str(dest))
        return True

    def ask_ai_selection(self) -> None:
        ed = self.editor()
        self.show_ai()
        if ed is None or not ed.textCursor().hasSelection():
            self.ai.attach_sel.setChecked(True)
            self.ai.focus_input()
            return
        self.ai.attach_sel.setChecked(True)
        self.ai.focus_input("Explain this code: ")

    def _ai_quick(self, prompt: str) -> None:
        if self.editor() is None:
            self.console.append("open a file first", "warn")
            return
        self.show_ai()
        self.ai.attach_file.setChecked(True)
        self.ai.ask(prompt, "chat")

    def _ai_fix_problems(self) -> None:
        ed = self.editor()
        if ed is None:
            self.console.append("open a file first", "warn")
            return
        diags = self.problems.items_for(ed.path) if hasattr(self.problems, "items_for") else []
        listing = "\n".join(diags[:30])
        self.show_ai()
        self.ai.ask(f"Fix the problems in {Path(ed.path or 'this file').name}"
                    + (f":\n{listing}" if listing else " so that it passes tulpa check and its tests."), "fix")

    def _editor_menu(self, ed, pos) -> None:
        m = ed.createStandardContextMenu()
        m.addSeparator()
        has_sel = ed.textCursor().hasSelection()
        a = m.addAction("Ask Tulpa AI About Selection" if has_sel else "Ask Tulpa AI…", self.ask_ai_selection)
        a.setShortcut(QKeySequence("Ctrl+Shift+L"))
        if has_sel:
            m.addAction("Explain Selection with Tulpa AI", lambda: (
                self.show_ai(), self.ai.attach_sel.setChecked(True), self.ai.ask("Explain this code.", "chat")))
        m.addAction("Find Bugs in This File", lambda: self._ai_quick(
            "Review this file for bugs, unit/contract mistakes and unsafe behaviour. Be specific, cite lines."))
        m.addSeparator()
        m.addAction("Go to Definition", ed.goto_definition)
        m.addAction("Toggle Comment", ed.toggle_comment)
        m.exec(ed.viewport().mapToGlobal(pos))

    def show_licenses(self) -> None:
        cands = [ROOT / "THIRD_PARTY_NOTICES.md"]
        text = next((c.read_text(encoding="utf-8") for c in cands if c.is_file()),
                    "THIRD_PARTY_NOTICES.md is missing from this installation.")
        dlg = QDialog(self)
        dlg.setWindowTitle("Open-source licenses")
        dlg.resize(820, 640)
        lay = QVBoxLayout(dlg)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        view.setMarkdown(text)
        lay.addWidget(view)
        lic = ROOT / "licenses"
        row = QHBoxLayout()
        if lic.is_dir():
            b = QPushButton("Open license texts folder")
            b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(lic))))
            row.addWidget(b)
        row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        row.addWidget(bb)
        lay.addLayout(row)
        dlg.exec()

    def closeEvent(self, e) -> None:  # noqa: N802
        dirty = [ed for ed in self.editors() if ed.document().isModified()]
        if dirty:
            r = QMessageBox.question(self, "Unsaved changes", f"Save {len(dirty)} modified file(s)?",
                                     QMessageBox.SaveAll | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                e.ignore()
                return
            if r == QMessageBox.SaveAll:
                self.save_all()
        self._save_layout()
        self.ai.shutdown()
        self.search.shutdown()
        self.runs.stop()
        self.terminal.shutdown()
        if self.lsp:
            self.lsp.stop()
        self.simulation.stop()
        super().closeEvent(e)
