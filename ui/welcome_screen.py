"""Pantalla de bienvenida: tres diapositivas con recomendaciones al iniciar.

Se muestra como una capa sobre el contenido de la ventana principal. Usa solo
colores de la paleta del sistema (claro/oscuro), las ilustraciones chibi y el
logo de Yelena Software que ya existen en resources/.
"""

from __future__ import annotations

import os

from PySide6.QtCore import (
    QEasingCurve, QParallelAnimationGroup, QPoint,
    QPropertyAnimation, QRectF, QSize, Qt, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QIcon, QKeyEvent, QPainter, QPalette, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from core.i18n import tr

from .chibi_widget import load_chibi
from .theme import TintedLabel, blend

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOGO = os.path.join(_ROOT, "resources", "icons", "yl-soft.svg")

# Matiz propio de cada fuente de paquetes (solo para las etiquetas de color).
_SOURCE_COLORS = {
    "flatpak": QColor("#4a90d9"),
    "xbps": QColor("#3fae6a"),
    "appimage": QColor("#e08a2e"),
}


def _accent(widget: QWidget) -> QColor:
    return widget.palette().color(QPalette.ColorRole.Highlight)


def _font(base: QFont, scale: float = 1.0, bold: bool = False) -> QFont:
    font = QFont(base)
    font.setPointSizeF(max(6.0, base.pointSizeF() * scale))
    font.setBold(bold)
    return font


# Ilustración flotante

class _FloatingChibi(QWidget):
    """Ilustración estática (sin animación, para no gastar CPU). El pixmap
    escalado se calcula una vez por tamaño y se reutiliza al repintar."""

    def __init__(self, name: str, max_height: int, max_width: int, parent=None):
        super().__init__(parent)
        if name == "@logo":
            self._pixmap = QIcon(_LOGO).pixmap(QSize(512, 512))
        else:
            self._pixmap = load_chibi(name)
        self._scaled: QPixmap | None = None
        self.available = not self._pixmap.isNull()

        size = QSize(max_width, max_height)
        if self.available:
            ratio = self._pixmap.width() / self._pixmap.height()
            h = max_height
            w = round(h * ratio)
            if w > max_width:
                w, h = max_width, round(max_width / ratio)
            size = QSize(w, h)
        self._img_size = size
        self.setFixedSize(max_width, size.height())

    def paintEvent(self, event):
        if not self.available:
            return
        ratio = self.devicePixelRatioF()
        target = self._img_size
        if self._scaled is None or self._scaled.size() != target * ratio:
            self._scaled = self._pixmap.scaled(
                target * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self._scaled.setDevicePixelRatio(ratio)
        painter = QPainter(self)
        painter.drawPixmap(QPoint((self.width() - target.width()) // 2, 0), self._scaled)
        painter.end()


# Elementos de apoyo de las diapositivas

def _pill(text: str, color: QColor | None, big: bool = True) -> TintedLabel:
    lbl = TintedLabel(text, radius=20, tint=0.14 if color else 0.06,
                      color=color, border=0.30 if color else 0.12)
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setFont(_font(lbl.font(), 1.1 if big else 0.95, bold=big))
    lbl.setContentsMargins(16 if big else 12, 7 if big else 5, 16 if big else 12, 7 if big else 5)
    return lbl


def _sources_block() -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(12)

    top = QHBoxLayout()
    top.setSpacing(10)
    top.addWidget(_pill(tr("filter_flatpak"), _SOURCE_COLORS["flatpak"]))
    top.addWidget(_pill(tr("welcome_chip_cuerdos"), _SOURCE_COLORS["xbps"]))
    top.addWidget(_pill(tr("filter_appimage"), _SOURCE_COLORS["appimage"]))
    top.addStretch(1)
    lay.addLayout(top)

    bottom = QHBoxLayout()
    bottom.setSpacing(8)
    for key in ("nav_explore", "nav_installed", "nav_updates", "nav_pending"):
        bottom.addWidget(_pill(tr(key), None, big=False))
    bottom.addStretch(1)
    lay.addLayout(bottom)
    return box


class _Slide(QWidget):
    """Una diapositiva: ilustración a la izquierda, texto y extra a la derecha."""

    def __init__(self, image: str, title: str, body: str, extra: QWidget | None,
                 index: int, total: int, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(56, 8, 56, 8)
        lay.setSpacing(48)

        self.chibi = _FloatingChibi(image, max_height=330, max_width=330)
        lay.addWidget(self.chibi, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setSpacing(12)
        col.addStretch(1)

        eyebrow = QLabel(f"{index + 1} / {total}")
        eyebrow.setFont(_font(eyebrow.font(), 0.95, bold=True))
        pal = eyebrow.palette()
        pal.setColor(QPalette.ColorRole.WindowText, _accent(self))
        eyebrow.setPalette(pal)
        col.addWidget(eyebrow)

        heading = QLabel(title)
        heading.setWordWrap(True)
        heading.setFont(_font(heading.font(), 2.0, bold=True))
        col.addWidget(heading)

        text = QLabel(body)
        text.setWordWrap(True)
        text.setFont(_font(text.font(), 1.15))
        text.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        col.addWidget(text)

        if extra is not None:
            col.addSpacing(10)
            col.addWidget(extra)
        col.addStretch(1)
        lay.addLayout(col, 1)


class _Viewport(QWidget):
    """Contenedor de diapositivas: mantiene la activa a tamaño completo."""

    animating = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for child in self.findChildren(_Slide, options=Qt.FindDirectChildrenOnly):
            if self.animating:
                child.resize(self.width(), self.height())
            else:
                child.setGeometry(0, 0, self.width(), self.height())


class _Dots(QWidget):
    """Indicador de página: el punto activo se alarga."""

    def __init__(self, total: int, parent=None):
        super().__init__(parent)
        self._total, self._current = total, 0
        self.setFixedHeight(10)
        self.setFixedWidth(total * 18 + 14)

    def set_current(self, index: int) -> None:
        self._current = index
        self.update()

    def paintEvent(self, event):
        accent = _accent(self)
        idle = blend(self.palette().color(QPalette.ColorRole.Window),
                     self.palette().color(QPalette.ColorRole.WindowText), 0.25)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        x = 0.0
        for i in range(self._total):
            w = 24.0 if i == self._current else 8.0
            painter.setBrush(accent if i == self._current else idle)
            painter.drawRoundedRect(QRectF(x, 1, w, 8), 4, 4)
            x += w + 8
        painter.end()


# Pantalla completa

class WelcomeScreen(QWidget):
    """Capa de bienvenida con diapositivas. Emite `finished` al cerrarse."""

    finished = Signal()
    _SLIDE_MS = 340

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("welcomeScreen")
        self.setAutoFillBackground(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._index = 0
        self._busy = False
        self._closing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 22)
        root.setSpacing(6)

        # Cabecera: solo "Omitir" a la derecha
        self._head = QWidget()
        head = QHBoxLayout(self._head)
        head.setContentsMargins(0, 0, 0, 6)
        head.addStretch(1)
        self._skip = QPushButton(tr("welcome_skip"))
        self._skip.setFlat(True)
        self._skip.setCursor(Qt.PointingHandCursor)
        self._skip.clicked.connect(self.finish)
        head.addWidget(self._skip)
        self._head.setFixedHeight(self._head.sizeHint().height())
        self._head_full = self._head.height()
        root.addWidget(self._head)

        # Diapositivas
        self._viewport = _Viewport()
        self._viewport.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self._viewport, 1)

        formats = QWidget()
        fl = QHBoxLayout(formats)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(10)
        fl.addWidget(_pill(tr("filter_flatpak"), _SOURCE_COLORS["flatpak"]))
        fl.addWidget(_pill(tr("filter_appimage"), _SOURCE_COLORS["appimage"]))
        fl.addWidget(_pill("am-FUSION", _SOURCE_COLORS["appimage"]))
        fl.addStretch(1)
        specs = [
            ("@logo", tr("welcome_s0_title"), tr("welcome_s0_body"), None),
            ("yel-chibi-plans", tr("welcome_s1_title"), tr("welcome_s1_body"), formats),
            ("yel-chibi-packages", tr("welcome_s2_title"), tr("welcome_s2_body"), _sources_block()),
            ("yel-chibi-tablet", tr("welcome_s4_title"), tr("welcome_s4_body"), None),
        ]
        self._slides = [
            _Slide(img, title, body, extra, i, len(specs), self._viewport)
            for i, (img, title, body, extra) in enumerate(specs)
        ]
        for i, slide in enumerate(self._slides):
            slide.setVisible(i == 0)

        # Pie: "No volver a mostrar" · puntos · Atrás / Siguiente
        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addStretch(1)
        self._dots = _Dots(len(self._slides))
        foot.addWidget(self._dots, 0, Qt.AlignCenter)
        right = QHBoxLayout()
        right.setSpacing(8)
        right.addStretch(1)
        self._back = QPushButton(tr("welcome_back"))
        self._back.setMinimumHeight(34)
        self._back.setCursor(Qt.PointingHandCursor)
        self._back.clicked.connect(self.previous)
        self._next = QPushButton()
        self._next.setMinimumSize(120, 34)
        self._next.setCursor(Qt.PointingHandCursor)
        self._next.setDefault(True)
        self._next.setFont(_font(self._next.font(), 1.0, bold=True))
        self._next.clicked.connect(self.next)
        right.addWidget(self._back)
        right.addWidget(self._next)
        foot.addLayout(right, 1)
        root.addLayout(foot)

        self._sync_controls()

    # navegación

    def next(self) -> None:
        if self._index >= len(self._slides) - 1:
            self.finish()
        else:
            self._go(self._index + 1)

    def previous(self) -> None:
        if self._index > 0:
            self._go(self._index - 1)

    def _sync_controls(self) -> None:
        last = self._index == len(self._slides) - 1
        self._next.setText(tr("welcome_start") if last else tr("welcome_next"))
        self._back.setVisible(self._index > 0)
        self._dots.set_current(self._index)
        # "Omitir" desaparece en la última diapositiva y su espacio se
        # contrae con una animación, sin saltos bruscos de tamaño.
        self._set_head_collapsed(last)

    def _set_head_collapsed(self, collapsed: bool) -> None:
        full = getattr(self, "_head_full", 0)
        target = 0 if collapsed else full
        if not self.isVisible():
            self._head.setFixedHeight(target)
            self._skip.setVisible(not collapsed)
            return
        if collapsed:
            self._skip.setEnabled(False)
        else:
            self._skip.setVisible(True)
            self._skip.setEnabled(True)
        anim = QPropertyAnimation(self._head, b"maximumHeight", self)
        anim.setDuration(self._SLIDE_MS)
        anim.setStartValue(self._head.height())
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        self._head.setMinimumHeight(0)
        if collapsed:
            anim.finished.connect(lambda: self._skip.setVisible(False))
        self._head_anim = anim
        anim.start()

    def _go(self, target: int) -> None:
        if self._busy or target == self._index:
            return
        self._busy = True
        self._viewport.animating = True
        forward = target > self._index
        old, new = self._slides[self._index], self._slides[target]
        w, h = self._viewport.width(), self._viewport.height()
        dx = w // 3 if forward else -(w // 3)

        new.setGeometry(dx, 0, w, h)
        new.show()
        new.raise_()
        eff = QGraphicsOpacityEffect(new)
        eff.setOpacity(0.0)
        new.setGraphicsEffect(eff)
        eff_old = QGraphicsOpacityEffect(old)
        old.setGraphicsEffect(eff_old)

        group = QParallelAnimationGroup(self)
        for widget, start, end in ((new, QPoint(dx, 0), QPoint(0, 0)),
                                   (old, QPoint(0, 0), QPoint(-dx, 0))):
            a = QPropertyAnimation(widget, b"pos", group)
            a.setDuration(self._SLIDE_MS)
            a.setStartValue(start)
            a.setEndValue(end)
            a.setEasingCurve(QEasingCurve.OutCubic)
            group.addAnimation(a)
        for effect, start, end in ((eff, 0.0, 1.0), (eff_old, 1.0, 0.0)):
            a = QPropertyAnimation(effect, b"opacity", group)
            a.setDuration(self._SLIDE_MS)
            a.setStartValue(start)
            a.setEndValue(end)
            group.addAnimation(a)

        def done():
            old.hide()
            old.setGraphicsEffect(None)
            new.setGraphicsEffect(None)
            new.setGeometry(0, 0, self._viewport.width(), self._viewport.height())
            self._busy = False
            self._viewport.animating = False

        group.finished.connect(done)
        self._anim = group
        self._index = target
        self._sync_controls()
        group.start()

    def finish(self) -> None:
        if self._closing:
            return
        self._closing = True
        # Solo ahora cuenta como vista: Empezar, Omitir, Esc o soltar un AppImage.
        import core.settings as app_settings
        app_settings.set_bool("welcome_shown", True)
        app_settings.save()
        eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", self)
        anim.setDuration(220)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.finished.connect(self._really_close)
        self._fade = anim
        anim.start()

    def _really_close(self) -> None:
        self.hide()
        self.finished.emit()
        self.deleteLater()

    # eventos

    def showEvent(self, event):
        super().showEvent(event)
        self._next.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key_Right:
            self.next()
        elif key == Qt.Key_Left:
            self.previous()
        elif key == Qt.Key_Escape:
            self.finish()
        else:
            super().keyPressEvent(event)
