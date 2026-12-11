# Yelena Software — Cuadrícula de tarjetas compartida (Inicio y Búsqueda)
#
# Una única definición de la densidad y del aspecto de las tarjetas en
# cuadrícula: columnas, alto, separación y cuerpo de la tarjeta. HomePage y
# SearchPage la reutilizan, así que ambas se ven y se comportan igual.

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from backend.models import Package
from core.i18n import tr
from .icon_widget import AppIconWidget
from .native_widgets import BadgeLabel, MultilineElideLabel

GRID_COLS = 4          # máximo de columnas
CARD_H = 184           # alto fijo de cada tarjeta
CARD_SPACING = 10      # separación horizontal y vertical
CONTENT_RATIO = 0.8    # parte del ancho disponible que ocupa el contenido
MIN_CONTENT_W = 360


def content_width(available: int) -> int:
    """Ancho del área de contenido: 80% del disponible (mín. 360 px)."""
    return max(MIN_CONTENT_W, int(available * CONTENT_RATIO))


def grid_columns(content_w: int) -> int:
    """Nº de columnas (1–4) según el ancho del área de contenido."""
    if content_w < 460:
        return 1
    if content_w < 680:
        return 2
    if content_w < 920:
        return 3
    return GRID_COLS


def card_width(content_w: int, cols: int) -> int:
    """Ancho de cada tarjeta para `cols` columnas dentro de `content_w`."""
    cols = max(1, cols)
    return max(1, (content_w - CARD_SPACING * (cols - 1)) // cols)


class CardBody:
    """Referencias a los widgets creados por `build_card_body`."""
    def __init__(self, name, desc, meta_row):
        self.name = name
        self.desc = desc
        self.meta_row = meta_row


def build_card_body(card: QWidget, pkg: Package, *, name_widget: QWidget | None = None,
                    bar: QWidget | None = None, trailing: QWidget | None = None) -> CardBody:
    """Construye el interior de una tarjeta de cuadrícula: icono + insignia
    de origen, nombre (1 línea), descripción (hasta 3 líneas), [barra de
    progreso] y fila versión · peso · (insignia «Instalada» o `trailing`)."""
    from .pkg_icons import PkgTypeBadge

    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(4)

    top = QHBoxLayout()
    top.addWidget(AppIconWidget(
        pkg.name, icon_name=pkg.icon_name, icon_url=pkg.icon_url,
        size=40, radius=10, fallback_icon_name=pkg.icon_fallback_name,
    ))
    top.addStretch()
    top.addWidget(PkgTypeBadge.for_package(pkg, 26))
    if pkg.is_32bit:
        top.addWidget(BadgeLabel(
            tr("badge_32bit"), "architecture",
            tooltip=tr("warning_32bit"), show_icon=False,
        ))
    layout.addLayout(top)

    # El nombre ocupa una línea y se elide si no cabe.
    if name_widget is None:
        name_widget = MultilineElideLabel(pkg.name, max_lines=1)
        name_widget.setObjectName("cardAppName")
    layout.addWidget(name_widget)

    # Descripción — hasta 3 líneas (altura fija, así todas las tarjetas miden
    # lo mismo) y, si no cabe, se elide con "…" en un límite de palabra.
    desc = MultilineElideLabel(pkg.summary, max_lines=3)
    desc.setObjectName("cardAppDesc")
    layout.addWidget(desc)

    if bar is not None:
        layout.addWidget(bar)

    meta_row = QHBoxLayout()
    meta_row.setSpacing(8)
    if pkg.version:
        ver_lbl = QLabel(f"v{pkg.version}")
        ver_lbl.setObjectName("cardVersion")
        meta_row.addWidget(ver_lbl)
    if pkg.size_bytes > 0:
        size_lbl = QLabel(pkg.size_str)
        size_lbl.setObjectName("cardSize")
        meta_row.addWidget(size_lbl)
    meta_row.addStretch()
    if trailing is not None:
        meta_row.addWidget(trailing)
    elif pkg.is_installed:
        meta_row.addWidget(BadgeLabel(tr("badge_installed"), "installed", show_icon=False))
    layout.addLayout(meta_row)
    return CardBody(name_widget, desc, meta_row)
