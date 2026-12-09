"""Pantalla a pantalla completa mostrada mientras el sistema se actualiza.

Cubre el área de contenido de la página de Actualizaciones con un cielo y una avioneta (resources/images/
plane.svg) que cruza de derecha a izquierda trazando curvas entre nubes. Todo
se dibuja con QSvgRenderer; los colores siguen la paleta clara/oscura.
"""

from __future__ import annotations

import math
import os
import time

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPropertyAnimation, QRectF, Qt, QTimer,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPalette
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect, QLabel, QVBoxLayout, QWidget,
)

from core.i18n import tr

from .theme import blend, scaled_font, set_text_color

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PLANE = os.path.join(_ROOT, "resources", "images", "plane.svg")

_CLOUD_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 60">
  <g fill="{fill}">
    <circle cx="36" cy="38" r="16"/>
    <circle cx="58" cy="28" r="22"/>
    <circle cx="82" cy="36" r="17"/>
    <circle cx="100" cy="42" r="12"/>
    <rect x="22" y="38" width="90" height="16" rx="8"/>
  </g>
</svg>"""

# (altura 0-1, ancho relativo, velocidad en anchos/s, fase 0-1, opacidad,
#  espejo, profundidad). Profundidad: 0 = lejos (se funde un poco con el
#  cielo), 1 = media, 2 = cerca (blanco pleno). Las nubes de la zona central,
#  donde el cielo es más claro, son las que más opacidad necesitan para no
#  perderse contra el fondo.
_BACK_CLOUDS = (
    (0.09, 0.20, 0.018, 0.05, 0.92, False, 0),
    (0.22, 0.14, 0.028, 0.40, 0.88, True, 1),
    (0.31, 0.10, 0.040, 0.85, 0.82, False, 1),
    (0.46, 0.24, 0.013, 0.70, 0.92, True, 1),
    (0.53, 0.16, 0.024, 0.25, 0.85, False, 1),
)
_FRONT_CLOUDS = (
    (0.40, 0.18, 0.075, 0.15, 0.80, False, 2),
    (0.17, 0.12, 0.095, 0.62, 0.72, True, 2),
)
# Cuánto se mezcla el color de la nube con el del cielo según su profundidad.
_DEPTH_TINT = (0.22, 0.06, 0.0)

_CROSSING_SECONDS = 11.0
_FADE_MS = 300


class UpdatingOverlay(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._active = False
        self._t0 = time.monotonic()
        self._paused_at: float | None = None
        self._watched_window: QWidget | None = None
        self._anim: QPropertyAnimation | None = None

        self._plane = QSvgRenderer(_PLANE, self)
        size = self._plane.defaultSize()
        self._plane_aspect = size.height() / size.width() if size.width() else 0.54
        # Un renderizador por nube: cada una se tiñe según su profundidad y la
        # altura a la que está (el cielo es un degradado).
        self._cloud_renderers: dict[tuple, QSvgRenderer] = {}
        self._cloud_base = QColor("#ffffff")
        self._sky_top = QColor()
        self._sky_bottom = QColor()
        self._load_colors()


        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 0, 32, 0)
        lay.setSpacing(6)
        lay.addStretch(83)
        self._title = QLabel()
        self._title.setAlignment(Qt.AlignCenter)
        self._title.setStyleSheet("background: transparent;")
        self._title.setFont(scaled_font(self._title.font(), 1.7, bold=True))
        lay.addWidget(self._title)
        self._subtitle = QLabel()
        self._subtitle.setAlignment(Qt.AlignCenter)
        self._subtitle.setWordWrap(True)
        self._subtitle.setStyleSheet("background: transparent;")
        lay.addWidget(self._subtitle)
        # Paquete / paso actual (lo rellena la página de Actualizaciones).
        self._detail = QLabel()
        self._detail.setAlignment(Qt.AlignCenter)
        self._detail.setStyleSheet("background: transparent;")
        self._detail.setVisible(False)
        lay.addWidget(self._detail)
        lay.addStretch(17)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)

        parent.installEventFilter(self)
        self.hide()

    def _load_colors(self) -> None:
        pal = self.palette()
        accent = pal.color(QPalette.Highlight)
        black, white = QColor("#000000"), QColor("#ffffff")
        if pal.color(QPalette.Window).lightness() < 128:
            self._sky_top = blend(accent, black, 0.55)
            self._sky_bottom = blend(accent, black, 0.2)
            cloud = blend(accent, white, 0.5)
        else:
            self._sky_top = accent
            # Fondo algo más profundo que antes: las nubes blancas del centro
            # se despegaban poco de un cielo casi blanco.
            self._sky_bottom = blend(accent, white, 0.42)
            cloud = white
        self._cloud_base = cloud
        self._rebuild_cloud_renderers()
        if hasattr(self, "_subtitle"):
            mid = blend(self._sky_top, self._sky_bottom, 0.7)
            text = black if mid.lightness() > 140 else white
            set_text_color(self._title, text)
            set_text_color(self._subtitle, blend(text, mid, 0.25))
            set_text_color(self._detail, blend(text, mid, 0.15))

    def _sky_at(self, y: float) -> QColor:
        return blend(self._sky_top, self._sky_bottom, max(0.0, min(1.0, y)))

    def _rebuild_cloud_renderers(self) -> None:
        self._cloud_renderers = {}
        for layer in (_BACK_CLOUDS, _FRONT_CLOUDS):
            for y, _w, _s, _p, _a, _f, depth in layer:
                key = (y, depth)
                if key in self._cloud_renderers:
                    continue
                tint = _DEPTH_TINT[depth]
                color = blend(self._cloud_base, self._sky_at(y), tint)
                renderer = QSvgRenderer(self)
                renderer.load(_CLOUD_SVG.format(fill=color.name()).encode("utf-8"))
                self._cloud_renderers[key] = renderer

    def set_detail(self, text: str) -> None:
        """Muestra bajo el subtítulo qué paquete o paso va ocurriendo."""
        text = text or ""
        if text != self._detail.text():
            self._detail.setText(text)
        self._detail.setVisible(bool(text))

    def _retranslate(self) -> None:
        self._title.setText(tr("system_updating_title"))
        self._subtitle.setText(tr("system_updating_subtitle"))

    def set_active(self, active: bool) -> None:
        if active == self._active:
            return
        self._active = active
        if active:
            self.setGeometry(self.parentWidget().rect())
            self.show()
            self.raise_()
            self._fade(0.0, 1.0)
        else:
            self._fade(1.0, 0.0)
            self.set_detail("")

    def _fade(self, start: float, end: float) -> None:
        if self._anim is not None:
            self._anim.stop()
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(start)
        self.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(_FADE_MS)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(QEasingCurve.InOutQuad)
        anim.finished.connect(self._on_fade_finished)
        self._anim = anim
        anim.start()

    def _on_fade_finished(self) -> None:
        self.setGraphicsEffect(None)
        if not self._active:
            self.hide()

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self.setGeometry(obj.rect())
        elif obj is self._watched_window and event.type() in (
            QEvent.WindowStateChange, QEvent.Show, QEvent.Hide,
        ):
            self._sync_timer()
        return super().eventFilter(obj, event)

    # --- Pausa del bucle de render -------------------------------------
    # El dibujado corre a ~60 fps; si nadie lo ve (ventana minimizada, otra
    # pestaña, oculta en la bandeja) no tiene sentido gastar CPU/GPU durante
    # una actualización pesada. Al reanudar, el reloj de la animación continúa
    # donde se quedó en vez de dar un salto.

    def _window_minimized(self) -> bool:
        win = self.window()
        return bool(win is not None and win.isMinimized())

    def _should_animate(self) -> bool:
        return self.isVisible() and not self._window_minimized()

    def _sync_timer(self, *_args) -> None:
        if self._should_animate():
            if not self._timer.isActive():
                if self._paused_at is not None:
                    self._t0 += time.monotonic() - self._paused_at
                    self._paused_at = None
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()
            self._paused_at = time.monotonic()

    def _watch_window(self) -> None:
        win = self.window()
        if win is None or win is self or win is self._watched_window:
            return
        if self._watched_window is not None:
            self._watched_window.removeEventFilter(self)
        self._watched_window = win
        win.installEventFilter(self)
        handle = win.windowHandle()
        if handle is not None:
            handle.visibilityChanged.connect(self._sync_timer)

    def changeEvent(self, event):
        if event.type() == QEvent.PaletteChange:
            self._load_colors()
        super().changeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._retranslate()
        self._load_colors()
        self._watch_window()
        self._sync_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_timer()

    def _draw_clouds(self, p: QPainter, clouds, t: float, w: int, h: int) -> None:
        for y, rel_w, speed, phase, alpha, flip, depth in clouds:
            renderer = self._cloud_renderers.get((y, depth))
            if renderer is None:
                continue
            cw = max(90.0, rel_w * w)
            ch = cw / 2
            span = w + cw
            x = (phase * span + speed * w * t) % span - cw
            p.save()
            p.setOpacity(alpha)
            p.translate(x + cw / 2, y * h + ch / 2)
            if flip:
                p.scale(-1, 1)
            renderer.render(p, QRectF(-cw / 2, -ch / 2, cw, ch))
            p.restore()

    def paintEvent(self, event):  # noqa: N802 (Qt override)
        w, h = self.width(), self.height()
        t = time.monotonic() - self._t0
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)

        sky = QLinearGradient(0, 0, 0, h)
        sky.setColorAt(0.0, self._sky_top)
        sky.setColorAt(1.0, self._sky_bottom)
        p.fillRect(self.rect(), sky)

        self._draw_clouds(p, _BACK_CLOUDS, t, w, h)

        pw = max(150.0, min(280.0, w * 0.24))
        ph = pw * self._plane_aspect
        span = w + pw * 1.2
        travelled = t * span / _CROSSING_SECONDS
        x = w + pw * 0.6 - travelled % span

        amp1, lam1 = h * 0.07, w * 0.14
        amp2, lam2 = h * 0.018, w * 0.06
        y = (h * 0.33
             + amp1 * math.sin(travelled / lam1)
             + amp2 * math.sin(travelled / lam2 + 1.3))
        slope = (amp1 / lam1 * math.cos(travelled / lam1)
                 + amp2 / lam2 * math.cos(travelled / lam2 + 1.3))
        angle = -math.degrees(math.atan(slope)) * 0.7

        p.save()
        p.translate(x, y)
        p.rotate(angle)
        self._plane.render(p, QRectF(-pw / 2, -ph / 2, pw, ph))
        p.restore()

        self._draw_clouds(p, _FRONT_CLOUDS, t, w, h)
