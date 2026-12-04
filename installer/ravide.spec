# PyInstaller spec — .RAV IDE one-folder bundle (Windows, Linux, macOS).
#
#   pyinstaller installer/ravide.spec --noconfirm
#
# Expects the Tulpa toolchain staged at build/toolchain/{bin,lib/tulpa,share/doc/tulpa}
# (installer/windows/build.ps1 and installer/stage_toolchain.py do this).
# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

sys.path.insert(0, str(Path(SPECPATH).resolve().parent / "tools"))
from license_guard import GPL_ONLY_QT, is_gpl_only_qt  # noqa: E402

ROOT = Path(SPECPATH).resolve().parent
STAGE = ROOT / "build" / "toolchain"
WIN = sys.platform == "win32"

datas = [
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "models"), "models"),
    (str(ROOT / "workspace"), "workspace"),
    (str(ROOT / "gui" / "styles.py"), "gui"),
    # LGPL v3 notices for Qt / PySide6 and the other third-party licenses (Help ▸ Open-Source Licenses)
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    (str(ROOT / "licenses"), "licenses"),
]
if STAGE.is_dir():
    datas.append((str(STAGE), "toolchain"))
else:
    print("WARNING: build/toolchain missing — bundle will rely on a tulpa on PATH", file=sys.stderr)

datas += collect_data_files("mujoco")
datas += collect_data_files("pyqtgraph", includes=["**/*.png", "**/*.svg"])
binaries = collect_dynamic_libs("mujoco")
# GLFW: MuJoCo's offscreen GL context on Windows/macOS (and Linux with a display) is a hidden
# glfw window. The pip `glfw` wheel ships the native library *inside the package*
# (glfw/glfw3.dll, glfw/x11/libglfw.so, ...), which PyInstaller doesn't pick up by itself —
# without it every frame fails with "Failed to load GLFW3 shared library".
datas += collect_data_files("glfw", include_py_files=False)
binaries += collect_dynamic_libs("glfw")
datas += collect_data_files("OpenGL")

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        "gui.ide.window", "gui.ide.editor", "gui.ide.panels", "gui.ide.plots", "gui.ide.vcd_view",
        "gui.ide.machine_view", "gui.ide.run_manager", "gui.ide.theme", "gui.ide.highlighter",
        "gui.ide.userdata", "gui.main_window", "tulpa_bridge.cosim_server", "tulpa_bridge.runner",
        "tulpa_bridge.lsp_client", "pyqtgraph", "numpy",
        "gui.ide.activity", "gui.ide.ai_chat", "gui.ide.icons", "tulpa_bridge.ai_client", "tulpa_bridge.credentials",
        "PySide6.QtSvg", "keyring", "keyring.backends",
    ] + collect_submodules("keyring.backends")
      + (["win32ctypes", "win32ctypes.core", "win32ctypes.pywin32"] if WIN else []) + collect_submodules("OpenGL.platform") + collect_submodules("OpenGL.arrays")
      + collect_submodules("mujoco.egl") + collect_submodules("mujoco.osmesa") + collect_submodules("mujoco.glfw")
      + collect_submodules("mujoco.rendering") + collect_submodules("glfw") + ["physics_engine.gl_backend"],
    # PyQt is GPL/commercial-only: never bundle it, even if it happens to be installed on the build
    # machine (pyqtgraph would otherwise pick it up). Qt modules that the open-source edition offers
    # only under the GPL are excluded too; tools/license_guard.py --bundle double-checks the output.
    excludes=["tkinter", "matplotlib", "pandas", "scipy", "cv2", "IPython", "pytest",
              "PyQt5", "PyQt6", "PyQt5.sip", "PyQt6.sip", "sip"]
             + [f"PySide6.{m}" for m in GPL_ONLY_QT],
    noarchive=False,
)
# PyInstaller's Qt hook collects every platform-input-context plugin, which drags in Qt Virtual
# Keyboard (GPL-only in Qt's open-source edition). Drop all GPL-only Qt files from the bundle;
# tools/license_guard.py --bundle verifies the result in the build script.
# Qt 6.7+ uses the ICU that ships with Windows 10 1903+ (system32\icuuc.dll); never bundle a copy
# that happened to be found on the build machine.
def _excluded(dest: str) -> bool:
    n = Path(dest).name.lower()
    return is_gpl_only_qt(dest) or n in ("icuuc.dll", "icuin.dll", "icu.dll")


_dropped = [e[0] for e in a.binaries + a.datas if _excluded(e[0])]
a.binaries = [e for e in a.binaries if not _excluded(e[0])]
a.datas = [e for e in a.datas if not _excluded(e[0])]
if _dropped:
    print("license: dropped GPL-only Qt files:", ", ".join(sorted(set(_dropped))), file=sys.stderr)
pyz = PYZ(a.pure)

icon = str(ROOT / "assets" / "logo" / "ravide.ico")
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="RAVIDE",
    console=False,
    icon=icon,
    version=(str(ROOT / "build" / "version_info.txt") if (ROOT / "build" / "version_info.txt").is_file()
             else str(ROOT / "installer" / "windows" / "version_info.txt")) if WIN else None,
    disable_windowed_traceback=False,
)
# Console twin for the headless co-sim runner (`ravide-cli run file.rav --model m.xml`).
cli = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ravide-cli",
    console=True,
    icon=icon,
)
coll = COLLECT(exe, cli, a.binaries, a.datas, strip=False, upx=False, name="RAVIDE")
