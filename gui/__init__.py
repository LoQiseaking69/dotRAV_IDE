""".RAV IDE GUI package — PySide6-based simulation interface."""

import os as _os

# PySide6 (LGPL) is the only Qt binding this product may load: stop pyqtgraph & co. from picking a
# GPL/commercial PyQt that happens to be installed. Set here too so tools/tests that import the GUI
# without going through main.py get the same guarantee.
_os.environ["PYQTGRAPH_QT_LIB"] = "PySide6"
_os.environ["QT_API"] = "pyside6"
