# yl-soft — About Page

from __future__ import annotations

import os

from PySide6 import __version__ as _pyside_version
from PySide6.QtCore import (
    Qt, QSize, QCoreApplication, qVersion, Signal,
    QPropertyAnimation, QEasingCurve, QParallelAnimationGroup,
)
from PySide6.QtGui import QGuiApplication, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QGraphicsOpacityEffect, QScrollArea, QFrame, QSizePolicy,
)

from core.i18n import tr
from core.svg_icons import svg_pixmap
from .native_widgets import CardFrame
from .theme import semantic_color

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_COLUMN_WIDTH = 560
_MARGIN = 24
_COMPACT_MARGIN = 12
_ART_WIDTH = 230
_ART_HEIGHT = 330
_ART_GAP = 40
_ART_MIN_PAGE_WIDTH = _COLUMN_WIDTH + _ART_WIDTH + _ART_GAP + 2 * _MARGIN


def _set_font(widget, points: int, bold: bool = False, italic: bool = False) -> None:
    font = widget.font()
    font.setPointSize(points)
    font.setBold(bold)
    font.setItalic(italic)
    widget.setFont(font)


def _load_app_icon(size: int = 72) -> QPixmap | None:
    from backend import store

    icon = store.find_app_icon()
    if icon.isNull():
        return None
    pixmap = icon.pixmap(QSize(size, size))
    return pixmap if not pixmap.isNull() and pixmap.width() > 0 else None


