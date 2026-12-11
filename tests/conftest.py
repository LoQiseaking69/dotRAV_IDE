import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.environ["QT_QPA_PLATFORM"] == "offscreen":
    # a 1920×1080 virtual monitor (the offscreen default is 800×800), so window placement is testable
    import json
    import tempfile
    _cfg = Path(tempfile.gettempdir()) / "ravide-offscreen-1080p.json"
    _cfg.write_text(json.dumps({"screens": [{"name": "s0", "x": 0, "y": 0, "width": 1920, "height": 1080,
                                             "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}))
    os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={_cfg}"
os.environ.setdefault("MUJOCO_GL", "egl")
os.environ["PYQTGRAPH_QT_LIB"] = "PySide6"
os.environ["QT_API"] = "pyside6"
