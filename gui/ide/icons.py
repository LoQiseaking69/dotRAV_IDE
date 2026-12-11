"""Line icons for the activity bar and panel headers.

The icons are original 24×24 SVG line drawings (HermiTech, same licence as the IDE) rendered
with QtSvg (LGPL) straight to pixmaps, so no image-format plugin or icon font is needed.
``currentColor`` is replaced by the requested colour.
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from gui.ide import theme

_HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
         'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">')

PATHS = {
    # two stacked documents
    "explorer": '<path d="M8 3h7l4 4v11a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/>'
                '<path d="M15 3v4h4"/><path d="M4 7v13a1 1 0 0 0 1 1h10"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.5 5.5"/>',
    # play triangle with a small gear-ish dot: run & configurations
    "run": '<path d="M6 4.5v15l12-7.5z"/><circle cx="18.5" cy="18.5" r="2"/>',
    # cube: simulator
    "sim": '<path d="M12 2.8l8 4.6v9.2l-8 4.6-8-4.6V7.4z"/><path d="M4 7.4l8 4.6 8-4.6"/><path d="M12 12v9.2"/>',
    # robot arm
    "robotics": '<circle cx="6" cy="18" r="2.2"/><path d="M7.6 16.4l4.4-6.4"/><circle cx="12.8" cy="8.8" r="1.6"/>'
                '<path d="M14.2 8.2l4.3-2.4"/><path d="M18.5 5.8l1.5 2.6M18.5 5.8l2.2-1.3"/><path d="M3 21h7"/>',
    # chat bubble with spark: Tulpa AI
    "ai": '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4.5 4v-4h0'
          'A1.5 1.5 0 0 1 4 14.5z"/><path d="M12 6.5l1 2.2 2.2 1-2.2 1-1 2.2-1-2.2-2.2-1 2.2-1z"/>',
    "panel": '<rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M3 14h18"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v2.6M12 18.9v2.6M4.6 4.6l1.8 1.8M17.6 17.6l1.8 1.8'
                'M2.5 12h2.6M18.9 12h2.6M4.6 19.4l1.8-1.8M17.6 6.4l1.8-1.8"/>',
    "send": '<path d="M4 12l16-8-6 16-2.5-6.5z"/><path d="M11.5 13.5L20 4"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "refresh": '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    # archive box with a down arrow: packages
    "packages": '<rect x="3" y="4" width="18" height="4.5" rx="1"/><path d="M4.5 8.5V19a1 1 0 0 0 1 1h13'
                'a1 1 0 0 0 1-1V8.5"/><path d="M12 11v6"/><path d="M9.5 14.5L12 17l2.5-2.5"/>',
    "file": '<path d="M7 3h7l4 4v13a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M14 3v4h4"/>',
}


@lru_cache(maxsize=256)
def pixmap(name: str, color: str, size: int = 24, dpr: float = 2.0) -> QPixmap:
    svg = (_HEAD + PATHS[name] + "</svg>").replace("currentColor", color)
    r = QSvgRenderer(QByteArray(svg.encode()))
    px = int(size * dpr)
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r.render(p, QRectF(0, 0, px, px))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str = theme.MUTED, active: str = theme.TEXT, selected: str = theme.CYAN,
         size: int = 24) -> QIcon:
    """Muted when idle, bright on hover/active, cyan when checked."""
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Normal, QIcon.Off)
    ic.addPixmap(pixmap(name, active, size), QIcon.Active, QIcon.Off)
    ic.addPixmap(pixmap(name, selected, size), QIcon.Normal, QIcon.On)
    ic.addPixmap(pixmap(name, selected, size), QIcon.Active, QIcon.On)
    ic.addPixmap(pixmap(name, theme.LINE2, size), QIcon.Disabled, QIcon.Off)
    return ic


def size(n: int = 24) -> QSize:
    return QSize(n, n)
