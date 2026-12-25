# Third-party notices

.RAV IDE is © HermiTech Holdings LLC and licensed under the Business Source License 1.1 (see `LICENSE`
and `LICENSING.md`). It is built on the open-source components below, each under its own
license. Their license terms apply to those components only, not to .RAV IDE itself.

## User interface: Qt 6 and Qt for Python (PySide6)

| Component | License | Source |
|---|---|---|
| Qt 6 (QtCore, QtGui, QtWidgets, QtSvg, QtOpenGL, QtOpenGLWidgets, QtNetwork and their plugins) | GNU LGPL v3 | https://code.qt.io · https://download.qt.io/official_releases/qt/ |
| Qt for Python: PySide6 and shiboken6 | GNU LGPL v3 | https://code.qt.io/cgit/pyside/pyside-setup.git · https://download.qt.io/official_releases/QtForPython/ |

.RAV IDE uses **PySide6**, The Qt Company's official Python binding, under the
**GNU Lesser General Public License v3** (`licenses/LGPL-3.0.txt`, which builds on
`licenses/GPL-3.0.txt`). .RAV IDE does **not** use PyQt (Riverbank Computing), which is
available only under the GPL or a paid commercial license.

How .RAV IDE meets the LGPL v3:

* **Unmodified and dynamically linked.** Qt and PySide6 ship unmodified, as separate shared
  libraries and Python extension modules in the installation's `_internal/PySide6` and
  `_internal/shiboken6` folders. They are not compiled into the .RAV IDE executable.
* **Replaceable.** The installation is a normal folder, not a single packed executable. You may
  replace those libraries with your own compatible builds of the same Qt and PySide6 version, and
  you may reverse-engineer .RAV IDE to the extent needed to debug such changes.
* **Source code.** The complete source of the exact Qt and PySide6 versions shipped is available
  at the links above. On request, for at least three years after we ship a given version,
  HermiTech Holdings LLC will also provide that source for no more than the cost of distribution. Contact
  us through https://github.com/LoQiseaking69.
* **Only LGPL modules.** The installer contains only Qt modules available under the LGPL. The build
  rejects Qt modules that are available only under the GPL or a commercial license (for example Qt
  Charts, Qt Data Visualization, Qt Graphs, Qt Virtual Keyboard and Qt Quick 3D). See
  `tools/license_guard.py`.

Qt also contains third-party code with its own notices. The list for each Qt release is at
https://doc.qt.io/qt-6/licenses-used-in-qt.html.

## Other components shipped in the installer

| Component | License |
|---|---|
| pyqtgraph (plots; despite the name, it runs here on PySide6) | MIT |
| NumPy | BSD-3-Clause (and the bundled licenses listed by NumPy) |
| MuJoCo | Apache-2.0 |
| PyOpenGL | BSD-3-Clause |
| pyGLFW (`glfw`) | MIT. Its bundled GLFW library is under the zlib/libpng license. |
| keyring, jaraco.classes, jaraco.functools, jaraco.context, more-itertools | MIT |
| pywin32-ctypes (Windows only, used by keyring) | BSD-3-Clause |
| PyYAML | MIT |
| CPython runtime | Python Software Foundation License v2 |
| PyInstaller bootloader | GPL v2 with the PyInstaller bootloader exception, which allows distributing bundled applications under any license |
| Tulpa toolchain | Business Source License 1.1, © HermiTech Holdings LLC |

The full license texts are in the installation's `licenses/` folder and in each package's
`*.dist-info` metadata inside `_internal/`.

## Tulpa AI

The Tulpa AI chat panel is a client of HermiTech's hosted Tulpa AI service. Using the service is
governed by your Tulpa AI plan, not by the licenses above. The panel sends your messages, and
only when you attach them, the current file, the selection and (in Agent mode) the project's Tulpa
sources.
