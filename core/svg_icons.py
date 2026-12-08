# yl-soft — Iconos simbólicos SVG almacenados en JSON (sin emojis ni glifos).
#
# resources/icons/symbols.json: {"nombre": {"viewBox": "...", "svg": "<svg ...>"}}
# El SVG usa `currentColor`; aquí se sustituye por el color pedido.

from __future__ import annotations

import base64
import json
import os
from functools import lru_cache

_JSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "resources", "icons", "symbols.json")


@lru_cache(maxsize=1)
def _load() -> dict:
    try:
        with open(_JSON, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def svg_source(name: str, color: str = "#000000") -> str:
    """SVG (texto) del icono con currentColor reemplazado. '' si no existe."""
    entry = _load().get(name)
    if not entry:
        return ""
    return entry["svg"].replace("currentColor", color)


def svg_data_uri(name: str, color: str = "#000000") -> str:
    """data: URI para usar en <img src=...> dentro de texto enriquecido."""
    svg = svg_source(name, color)
    if not svg:
        return ""
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def has_svg(name: str) -> bool:
    return name in _load()


def svg_pixmap(name: str, size: int = 16, color: str = "#000000",
               dpr: float = 1.0, opacity: float = 1.0):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    phys = max(1, round(size * dpr))
    pm = QPixmap(phys, phys)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    svg = svg_source(name, color)
    if svg and opacity < 1.0:
        svg = svg.replace("<svg ", f"<svg opacity='{opacity:.3f}' ", 1)
    if svg:
        r = QSvgRenderer(svg.encode("utf-8"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        from PySide6.QtCore import QRectF
        r.render(p, QRectF(0, 0, size, size))
        p.end()
    return pm


def svg_icon(name: str, size: int = 16, color: str = "#000000"):
    from PySide6.QtGui import QIcon
    return QIcon(svg_pixmap(name, size, color))