class _YelenaGreeting(QWidget):
    """Ilustración secreta que se revela junto a la ficha de la aplicación."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(_ART_WIDTH + _ART_GAP)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, _ART_GAP, 0)
        layout.setSpacing(0)

        self._image = QLabel()
        self._image.setFixedSize(_ART_WIDTH, _ART_HEIGHT)
        self._image.setAlignment(Qt.AlignCenter)
        self._image.hide()
        layout.addWidget(self._image)

    def unlock(self) -> bool:
        image_path = os.path.join(_ROOT, "resources", "images", "yelena.kdi")
        try:
            from core.kdi_image import decode_kdi
            with open(image_path, "rb") as image_file:
                art = QPixmap()
                if not art.loadFromData(decode_kdi(image_file.read())):
                    return False
        except (OSError, ValueError):
            return False

        screen = QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        art = art.scaled(
            round(_ART_WIDTH * dpr), round(_ART_HEIGHT * dpr),
            Qt.KeepAspectRatio, Qt.SmoothTransformation,
        )
        art.setDevicePixelRatio(dpr)
        self._image.setPixmap(art)
        self._image.show()
        return True


class _ClickableLogo(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class AboutPage(QWidget):
    """Página About sencilla, con el Easter Egg clásico de Yelena."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("aboutPage")
        self._logo_clicks = 0
        self._yelena_unlocked = False
        self._yelena_animation = None

        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page_layout.addWidget(self._scroll)

        content = QWidget()
        content.setObjectName("aboutContent")
        self._scroll.setWidget(content)
        self._root = QVBoxLayout(content)
        self._root.setContentsMargins(_MARGIN, _MARGIN, _MARGIN, _MARGIN)
        self._root.setSpacing(0)

        # La ilustración secreta ocupa el lado izquierdo solo al desbloquearse.
        outer = QHBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addStretch(1)

        self._yelena = _YelenaGreeting()
        self._yelena.hide()
        outer.addWidget(self._yelena, 0, Qt.AlignVCenter)

        column = QWidget()
        column.setMaximumWidth(_COLUMN_WIDTH)
        column.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        column_layout = QVBoxLayout(column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(20)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(18)
        self._logo = _ClickableLogo()
        self._logo.setFixedSize(72, 72)
        self._logo.setAlignment(Qt.AlignCenter)
        self._logo.setCursor(Qt.PointingHandCursor)
        self._logo.setToolTip(tr("about_logo_easter_egg_hint"))
        self._logo.clicked.connect(self._on_logo_clicked)
        icon = _load_app_icon(72)
        if icon is not None:
            self._logo.setPixmap(icon)
        header.addWidget(self._logo, 0, Qt.AlignVCenter)

        title_block = QVBoxLayout()
        title_block.setSpacing(3)
        title = QLabel(tr("about_title"))
        title.setObjectName("detailName")
        title.setWordWrap(True)
        _set_font(title, 22, bold=True)
        title_block.addWidget(title)
        version = QLabel(f"{tr('about_version')} {QCoreApplication.applicationVersion() or '1.4'}")
        version.setObjectName("detailVersion")
        _set_font(version, 10, italic=True)
        title_block.addWidget(version)
        title_block.addStretch(1)
        header.addLayout(title_block, 1)
        column_layout.addLayout(header)

        description = QLabel(tr("about_description"))
        description.setObjectName("detailDesc")
        description.setWordWrap(True)
        _set_font(description, 11)
        column_layout.addWidget(description)

        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 4, 0, 4)
        details_layout.setSpacing(0)
        green = semantic_color("success", self).name()
        website = (
            f'<a href="https://cuerdos.es" style="color:{green}; '
            f'text-decoration:underline">{tr("about_source")}</a>'
        )
        details_rows = (
            (tr("about_license_label"), tr("about_license_value")),
            (tr("about_qt_label"), f"Qt {qVersion()} / PySide {_pyside_version}"),
            (tr("about_authors_label"), tr("about_authors_value")),
            (tr("about_source_label"), website),
        )
        self._detail_labels = []
        for index, (label_text, value_text) in enumerate(details_rows):
            row = QHBoxLayout()
            row.setContentsMargins(0, 10, 0, 10)
            row.setSpacing(16)
            label = QLabel(label_text)
            label.setObjectName("sectionSub")
            label.setMinimumWidth(112)
            value = QLabel(value_text)
            value.setObjectName("detailDesc")
            value.setTextFormat(Qt.RichText)
            value.setOpenExternalLinks(True)
            value.setWordWrap(True)
            row.addWidget(label)
            row.addWidget(value, 1)
            details_layout.addLayout(row)
            self._detail_labels.append((label, value))
            if index < len(details_rows) - 1:
                divider = QFrame()
                divider.setFrameShape(QFrame.HLine)
                divider.setFrameShadow(QFrame.Plain)
                divider.setObjectName("aboutDivider")
                details_layout.addWidget(divider)
        column_layout.addWidget(details)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 2, 0, 0)
        footer_row.setSpacing(6)
        footer_row.addStretch(1)
        mark = QLabel()
        palette = QGuiApplication.palette()
        screen = QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        mark.setPixmap(svg_pixmap(
            "copyleft", 14, palette.color(QPalette.PlaceholderText).name(), dpr,
        ))
        footer_row.addWidget(mark, 0, Qt.AlignVCenter)
        footer = QLabel(tr("about_footer"))
        footer.setObjectName("sectionSub")
        footer.setAlignment(Qt.AlignCenter)
        footer.setWordWrap(True)
        _set_font(footer, 9)
        footer_row.addWidget(footer)
        footer_row.addStretch(1)
        column_layout.addLayout(footer_row)

        outer.addWidget(column, 100, Qt.AlignVCenter)
        outer.addStretch(1)
        self._root.addStretch(1)
        self._root.addLayout(outer)
        self._root.addStretch(1)

    def _on_logo_clicked(self) -> None:
        # Comportamiento original: tres clics en el logo revelan la ilustración.
        if self._yelena_unlocked or self._logo_clicks >= 3:
            return
        self._logo_clicks += 1
        if self._logo_clicks == 3 and self._yelena.unlock():
            self._reveal_yelena()

    def _reveal_yelena(self) -> None:
        self._yelena_unlocked = True
        if not self._art_fits():
            return

        target_width = max(1, self._yelena.sizeHint().width())
        target_height = max(1, self._yelena.sizeHint().height())
        self._yelena.setMaximumWidth(0)
        self._yelena.setMaximumHeight(0)
        opacity = QGraphicsOpacityEffect(self._yelena)
        opacity.setOpacity(0.0)
        self._yelena.setGraphicsEffect(opacity)
        self._yelena.show()

        group = QParallelAnimationGroup(self)
        for prop, end_value in ((b"maximumWidth", target_width), (b"maximumHeight", target_height)):
            animation = QPropertyAnimation(self._yelena, prop, group)
            animation.setDuration(420)
            animation.setStartValue(0)
            animation.setEndValue(end_value)
            animation.setEasingCurve(QEasingCurve.OutCubic)
            group.addAnimation(animation)
        fade = QPropertyAnimation(opacity, b"opacity", group)
        fade.setDuration(360)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.OutCubic)
        group.addAnimation(fade)
        group.finished.connect(self._finish_reveal)
        self._yelena_animation = group
        group.start()

    def _finish_reveal(self) -> None:
        self._yelena.setMaximumWidth(16777215)
        self._yelena.setMaximumHeight(16777215)

    def _art_fits(self) -> bool:
        return self.width() >= _ART_MIN_PAGE_WIDTH

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 560
        margin = _COMPACT_MARGIN if compact else _MARGIN
        self._root.setContentsMargins(margin, margin, margin, margin)
        for label, _value in self._detail_labels:
            label.setMinimumWidth(92 if compact else 112)
        self._yelena.setVisible(self._yelena_unlocked and self._art_fits())
