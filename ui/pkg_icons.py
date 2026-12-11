# -*- coding: utf-8 -*-
"""Iconos de origen de paquete: sistema (logo de la distro), AppImage, Flatpak.

Los SVG viven en resources/icons/pkg y se dibujan con QSvgRenderer, así que no
dependen del tema de iconos del escritorio.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel

from core.i18n import tr

_DIR = Path(__file__).resolve().parent.parent / "resources" / "icons" / "pkg"
_FILES = {"system": "system.svg", "flatpak": "flatpak.svg", "appimage": "appimage.svg"}
_LABEL_KEYS = {
    "system": "updates_type_system",
    "flatpak": "updates_type_flatpak",
    "appimage": "updates_type_appimage",
}


def pkg_kind(update: dict) -> str:
    """'system' | 'flatpak' | 'appimage' según el campo type/manager."""
    raw = str(update.get("type") or update.get("manager") or "").lower()
    if raw in ("flatpak", "appimage"):
        return raw
    return "system"


def package_kind(pkg) -> str:
    """'system' | 'flatpak' | 'appimage' para un objeto Package."""
    value = str(getattr(getattr(pkg, "source", None), "value", "") or "").lower()
    return value if value in ("flatpak", "appimage") else "system"


_SOURCE_KEY_KIND = {"xbps": "system", "system": "system",
                    "flatpak": "flatpak", "appimage": "appimage"}


def source_key_icon(key: str, size: int = 16) -> QIcon:
    """Icono de origen para una clave de filtro ('xbps', 'flatpak',
    'appimage'); icono vacío para 'all' u otras."""
    kind = _SOURCE_KEY_KIND.get(str(key or "").lower())
    return QIcon(pkg_pixmap(kind, size)) if kind else QIcon()


def pkg_kind_label(kind: str) -> str:
    return tr(_LABEL_KEYS.get(kind, _LABEL_KEYS["system"]))


@lru_cache(maxsize=None)
def _renderer(kind: str) -> QSvgRenderer | None:
    path = _DIR / _FILES.get(kind, _FILES["system"])
    renderer = QSvgRenderer(str(path))
    renderer.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
    return renderer if renderer.isValid() else None


def pkg_pixmap(kind: str, size: int, dpr: float | None = None, width: int | None = None) -> QPixmap:
    """Pixmap de `size` px de alto (y `width` de ancho; cuadrado por defecto),
    centrado y nítido en HiDPI."""
    if dpr is None:
        screen = QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
    px = max(1, int(round(size * dpr)))
    pw = max(1, int(round((width or size) * dpr)))
    pixmap = QPixmap(pw, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = _renderer(kind)
    if renderer is not None:
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        renderer.render(painter, QRectF(0, 0, pw, px))
        painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


class PkgTypeBadge(QLabel):
    """Icono pequeño que distingue sistema / Flatpak / AppImage."""

    def __init__(self, kind: str, size: int = 26, parent=None, tooltip: str = ""):
        super().__init__(parent)
        self.kind = kind
        self._size = size
        self.setFixedSize(size + 2, size + 2)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setPixmap(pkg_pixmap(kind, size))
        self.setToolTip(tooltip or pkg_kind_label(kind))

    @classmethod
    def for_package(cls, pkg, size: int = 26, parent=None) -> "PkgTypeBadge":
        """Insignia de origen de un Package; el tooltip conserva la etiqueta
        clásica (CuerdOS, Flatpak, am-FUSION…)."""
        return cls(package_kind(pkg), size, parent, tooltip=pkg.source_label)

    def set_package(self, pkg) -> None:
        self.kind = package_kind(pkg)
        self.setPixmap(pkg_pixmap(self.kind, self._size))
        self.setToolTip(pkg.source_label)
