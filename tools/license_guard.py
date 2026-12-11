"""Keeps .RAV IDE commercially distributable.

* **Source scan.** Fails if any Python file imports PyQt5/PyQt6/PyQt-*-sip (GPL / commercial) or a
  Qt module that the Qt open-source edition offers only under the GPL (Qt Charts, Data
  Visualization, Graphs, …).
* **Bundle scan.** With ``--bundle DIR`` it also fails if a PyInstaller output folder contains
  PyQt, or the libraries of those GPL-only Qt modules, or misses the LGPL notices.

    python tools/license_guard.py                    # source tree (also runs in pytest)
    python tools/license_guard.py --bundle dist/RAVIDE
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Qt add-ons that the open-source edition licenses under GPL only (plus commercial).
GPL_ONLY_QT = [
    "QtCharts", "QtDataVisualization", "QtGraphs", "QtGraphsWidgets", "QtVirtualKeyboard", "QtQuick3D",
    "QtQuick3DPhysics", "QtQuickTimeline", "QtLottie", "QtCoap", "QtMqtt", "QtHttpServer",
    "QtNetworkAuth", "QtShaderTools", "QtWaylandCompositor",
]
FORBIDDEN_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(?:PyQt[456]\b|PyQt[456]_sip\b|sip\b|PySide6\.(?:%s)\b)" % "|".join(GPL_ONLY_QT),
    re.M)
_GPL_TOKENS = tuple("qt" + m[2:].lower() for m in GPL_ONLY_QT) + tuple("qt6" + m[2:].lower() for m in GPL_ONLY_QT)


def is_gpl_only_qt(filename: str) -> bool:
    """True for a library/plugin/module file of a GPL-only Qt module, e.g. Qt6VirtualKeyboard.dll,
    libQt6ChartsQml.so.6, platforminputcontexts/qtvirtualkeyboardplugin.dll, PySide6/QtCharts.pyd."""
    n = Path(filename).name.lower()
    if n.startswith("lib"):
        n = n[3:]
    return n.startswith(_GPL_TOKENS) or any(n.startswith(m.lower() + ".") for m in GPL_ONLY_QT)


SKIP = {".git", "build", "dist", "Tulpa", "__pycache__", ".venv", "venv"}


def scan_sources(root: Path = ROOT) -> list[str]:
    bad = []
    me = Path(__file__).resolve()
    for p in root.rglob("*.py"):
        if any(part in SKIP for part in p.relative_to(root).parts) or p.resolve() == me:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in FORBIDDEN_IMPORT.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            bad.append(f"{p.relative_to(root)}:{line}: {m.group(0).strip()}")
    for req in root.glob("requirements*.txt"):
        for i, line in enumerate(req.read_text().splitlines(), 1):
            if re.match(r"\s*pyqt(?!graph)", line, re.I):
                bad.append(f"{req.name}:{i}: {line.strip()} (PyQt is GPL/commercial; use PySide6)")
    return bad


def scan_bundle(bundle: Path) -> list[str]:
    bad = []
    names = [p for p in bundle.rglob("*") if p.is_file()]
    for p in names:
        n = p.name
        if re.match(r"(?i)^(PyQt[456]|sip)", n) or "PyQt" in p.parts:
            bad.append(f"PyQt file in bundle: {p.relative_to(bundle)}")
        if is_gpl_only_qt(n):
            bad.append(f"GPL-only Qt module in bundle: {p.relative_to(bundle)}")
    for need in ("THIRD_PARTY_NOTICES.md", "LGPL-3.0.txt", "GPL-3.0.txt"):
        if not any(p.name == need for p in names):
            bad.append(f"missing {need} in bundle (LGPL notice requirement)")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bundle", type=Path, help="PyInstaller output folder to check as well")
    a = ap.parse_args(argv)
    bad = scan_sources()
    if a.bundle:
        bad += scan_bundle(a.bundle)
    for b in bad:
        print("license-guard:", b, file=sys.stderr)
    print("license-guard: OK" if not bad else f"license-guard: {len(bad)} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
