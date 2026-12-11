# interfaz (fondos, bordes, botones, paneles). Todo lo que antes se pintaba

from __future__ import annotations

from PySide6.QtCore import (
    QElapsedTimer,
    Qt, QSize, QRectF, QPointF, QEvent, QTimer,
    QPropertyAnimation, QEasingCurve, Property, Signal, QVariantAnimation,
)
from PySide6.QtGui import (
    QPainter, QColor, QBrush, QPen, QPalette, QIcon, QPixmap,
    QPainterPath, QLinearGradient, QTextLayout, QTextOption, QTextCharFormat, QFont, QCursor, QGuiApplication,
)
from PySide6.QtWidgets import (
    QLabel, QFrame, QPushButton, QWidget, QProgressBar, QHBoxLayout,
    QVBoxLayout, QApplication, QSizePolicy, QToolTip, QScrollArea,
    QGraphicsOpacityEffect, QGraphicsDropShadowEffect,
)

from .theme import TintedLabel, blend, semantic_color


class SlidingLoadingBar(QWidget):
    """Barra fina indeterminada: un segmento se desliza de izquierda a
    derecha y rebota en bucle mientras `start()` está activo. Pensada
    para indicar "hay una búsqueda en curso" sin depender de un
    porcentaje real de progreso.

    Con `fade=True` aparece y desaparece fundiéndose. En ese modo el
    widget nunca se oculta: reserva siempre su alto para que el contenido
    de debajo no salte."""

    _MIN_SHOWN_MS = 600   # evita un destello si la carga es instantánea

    def __init__(self, parent=None, height: int = 3, fade: bool = False):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._frac = 0.0
        self._running = False

        self._anim = QPropertyAnimation(self, b"barFrac", self)
        self._anim.setDuration(1300)
        self._anim.setKeyValueAt(0.0, 0.0)
        self._anim.setKeyValueAt(0.5, 1.0)
        self._anim.setKeyValueAt(1.0, 0.0)
        self._anim.setEasingCurve(QEasingCurve.InOutSine)
        self._anim.setLoopCount(-1)

        self._fade = fade
        if not fade:
            self._opacity = 1.0
            self.setVisible(False)
            return

        self._opacity = 0.0
        self._fade_anim = QPropertyAnimation(self, b"barOpacity", self)
        self._fade_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._fade_anim.finished.connect(self._on_fade_finished)
        self._shown_at = QElapsedTimer()
        self._out_timer = QTimer(self)
        self._out_timer.setSingleShot(True)
        self._out_timer.timeout.connect(lambda: self._fade_to(0.0, 350))

    def _get_frac(self) -> float:
        return self._frac

    def _set_frac(self, v: float) -> None:
        self._frac = v
        self.update()

    barFrac = Property(float, _get_frac, _set_frac)

    def _get_opacity(self) -> float:
        return self._opacity

    def _set_opacity(self, v: float) -> None:
        self._opacity = v
        self.update()

    barOpacity = Property(float, _get_opacity, _set_opacity)

    def _fade_to(self, target: float, duration: int) -> None:
        self._fade_anim.stop()
        self._fade_anim.setDuration(duration)
        self._fade_anim.setStartValue(self._opacity)
        self._fade_anim.setEndValue(target)
        self._fade_anim.start()

    def _on_fade_finished(self) -> None:
        if self._opacity <= 0.0:
            self._halt()

    def _halt(self) -> None:
        self._running = False
        self._anim.stop()
        self._frac = 0.0
        self.update()

    def start(self) -> None:
        if self._fade:
            # Si estaba desapareciendo, vuelve a aparecer desde donde iba.
            self._out_timer.stop()
            if not self._running:
                self._running = True
                self._anim.start()
                self._shown_at.start()
            self._fade_to(1.0, 250)
            return
        if self._running:
            return
        self._running = True
        self.setVisible(True)
        self._anim.start()

    def stop(self) -> None:
        if self._fade:
            if self._running:
                wait = self._MIN_SHOWN_MS - self._shown_at.elapsed()
                self._out_timer.start(max(0, wait))
            return
        self._halt()
        self.setVisible(False)

    def paintEvent(self, event) -> None:
        if not self._running:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self._opacity)
        track_color = QApplication.palette().color(QPalette.Mid)
        track_color.setAlpha(60)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(track_color))
        p.drawRoundedRect(self.rect(), self.height() / 2, self.height() / 2)

        accent = QApplication.palette().color(QPalette.Highlight)
        seg_w = max(36.0, self.width() * 0.16)
        x = self._frac * max(0.0, self.width() - seg_w)
        p.setBrush(QBrush(accent))
        p.drawRoundedRect(QRectF(x, 0, seg_w, self.height()), self.height() / 2, self.height() / 2)


def animate_grid_reflow(widget: QWidget, duration: int = 180) -> None:
    """Anima una breve transición de opacidad (fade-in) al recolocar un
    grid — p.ej. tras un cambio en el nº de columnas por redimensionado.
    Evita que el reflow se sienta como un parpadeo/salto abrupto.
    """
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)

    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.OutCubic)

    def _cleanup():
        widget.setGraphicsEffect(None)
        widget._reflow_anim = None

    anim.finished.connect(_cleanup)
    widget._reflow_anim = anim  # mantener viva la referencia
    anim.start()


# Iconos "symbolic" dibujados a mano
#
# QIcon.fromTheme() depende de que el tema de iconos activo del sistema
# (Breeze, Adwaita, hicolor, un tema GTK minimal en una instalación
# recién hecha de Void/CuerdOS...) traiga esos nombres concretos. En la
# práctica muchos no existen fuera de GNOME/KDE completos, así que dos
# botones distintos terminaban resolviendo ambos a "sin icono" y solo se
# distinguían por el color de fondo -o ni eso, si además compartían
# estilo-, pareciendo el mismo botón duplicado.
#
# Estos glifos son trazos vectoriales simples (stroke-only, un solo
# color) dibujados con QPainter: no dependen de ningún tema instalado,
# se ven igual en cualquier equipo, y cada "kind" es visualmente propio,
# como cualquier icono symbolic real.
_SYMBOLIC_CACHE: dict[tuple, QIcon] = {}


from core.svg_icons import has_svg, svg_pixmap  # noqa: E402


def _stroke_pen(color: QColor, width: float = 1.6) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _paint_symbolic(painter: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(_stroke_pen(color))
    painter.setBrush(Qt.NoBrush)
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    cx, cy = x + w / 2, y + h / 2

    if kind == "reload":
        # Flecha circular (recargar / releer lista)
        r = w * 0.34
        rect_arc = QRectF(cx - r, cy - r, r * 2, r * 2)
        painter.drawArc(rect_arc, 40 * 16, 300 * 16)
        head = QPainterPath()
        ax = cx + r * 0.98
        ay = cy - r * 0.2
        head.moveTo(ax, ay)
        head.lineTo(ax + w * 0.16, ay - h * 0.02)
        head.lineTo(ax + w * 0.03, ay + h * 0.17)
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawPath(head)

    elif kind == "cloud_check":
        # Buscar/comprobar actualizaciones: nube + check
        r = w * 0.16
        base_y = cy + h * 0.06
        painter.drawEllipse(QPointF(cx - r * 1.1, base_y), r, r)
        painter.drawEllipse(QPointF(cx + r * 0.5, base_y - r * 0.35), r * 1.15, r * 1.15)
        painter.drawLine(QPointF(cx - r * 2.2, base_y + r * 0.05),
                          QPointF(cx + r * 1.8, base_y + r * 0.05))
        path = QPainterPath()
        path.moveTo(cx - w * 0.14, cy + h * 0.30)
        path.lineTo(cx - w * 0.02, cy + h * 0.42)
        path.lineTo(cx + w * 0.20, cy + h * 0.14)
        painter.drawPath(path)

    elif kind == "install_all":
        # Dos flechas hacia abajo apiladas: instalar todo
        for dy in (-h * 0.18, h * 0.14):
            path = QPainterPath()
            path.moveTo(cx - w * 0.16, cy + dy - h * 0.08)
            path.lineTo(cx, cy + dy + h * 0.06)
            path.lineTo(cx + w * 0.16, cy + dy - h * 0.08)
            painter.drawPath(path)

    elif kind == "check":
        path = QPainterPath()
        path.moveTo(cx - w * 0.22, cy)
        path.lineTo(cx - w * 0.04, cy + h * 0.20)
        path.lineTo(cx + w * 0.26, cy - h * 0.20)
        painter.drawPath(path)

    elif kind == "cancel":
        m = w * 0.20
        painter.drawLine(QPointF(cx - m, cy - m), QPointF(cx + m, cy + m))
        painter.drawLine(QPointF(cx + m, cy - m), QPointF(cx - m, cy + m))

    elif kind == "menu":
        for dy in (-0.28, 0.0, 0.28):
            yy = cy + h * dy
            painter.drawLine(QPointF(x + w * 0.12, yy), QPointF(x + w * 0.88, yy))

    elif kind == "view_list":
        for i, dy in enumerate((-0.28, 0.0, 0.28)):
            yy = cy + h * dy
            painter.drawLine(QPointF(cx - w * 0.10, yy), QPointF(cx + w * 0.34, yy))
            painter.drawPoint(QPointF(cx - w * 0.34, yy))

    elif kind == "view_grid":
        g = w * 0.27
        for dx in (-1, 1):
            for dy in (-1, 1):
                painter.drawRoundedRect(QRectF(cx + dx * w * 0.19 - g / 2,
                                               cy + dy * h * 0.19 - g / 2, g, g), 1.5, 1.5)

    elif kind == "trash":
        # Papelera: tapa + asa, cuerpo trapezoidal y dos rayas
        painter.drawLine(QPointF(cx - w * 0.34, cy - h * 0.22), QPointF(cx + w * 0.34, cy - h * 0.22))
        painter.drawLine(QPointF(cx - w * 0.11, cy - h * 0.22), QPointF(cx - w * 0.11, cy - h * 0.34))
        painter.drawLine(QPointF(cx + w * 0.11, cy - h * 0.22), QPointF(cx + w * 0.11, cy - h * 0.34))
        painter.drawLine(QPointF(cx - w * 0.11, cy - h * 0.34), QPointF(cx + w * 0.11, cy - h * 0.34))
        body = QPainterPath()
        body.moveTo(cx - w * 0.26, cy - h * 0.12)
        body.lineTo(cx - w * 0.20, cy + h * 0.36)
        body.lineTo(cx + w * 0.20, cy + h * 0.36)
        body.lineTo(cx + w * 0.26, cy - h * 0.12)
        painter.drawPath(body)
        painter.drawLine(QPointF(cx - w * 0.07, cy), QPointF(cx - w * 0.06, cy + h * 0.24))
        painter.drawLine(QPointF(cx + w * 0.07, cy), QPointF(cx + w * 0.06, cy + h * 0.24))

    elif kind == "broom":
        # Escoba: mango + cerdas en abanico
        painter.drawLine(QPointF(cx - w * 0.22, cy - h * 0.28),
                          QPointF(cx + w * 0.05, cy + h * 0.05))
        base = QPointF(cx + w * 0.05, cy + h * 0.05)
        for ang in (-18, -6, 6, 18):
            import math
            rad = math.radians(ang + 55)
            end = QPointF(base.x() + math.cos(rad) * w * 0.30,
                           base.y() + math.sin(rad) * h * 0.30)
            painter.drawLine(base, end)

    elif kind == "box":
        # Paquete/caja: usado para insignias de origen (Flatpak / XBPS)
        m_x, m_y = w * 0.20, h * 0.20
        r = QRectF(x + m_x, y + m_y, w - 2 * m_x, h - 2 * m_y)
        painter.drawRect(r)
        painter.drawLine(QPointF(r.left(), r.top() + r.height() * 0.35),
                          QPointF(r.right(), r.top() + r.height() * 0.35))
        painter.drawLine(QPointF(r.center().x(), r.top() + r.height() * 0.35),
                          QPointF(r.center().x(), r.bottom()))

    elif kind == "terminal":
        # Prompt ">_": usado para la insignia de paquetes nativos (XBPS)
        m_x, m_y = w * 0.16, h * 0.20
        r = QRectF(x + m_x, y + m_y, w - 2 * m_x, h - 2 * m_y)
        painter.drawRoundedRect(r, 2, 2)
        path = QPainterPath()
        path.moveTo(r.left() + r.width() * 0.18, r.top() + r.height() * 0.30)
        path.lineTo(r.left() + r.width() * 0.42, r.top() + r.height() * 0.5)
        path.lineTo(r.left() + r.width() * 0.18, r.top() + r.height() * 0.70)
        painter.drawPath(path)
        painter.drawLine(QPointF(r.left() + r.width() * 0.52, r.top() + r.height() * 0.70),
                          QPointF(r.left() + r.width() * 0.80, r.top() + r.height() * 0.70))

    elif kind == "copy":
        back = QRectF(x + w * 0.20, y + h * 0.14, w * 0.54, h * 0.60)
        front = QRectF(x + w * 0.30, y + h * 0.28, w * 0.54, h * 0.60)
        painter.drawRoundedRect(back, 2, 2)
        painter.drawRoundedRect(front, 2, 2)

    elif kind == "save":
        body = QRectF(x + w * 0.16, y + h * 0.14, w * 0.68, h * 0.72)
        painter.drawRoundedRect(body, 2, 2)
        painter.drawRect(QRectF(x + w * 0.32, y + h * 0.14, w * 0.36, h * 0.27))
        painter.drawRect(QRectF(x + w * 0.30, y + h * 0.56, w * 0.40, h * 0.30))

    elif kind == "warn":
        # Triángulo de aviso con exclamación (usado para amarillo/rojo)
        path = QPainterPath()
        path.moveTo(cx, cy - h * 0.32)
        path.lineTo(cx + w * 0.32, cy + h * 0.26)
        path.lineTo(cx - w * 0.32, cy + h * 0.26)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(cx, cy - h * 0.08), QPointF(cx, cy + h * 0.06))
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(cx, cy + h * 0.17), w * 0.02, w * 0.02)

    elif kind == "arrow_up":
        path = QPainterPath()
        path.moveTo(cx - w * 0.18, cy + h * 0.14)
        path.lineTo(cx, cy - h * 0.18)
        path.lineTo(cx + w * 0.18, cy + h * 0.14)
        painter.drawPath(path)
        painter.drawLine(QPointF(cx, cy - h * 0.12), QPointF(cx, cy + h * 0.26))

    elif kind == "arrow_down":
        path = QPainterPath()
        path.moveTo(cx - w * 0.18, cy - h * 0.14)
        path.lineTo(cx, cy + h * 0.18)
        path.lineTo(cx + w * 0.18, cy - h * 0.14)
        painter.drawPath(path)
        painter.drawLine(QPointF(cx, cy + h * 0.12), QPointF(cx, cy - h * 0.26))

    elif kind == "plus":
        painter.drawLine(QPointF(cx - w * 0.28, cy), QPointF(cx + w * 0.28, cy))
        painter.drawLine(QPointF(cx, cy - h * 0.28), QPointF(cx, cy + h * 0.28))

    elif kind == "exclamation":
        painter.drawLine(QPointF(cx, cy - h * 0.30), QPointF(cx, cy + h * 0.06))
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(cx, cy + h * 0.26), w * 0.065, w * 0.065)

    elif kind in ("star", "star_filled"):
        import math
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            rad = w * (0.46 if i % 2 == 0 else 0.20)
            pts.append(QPointF(cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
        path = QPainterPath()
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        path.closeSubpath()
        if kind == "star_filled":
            painter.setBrush(QBrush(color))
        painter.drawPath(path)

    elif kind == "chevron_left":
        # Flecha de navegación del carrusel (izquierda). Se dibuja a mano
        # en vez de usar un glifo Unicode ("‹") porque su color/visibilidad
        # dependía del QStyle activo (auto/breeze/fusion no llevan QSS
        # propio) y en algunos temas nativos quedaba invisible.
        path = QPainterPath()
        path.moveTo(cx + w * 0.14, cy - h * 0.22)
        path.lineTo(cx - w * 0.14, cy)
        path.lineTo(cx + w * 0.14, cy + h * 0.22)
        painter.drawPath(path)

    elif kind == "chevron_right":
        path = QPainterPath()
        path.moveTo(cx - w * 0.14, cy - h * 0.22)
        path.lineTo(cx + w * 0.14, cy)
        path.lineTo(cx - w * 0.14, cy + h * 0.22)
        painter.drawPath(path)

    elif kind == "chevron_down":
        path = QPainterPath()
        path.moveTo(cx - w * 0.22, cy - h * 0.12)
        path.lineTo(cx, cy + h * 0.12)
        path.lineTo(cx + w * 0.22, cy - h * 0.12)
        painter.drawPath(path)

    elif kind == "chevron_up":
        path = QPainterPath()
        path.moveTo(cx - w * 0.22, cy + h * 0.12)
        path.lineTo(cx, cy - h * 0.12)
        path.lineTo(cx + w * 0.22, cy + h * 0.12)
        painter.drawPath(path)

    elif kind == "width_full":
        # Flecha doble horizontal: alternar tarjetas a ancho completo.
        painter.drawLine(QPointF(x + w * 0.08, cy), QPointF(x + w * 0.92, cy))
        for base_x, direction in ((x + w * 0.08, 1), (x + w * 0.92, -1)):
            head = QPainterPath()
            head.moveTo(base_x, cy)
            head.lineTo(base_x + direction * w * 0.16, cy - h * 0.15)
            painter.drawPath(head)
            head2 = QPainterPath()
            head2.moveTo(base_x, cy)
            head2.lineTo(base_x + direction * w * 0.16, cy + h * 0.15)
            painter.drawPath(head2)

    elif kind == "sort_az":
        # "A→Z": línea ascendente con etiqueta A arriba-izq y Z abajo-der
        # simplificada como dos barras crecientes + flecha hacia abajo.
        bar_w = w * 0.14
        for i, hh in enumerate((0.30, 0.52, 0.74)):
            bx = x + w * 0.14 + i * (bar_w + w * 0.08)
            by = cy + h * 0.30
            painter.drawLine(QPointF(bx, by), QPointF(bx, by - h * hh))
        path = QPainterPath()
        path.moveTo(x + w * 0.80, y + h * 0.12)
        path.lineTo(x + w * 0.80, y + h * 0.62)
        painter.drawPath(path)
        head = QPainterPath()
        head.moveTo(x + w * 0.72, y + h * 0.50)
        head.lineTo(x + w * 0.80, y + h * 0.66)
        head.lineTo(x + w * 0.88, y + h * 0.50)
        painter.drawPath(head)

    elif kind == "sort_za":
        bar_w = w * 0.14
        for i, hh in enumerate((0.74, 0.52, 0.30)):
            bx = x + w * 0.14 + i * (bar_w + w * 0.08)
            by = cy + h * 0.30
            painter.drawLine(QPointF(bx, by), QPointF(bx, by - h * hh))
        path = QPainterPath()
        path.moveTo(x + w * 0.80, y + h * 0.12)
        path.lineTo(x + w * 0.80, y + h * 0.62)
        painter.drawPath(path)
        head = QPainterPath()
        head.moveTo(x + w * 0.72, y + h * 0.50)
        head.lineTo(x + w * 0.80, y + h * 0.66)
        head.lineTo(x + w * 0.88, y + h * 0.50)
        painter.drawPath(head)


def symbolic_icon(kind: str, color: "QColor | None" = None, size: int = 18) -> QIcon:
    """Icono monocromo (estilo "symbolic") dibujado a mano, sin depender
    del tema de iconos del sistema. `color` por defecto es el color de
    texto/ventana del tema activo (para que se integre con claro/oscuro)."""
    if color is None:
        color = QApplication.palette().color(QPalette.WindowText)
    dpr = QGuiApplication.primaryScreen().devicePixelRatio() if QGuiApplication.primaryScreen() else 1.0
    key = (kind, color.name(QColor.HexArgb), size, dpr)
    cached = _SYMBOLIC_CACHE.get(key)
    if cached is not None:
        return cached
    if has_svg(kind):
        # Fuente única: resources/icons/symbols.json (SVG, sin glifos Unicode)
        pm = svg_pixmap(kind, size, color.name(), dpr, color.alphaF())
    else:
        phys = max(1, round(size * dpr))
        pm = QPixmap(phys, phys)
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(dpr)
        painter = QPainter(pm)
        margin = size * 0.12
        _paint_symbolic(painter, kind, QRectF(margin, margin, size - 2 * margin, size - 2 * margin), color)
        painter.end()
    icon = QIcon(pm)
    _SYMBOLIC_CACHE[key] = icon
    return icon


def _theme_icon(names: list[str], standard_pixmap=None) -> QIcon:
    """Resuelve el primer icono de tema disponible entre `names`.

    Si el tema activo (Breeze, Adwaita, hicolor, Fusion...) no trae ninguno
    de esos nombres, se usa como último recurso un QStyle.StandardPixmap
    nativo (siempre disponible, lo dibuja el propio QStyle de la
    plataforma), para que el icono nunca quede vacío.
    """
    for name in names:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
    if standard_pixmap is not None:
        style = QApplication.style()
        if style is not None:
            return style.standardIcon(standard_pixmap)
    return QIcon()


def themed_icon(names: list[str], fallback_kind: str, standard_pixmap=None,
                 color: "QColor | None" = None) -> QIcon:
    """Icono del tema de iconos del sistema (Breeze, Adwaita, hicolor...).

    Intenta resolver el primero de `names`. Si el tema activo no trae
    ninguno, usa un QStyle.StandardPixmap nativo de la plataforma y, como
    último recurso, el glifo symbolic dibujado a mano (`fallback_kind`) para
    que el icono nunca quede vacío.
    """
    icon = _theme_icon(names, standard_pixmap)
    if not icon.isNull():
        return icon
    return symbolic_icon(fallback_kind, color=color)


# ═══════════════════════════════════════════════════════════════════════════════

def _pt(widget, size: int, bold: bool = False):
    f = widget.font()
    f.setPointSize(size)
    if bold:
        f.setBold(True)
    widget.setFont(f)


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """Interpola linealmente entre dos colores (t=0 -> a, t=1 -> b)."""
    return QColor(
        int(a.red()   + (b.red()   - a.red())   * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue()  + (b.blue()  - a.blue())   * t),
    )


def _tinted(widget: QWidget, accent: QColor, bg_t: float = 0.20, border_t: float = 0.45):
    """Mezcla un color "acento" semántico (verde/rojo/azul...) con el color
    base REAL del palette del widget, para que el resultado tenga contraste
    correcto tanto en temas claros como oscuros, en vez de asumir un fondo
    oscuro fijo."""
    base = widget.palette().color(QPalette.Base)
    return _mix(base, accent, bg_t), _mix(base, accent, border_t)


def _dot_icon(color: QColor, size: int = 14) -> QIcon:
    """Genera un pequeño icono de punto de color (para chips de categoría
    sin icono de tema disponible). El color en sí es un acento decorativo
    -como el color de una carpeta o una etiqueta-, no "chrome" de la app."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)


# ═══════════════════════════════════════════════════════════════════════════════

# Icono de tema (freedesktop) por cada tipo de "estado"/origen. Se prueban
def _letter_badge_pixmap(letter: str, color: QColor, size: int = 13) -> QPixmap:
    """Círculo relleno con una letra en negrita: usado para las
    insignias de origen (Flatpak/XBPS) en vez de un glifo vectorial.

    A 13px, trazos finos tipo "symbolic" (terminal, caja...) se vuelven
    ilegibles y se confunden con formas genéricas (p.ej. un círculo con
    una línea cruzada). Una letra rellena en negrita se reconoce sin
    ambigüedad a cualquier tamaño pequeño -es el mismo patrón que ya se
    usaba para las insignias F/!/▲ de la tabla de actualizaciones.
    """
    dpr = QGuiApplication.primaryScreen().devicePixelRatio() if QGuiApplication.primaryScreen() else 1.0
    phys = max(1, round(size * dpr))
    pm = QPixmap(phys, phys)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(0, 0, size, size)
    p.setPen(QColor("#FFFFFF"))
    f = p.font()
    f.setPixelSize(int(size * 0.62))
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, letter)
    p.end()
    return pm


_BADGE_LETTERS: dict[str, str] = {
    "flatpak": "F",
    "xbps":    "X",
}

_BADGE_KINDS: dict[str, str] = {
    "installed": "check",
    "update":    "arrow_up",
}

_BADGE_ACCENTS: dict[str, str] = {
    "flatpak":  "#3B82F6",
    "xbps":     "#A3873A",
    "appimage": "#8B5CF6",
    "local":    "#8B5CF6",
    "installed": "#4CAF50",
    "architecture": "#D97706",
    "task_pending":   "#8A8F98",
    "task_running":   "#3B82F6",
    "task_done":      "#4CAF50",
    "task_failed":    "#E5534B",
    "task_cancelled": "#D97706",
}


class BadgeLabel(QWidget):
    """Insignia de estado: icono real del tema del sistema + texto.

    Todo (fondo, icono y texto) se dibuja directamente en paintEvent, sin
    QLabel hijos ni layout interno. Esto es a propósito: un QLabel dentro
    de un QHBoxLayout anidado puede quedar recortado a cero por el motor
    de layout si el estilo Qt activo en el sistema del usuario (tema
    GTK/Breeze/qt6ct, etc.) impone su propia métrica de caja sobre los
    hijos; al pintar nosotros mismos el contenido, el texto siempre se ve
    -y si de verdad no hay espacio, se elide con "…" en vez de
    desaparecer."""

    def __init__(self, text: str = "", badge_type: str = "installed",
                 parent=None, tooltip: str = "", show_icon: bool = True):
        super().__init__(parent)
        self._badge_type = badge_type
        self._text = text
        self._icon_pm: QPixmap | None = None
        self._show_icon = show_icon

        f = self.font()
        f.setPointSize(8)
        f.setBold(True)
        self.setFont(f)

        # Se prefiere el tamaño completo (icono + texto sin recortar),
        # pero puede ceder espacio con gracia (elidiendo el texto) si la
        # fila/tarjeta que la contiene de verdad no tiene sitio.
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        if tooltip:
            self.setToolTip(tooltip)

        self._apply_icon()
        self.updateGeometry()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        tip = self.toolTip()
        if tip:
            # Sin el retardo por defecto de Qt (~700ms): al no haber texto
            # visible en la insignia, el tooltip ES la etiqueta, así que
            # debe aparecer al instante al pasar el ratón por encima.
            QToolTip.showText(QCursor.pos(), tip, self)

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        QToolTip.hideText()

    def _apply_icon(self) -> None:
        if not self._show_icon:
            self._icon_pm = None
            return
        if self._badge_type in _BADGE_LETTERS:
            self._icon_pm = _letter_badge_pixmap(
                _BADGE_LETTERS[self._badge_type], self._accent(), size=13
            )
            return
        kind = _BADGE_KINDS.get(self._badge_type)
        if kind is None:
            self._icon_pm = None
            return
        color = self._accent()
        icon = symbolic_icon(kind, color=color, size=13)
        self._icon_pm = icon.pixmap(QSize(13, 13))

    def set_badge_type(self, badge_type: str) -> None:
        self._badge_type = badge_type
        self._apply_icon()
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:
        self._text = text
        self.updateGeometry()
        self.update()

    def _accent(self) -> QColor:
        hexcode = _BADGE_ACCENTS.get(self._badge_type)
        return QColor(hexcode) if hexcode else self.palette().color(QPalette.Mid)

    def _content_metrics(self):
        """(icon_w, text_full_w, pad_l, pad_r, gap) usados tanto por
        sizeHint como por paintEvent, para que ambos coincidan siempre."""
        pad_l, pad_r, gap = 8, 8, 4
        icon_w = 13 if self._icon_pm is not None else 0
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self._text) if self._text else 0
        return icon_w, text_w, pad_l, pad_r, gap, fm

    def sizeHint(self) -> QSize:
        icon_w, text_w, pad_l, pad_r, gap, fm = self._content_metrics()
        content = icon_w + (gap + text_w if self._text else 0)
        return QSize(pad_l + content + pad_r, fm.height() + 8)

    def minimumSizeHint(self) -> QSize:
        # Como mínimo absoluto: el icono solo (o, si no hay icono, un
        # par de caracteres elididos) — nunca cero.
        icon_w, _, pad_l, pad_r, gap, fm = self._content_metrics()
        if icon_w:
            return QSize(pad_l + icon_w + pad_r, fm.height() + 8)
        min_text = fm.horizontalAdvance("…")
        return QSize(pad_l + min_text + pad_r, fm.height() + 8)

    def paintEvent(self, _event):
        bg, border = _tinted(self, self._accent(), bg_t=0.16, border_t=0.4)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(0, 0, -1, -1)
        p.setBrush(QBrush(bg))
        p.setPen(QPen(border, 1))
        p.drawRoundedRect(r, 6, 6)

        pad_l, pad_r, gap = 8, 8, 4
        x = pad_l
        cy = self.height() / 2

        if self._icon_pm is not None:
            y = cy - self._icon_pm.height() / 2
            p.drawPixmap(QPointF(x, y), self._icon_pm)
            x += self._icon_pm.width()

        if self._text:
            x += gap if self._icon_pm is not None else 0
            fm = self.fontMetrics()
            avail = self.width() - pad_r - x
            elided = fm.elidedText(self._text, Qt.ElideRight, max(0, avail))
            p.setFont(self.font())
            p.setPen(self.palette().color(self.foregroundRole()))
            ty = cy - fm.height() / 2 + fm.ascent()
            p.drawText(QPointF(x, ty), elided)

        p.end()


class UpdatesBadge(QLabel):
    """Contador numérico con el color de acento nativo del sistema
    (QPalette.Highlight), no un gris fijo."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _pt(self, 8, bold=True)

    def paintEvent(self, _event):
        if not self.text():
            return
        pal = self.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(0, 1, -1, -1)
        p.setBrush(QBrush(pal.color(QPalette.Highlight)))
        p.setPen(Qt.NoPen)
        rad = r.height() // 2
        p.drawRoundedRect(r, rad, rad)
        p.setPen(QPen(pal.color(QPalette.HighlightedText)))
        p.setFont(self.font())
        p.drawText(r, Qt.AlignCenter, self.text())
        p.end()

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        return QSize(max(fm.horizontalAdvance(self.text()) + 14, 20), max(fm.height() + 4, 18))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


# ═══════════════════════════════════════════════════════════════════════════════

STATUS_COLORS: dict[str, str] = {
    "gray":   "#9E9E9E",
    "green":  "#4CAF50",
    "yellow": "#FFC107",
    "red":    "#F44336",
}


class StatusDot(QWidget):
    """Punto circular indicador de estado, para la barra lateral."""

    def __init__(self, parent=None, diameter: int = 10):
        super().__init__(parent)
        self._status = "gray"
        self._diameter = diameter
        self.setFixedSize(diameter, diameter)
        self.setToolTip("")

    def set_status(self, status: str) -> None:
        if status not in STATUS_COLORS:
            status = "gray"
        if status != self._status:
            self._status = status
            self.update()

    def status(self) -> str:
        return self._status

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = QColor(STATUS_COLORS.get(self._status, "#9E9E9E"))
        r = self.rect().adjusted(1, 1, -1, -1)
        p.setBrush(QBrush(color))
        p.setPen(QPen(self.palette().color(QPalette.Window), 1))
        p.drawEllipse(r)
        p.end()

    def sizeHint(self) -> QSize:
        return QSize(self._diameter, self._diameter)


# ═══════════════════════════════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════════════════════════

# Icono de tema por nivel de estado (nada de "puntos" de color: un icono
# de estado real, como el escudo/check de "Windows Update"). Se intentan
# varios nombres freedesktop y, si el tema activo no trae ninguno, se cae
# a un QStyle.StandardPixmap nativo.
_ALERT_KINDS: dict[str, tuple[str, str]] = {
    # (kind del glifo symbolic, color)
    "gray":   ("check", "#8A8F98"),
    "green":  ("cloud_check", "#4CAF50"),
    "yellow": ("warn", "#E0A82E"),
    "red":    ("warn", "#D9534F"),
}

_ALERT_ICON_SIZE = 30


class CountBadge(QWidget):
    """Píldora con el nº de elementos pendientes (p.ej. actualizaciones).
    Se oculta sola con 0; el color lo da el nivel de estado y el texto
    se elige claro/oscuro según la luminosidad del fondo. Más de 99 se
    muestra como "99+"."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._count = 0
        self._compact = False
        self._color = QColor(STATUS_COLORS["green"])
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        _pt(self, 8, bold=True)
        self.setVisible(False)

    def set_compact(self, compact: bool) -> None:
        """Versión reducida (fuente y píldora menores) para cuando el
        contador va superpuesto dentro de una pestaña con poco espacio."""
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        _pt(self, 7 if compact else 8, bold=True)
        self.updateGeometry()
        self.update()

    def set_count(self, count: int, color_hex: str | None = None) -> None:
        if color_hex:
            self._color = QColor(color_hex)
        self._count = max(0, int(count))
        self.setVisible(self._count > 0)
        self.updateGeometry()
        self.update()

    def count(self) -> int:
        return self._count

    def _text(self) -> str:
        return "99+" if self._count > 99 else str(self._count)

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        if self._compact:
            return QSize(max(fm.horizontalAdvance(self._text()) + 8, 15),
                         max(fm.height(), 14))
        return QSize(max(fm.horizontalAdvance(self._text()) + 12, 20),
                     max(fm.height() + 2, 18))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _event):
        if self._count <= 0:
            return
        c = self._color
        luma = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
        fg = QColor("#1B1B1B") if luma > 150 else QColor("#FFFFFF")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(QBrush(c))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QPen(fg))
        p.setFont(self.font())
        p.drawText(r, Qt.AlignCenter, self._text())
        p.end()


class AlertBanner(QWidget):
    """Fila de estado tipo "Windows Update": un icono de sistema grande que
    representa el estado (al día / actualizaciones disponibles / error...)
    seguido de un título y un subtítulo, sin caja ni texto de color -el
    icono ya comunica el estado, igual que el escudo verde de Windows
    Update."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._status = "gray"
        self.setObjectName("alertBanner")

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(_ALERT_ICON_SIZE, _ALERT_ICON_SIZE)
        self._icon_lbl.setScaledContents(True)
        self._icon_lbl.setAlignment(Qt.AlignTop | Qt.AlignHCenter)

        self._title_lbl = QLabel("")
        self._title_lbl.setObjectName("alertBannerTitle")
        _pt(self._title_lbl, 11, bold=True)

        self._msg_lbl = QLabel("")
        self._msg_lbl.setObjectName("alertBannerMessage")
        self._msg_lbl.setWordWrap(True)
        _pt(self._msg_lbl, 9)
        # Subtítulo en gris atenuado (como "Last checked: ...") en vez de
        # heredar el color de estado: el color ya no vive en el texto.
        pal = self._msg_lbl.palette()
        muted = _mix(pal.color(QPalette.WindowText), pal.color(QPalette.Window), 0.45)
        pal.setColor(QPalette.WindowText, muted)
        pal.setColor(QPalette.Text, muted)
        self._msg_lbl.setPalette(pal)

        text_col = QWidget()
        text_lay = QVBoxLayout(text_col)
        text_lay.setContentsMargins(0, 0, 0, 0)
        text_lay.setSpacing(2)
        text_lay.addWidget(self._title_lbl)
        text_lay.addWidget(self._msg_lbl)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 6, 2, 6)
        lay.setSpacing(12)
        lay.addWidget(self._icon_lbl, alignment=Qt.AlignTop)
        lay.addWidget(text_col, stretch=1)

    def set_alert(self, status: str, title: str, message: str = "") -> None:
        if status not in _ALERT_KINDS:
            status = "gray"
        self._status = status
        kind, color_hex = _ALERT_KINDS[status]
        icon = symbolic_icon(kind, color=QColor(color_hex), size=_ALERT_ICON_SIZE)
        self._icon_lbl.setPixmap(icon.pixmap(QSize(_ALERT_ICON_SIZE, _ALERT_ICON_SIZE)))
        self._title_lbl.setText(title)
        self._msg_lbl.setText(message)
        self._msg_lbl.setVisible(bool(message))


def _query_terms(query: str) -> list[str]:
    return [t for t in (query or "").split() if t]


def highlight_html(text: str, query: str, color: str) -> str:
    """HTML (escapado) con las coincidencias de `query` en negrita y color
    de acento, sin distinguir mayúsculas. Para QLabel con RichText."""
    import html as _html
    import re as _re
    terms = _query_terms(query)
    if not terms:
        return _html.escape(text)
    pat = _re.compile("|".join(_re.escape(t) for t in sorted(terms, key=len, reverse=True)),
                      _re.IGNORECASE)
    out, last = [], 0
    for m in pat.finditer(text):
        out.append(_html.escape(text[last:m.start()]))
        out.append(f'<span style="color:{color}; font-weight:700;">'
                   f'{_html.escape(m.group(0))}</span>')
        last = m.end()
    out.append(_html.escape(text[last:]))
    return "".join(out)


def _elide_words(fm, text: str, width: int) -> str:
    """Elide `text` con "…" cortando en un límite de palabra (nunca a
    media palabra) para que la última línea visible se lea limpia."""
    text = text.strip()
    if fm.horizontalAdvance(text) <= width:
        return text
    words = text.split()
    while words:
        cand = " ".join(words).rstrip(",;:.-–—( ") + "…"
        if fm.horizontalAdvance(cand) <= width:
            return cand
        words.pop()
    return fm.elidedText(text, Qt.ElideRight, width)


class MultilineElideLabel(QLabel):
    """QLabel que envuelve el texto hasta `max_lines` líneas y elide con
    "…" la línea que se pase de ancho, usando QTextLayout (el mecanismo
    nativo de Qt para esto), en vez de dejar que wordWrap desborde una
    3ª línea a medias que el recorte de altura fija terminaba "sangrando"
    sobre los widgets de abajo."""

    def __init__(self, text: str = "", max_lines: int = 2, parent=None,
                 center: bool = False):
        super().__init__(parent)
        self._full_text = text
        self._max_lines = max_lines
        self._center = center
        self.setWordWrap(False)   # el wrap real lo hace _relayout(), no Qt
        self._highlight = ""
        fm = self.fontMetrics()
        self.setFixedHeight(fm.lineSpacing() * max_lines + 2)

    def set_highlight(self, query: str) -> None:
        """Resalta (negrita + color de acento) los términos de búsqueda."""
        self._highlight = query or ""
        self.update()

    def _formats(self, text: str):
        terms = _query_terms(self._highlight)
        if not terms:
            return []
        import re as _re
        pat = _re.compile("|".join(_re.escape(t) for t in sorted(terms, key=len, reverse=True)),
                          _re.IGNORECASE)
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Bold)
        fmt.setForeground(QBrush(self.palette().color(QPalette.Highlight)))
        ranges = []
        for m in pat.finditer(text):
            r = QTextLayout.FormatRange()
            r.start, r.length, r.format = m.start(), m.end() - m.start(), fmt
            ranges.append(r)
        return ranges

    def setText(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        super().setText("")
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update()

    def _build_entries(self, width: int):
        """Calcula (una sola vez por texto/ancho/fuente) las líneas ya
        maquetadas y elididas; el repintado solo las dibuja."""
        fm = self.fontMetrics()
        line_height = fm.lineSpacing()
        entries = []
        layout = QTextLayout(self._full_text, self.font())
        layout.setTextOption(QTextOption(Qt.AlignLeft))
        layout.setFormats(self._formats(self._full_text))
        layout.beginLayout()
        y = 0.0
        for line_no in range(self._max_lines):
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            if line_no == self._max_lines - 1:
                next_start = line.textStart() + line.textLength()
                if next_start < len(self._full_text):
                    elided = _elide_words(fm, self._full_text[line.textStart():], width)
                    el = QTextLayout(elided, self.font())
                    el.setFormats(self._formats(elided))
                    el.beginLayout()
                    el_line = el.createLine()
                    el_line.setLineWidth(1e5)
                    el.endLayout()
                    entries.append((el, el_line, y))
                    break
            entries.append((layout, line, y))
            y += line_height
        layout.endLayout()
        return entries

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(self.palette().color(self.foregroundRole()))
        p.setFont(self.font())
        width = max(1, self.width())
        accent = self.palette().color(QPalette.Highlight).rgba()
        key = (self._full_text, self._highlight, width, self.font().key(), accent)
        if key != getattr(self, "_paint_key", None):
            self._paint_entries = self._build_entries(width)
            self._paint_key = key
        for _layout, line, y in self._paint_entries:
            x = 0.0
            if self._center:
                x = max(0.0, (width - line.naturalTextWidth()) / 2.0)
            line.draw(p, QPointF(x, y))
        p.end()

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        return QSize(self.width(), fm.lineSpacing() * self._max_lines + 2)


# ═══════════════════════════════════════════════════════════════════════════════

class CardFrame(QFrame):
    """Tarjeta con borde dibujado a mano.

    Antes usaba QFrame.StyledPanel (borde "nativo" del QStyle activo)
    para el contorno. En estilos nativos minimalistas (p.ej. muchos
    entornos Linux sin un QStyle "completo" instalado) StyledPanel no
    pinta ningún borde visible, así que las tarjetas se veían "flotando"
    sin contorno. Ahora el borde se dibuja explícitamente en paintEvent,
    así siempre es visible sin depender de qué QStyle esté activo.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_Hover, True)
        self._hover = False

    def event(self, e: QEvent) -> bool:
        t = e.type()
        if t == QEvent.HoverEnter:
            self._hover = True
            self.update()
        elif t == QEvent.HoverLeave:
            self._hover = False
            self.update()
        return super().event(e)

    def paintEvent(self, _event):
        pal = self.palette()
        base = pal.color(QPalette.AlternateBase if self._hover else QPalette.Base)
        # Borde con contraste suficiente sobre el fondo en cualquier
        # tema claro/oscuro: se mezcla el color de texto con el de
        # fondo en vez de un gris fijo que podría desaparecer en según
        # qué paleta.
        border = _mix(pal.color(QPalette.WindowText), base, 0.55 if not self._hover else 0.35)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QBrush(base))
        p.setPen(QPen(border, 1.2))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)
        p.end()


class FeaturedBannerFrame(QFrame):
    """Banner destacado. En vez de un bloque liso, pinta un degradado
    diagonal derivado del color de acento del sistema (con un segundo
    tono desplazado en el círculo cromático) y, si hay una captura de
    pantalla de la app (`set_backdrop`), la muestra como fondo
    translúcido cubriendo el banner, bajo un velo del color base para
    que el texto centrado siga siendo legible en temas claros y oscuros."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.StyledPanel)
        self.setFrameShadow(QFrame.Raised)
        self._backdrop: QPixmap | None = None

    def set_backdrop(self, pixmap: "QPixmap | None") -> None:
        self._backdrop = pixmap if pixmap is not None and not pixmap.isNull() else None
        self.update()

    def paintEvent(self, _event):
        pal = self.palette()
        accent = pal.color(QPalette.Highlight)
        base = pal.color(QPalette.Base)
        h, s_, l, _a = accent.getHsl()
        accent2 = QColor.fromHsl((max(h, 0) + 45) % 360, max(s_, 90), max(min(l, 170), 90))
        c1 = _mix(base, accent, 0.26)
        c2 = _mix(base, accent2, 0.16)
        border = _mix(base, accent, 0.34)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)
        p.fillPath(path, QBrush(grad))

        if self._backdrop is not None:
            p.save()
            p.setClipPath(path)
            scaled = self._backdrop.scaled(
                self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            p.setOpacity(0.38)
            p.drawPixmap(x, y, scaled)
            p.setOpacity(1.0)
            # Velo: más opaco en el centro (donde va el texto), más
            # transparente en los lados para que la captura se aprecie.
            veil = QLinearGradient(rect.left(), 0, rect.right(), 0)
            edge, mid = QColor(base), QColor(base)
            edge.setAlpha(60)
            mid.setAlpha(170)
            veil.setColorAt(0.0, edge)
            veil.setColorAt(0.5, mid)
            veil.setColorAt(1.0, edge)
            p.fillRect(self.rect(), QBrush(veil))
            p.restore()

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(border, 1))
        p.drawPath(path)
        p.end()


# ═══════════════════════════════════════════════════════════════════════════════

class SidebarWidget(QWidget):
    """Barra lateral nativa, con una línea divisoria vertical que la separa
    del contenido. Se usa QPalette.Dark (más contraste que Mid en la
    mayoría de temas, tanto claros como oscuros) y se dibuja 1px hacia
    dentro del borde (r.right() - 1) porque en r.right() el trazo cae
    justo en el límite del widget y algunos backends de plataforma lo
    recortan, dejando la línea invisible."""

    def paintEvent(self, _event):
        p = QPainter(self)
        r = self.rect()
        pal = self.palette()
        p.fillRect(r, pal.color(QPalette.Window))
        p.setPen(QPen(pal.color(QPalette.Dark), 1))
        x = r.right() - 1
        p.drawLine(x, r.top(), x, r.bottom())
        p.end()


class TopBarWidget(QWidget):
    """Barra superior nativa, con borde inferior del color "mid" del palette."""

    def paintEvent(self, _event):
        p = QPainter(self)
        r = self.rect()
        pal = self.palette()
        p.fillRect(r, pal.color(QPalette.Window))
        p.setPen(QPen(pal.color(QPalette.Mid), 1))
        p.drawLine(r.left(), r.bottom(), r.right(), r.bottom())
        p.end()


# ═══════════════════════════════════════════════════════════════════════════════

def motion_enabled() -> bool:
    """Animaciones de interfaz activas (ajuste ``ui_animations`` o variable
    de entorno ``YL_NO_ANIM=1`` para desactivarlas)."""
    import os
    if os.environ.get("YL_NO_ANIM"):
        return False
    try:
        import core.settings as _settings
        value = _settings.get("ui_animations", "true")
        return str(value).lower() not in ("false", "0", "no", "off")
    except Exception:
        return True


_QWIDGETSIZE_MAX = 16777215


def slide_visible(widget: QWidget, show: bool, duration: int = 200,
                  animate: bool = True) -> None:
    """Muestra u oculta ``widget`` deslizando su altura (con rebote suave al
    abrir). Sin ventana visible o con animaciones desactivadas, cambia al
    instante. ``widget._slide_shown`` refleja de inmediato el estado objetivo."""
    if getattr(widget, "_slide_shown", None) is None:
        widget._slide_shown = widget.isVisible()
    anim = getattr(widget, "_slide_anim", None)
    if anim is not None:
        anim.stop()
    widget._slide_shown = show
    animate = (animate and motion_enabled() and widget.window() is not None
               and widget.window().isVisible()
               and widget.parentWidget() is not None)
    if show and widget.isVisible() and widget.maximumHeight() == _QWIDGETSIZE_MAX:
        return
    if not show and not widget.isVisible():
        return
    if not animate:
        widget.setMaximumHeight(_QWIDGETSIZE_MAX)
        widget.setVisible(show)
        return
    if anim is None:
        anim = QVariantAnimation(widget)
        anim.valueChanged.connect(lambda v, w=widget: w.setMaximumHeight(int(v)))
        anim.finished.connect(lambda w=widget: _slide_done(w))
        widget._slide_anim = anim
    if show:
        widget.setMaximumHeight(0)
        widget.setVisible(True)
        target = max(1, widget.sizeHint().height())
        start = 0
        anim.setEasingCurve(QEasingCurve.OutCubic)
    else:
        start = widget.height()
        target = 0
        anim.setEasingCurve(QEasingCurve.InCubic)
    anim.setDuration(duration)
    anim.setStartValue(start)
    anim.setEndValue(target)
    anim.start()


def _slide_done(widget: QWidget) -> None:
    widget.setMaximumHeight(_QWIDGETSIZE_MAX)
    if not getattr(widget, "_slide_shown", True):
        widget.setVisible(False)


def fade_in(widget: QWidget, duration: int = 170) -> None:
    """Aparición con fundido suave; el efecto se retira al terminar para no
    penalizar el repintado de la página."""
    if not (motion_enabled() and widget.isVisible()):
        return
    old = getattr(widget, "_fade_anim", None)
    if old is not None:
        old.stop()
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.OutCubic)

    def _done(w=widget, e=effect):
        if w.graphicsEffect() is e:
            w.setGraphicsEffect(None)
    anim.finished.connect(_done)
    widget._fade_anim = anim
    anim.start()


class NavButton(QPushButton):
    """Botón de navegación transparente hasta que se activa.

    Los botones no seleccionados muestran solo su contenido (icono/texto),
    sin una placa de botón permanente. La pestaña seleccionada usa el color
    de acento de la paleta y el hover un tinte suave del mismo color.

    ``animate_to`` cambia ancho y etiqueta con una transición: al ampliar,
    el texto se va revelando letra a letra; al reducir, se va recortando.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(36)
        _pt(self, 11)
        self.setFlat(True)
        # Microtransición discreta: da respuesta al pasar el puntero sin
        # mover el layout ni provocar saltos en la barra superior.
        self._hover_effect = QGraphicsOpacityEffect(self)
        self._hover_effect.setOpacity(0.92)
        self.setGraphicsEffect(self._hover_effect)
        self._hover_anim = QPropertyAnimation(self._hover_effect, b"opacity", self)
        self._hover_anim.setDuration(140)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._w_anim = None
        self._w_target = None
        self._w_label = ""
        # Barras laterales de estilo tienda: icono y texto pegados a la
        # izquierda (se rellena con espacios para no tocar el estilo nativo).
        self._left_pad = False

    def _put_text(self, text: str, width: int) -> None:
        if self._left_pad and text.strip():
            fm = self.fontMetrics()
            icon_w = self.iconSize().width() + 6 if not self.icon().isNull() else 0
            free = width - 28 - icon_w - fm.horizontalAdvance(text)
            space = max(1, fm.horizontalAdvance(" "))
            if free > space:
                text = text + " " * int(free / space)
        self.setText(text)

    # --- transición de ancho + etiqueta ---------------------------------

    def animate_to(self, width: int, text: str, duration: int = 230,
                   from_width: int | None = None) -> None:
        if (width, text) == self._w_target:
            return
        self._w_target = (width, text)
        if text.strip():
            self._w_label = text
        if self._w_anim is not None:
            self._w_anim.stop()
        start = from_width if from_width is not None else self.width()
        if (not self.isVisible() or not motion_enabled()
                or start == width or start <= 0 and from_width is None):
            self.setFixedWidth(width)
            self._put_text(text, width)
            return
        if self._w_anim is None:
            self._w_anim = QVariantAnimation(self)
            self._w_anim.setEasingCurve(QEasingCurve.OutCubic)
            self._w_anim.valueChanged.connect(self._on_w_frame)
            self._w_anim.finished.connect(self._on_w_done)
        self.setFixedWidth(start)
        self._w_anim.setDuration(duration)
        self._w_anim.setStartValue(start)
        self._w_anim.setEndValue(width)
        self._w_anim.start()

    def _reveal(self, label: str, width: int) -> str:
        icon_w = self.iconSize().width() if not self.icon().isNull() else 0
        avail = width - icon_w - 22
        if avail <= 0:
            return ""
        fm = self.fontMetrics()
        for n in range(len(label), 0, -1):
            if fm.horizontalAdvance(label[:n]) <= avail:
                part = label[:n]
                return part if part.strip() else ""
        return ""

    def _on_w_frame(self, value) -> None:
        width = int(value)
        self.setFixedWidth(width)
        self.setText(self._reveal(self._w_label, width))

    def _on_w_done(self) -> None:
        if self._w_target is not None:
            width, text = self._w_target
            self.setFixedWidth(width)
            self._put_text(text, width)

    def _animate_hover(self, opacity: float) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_effect.opacity())
        self._hover_anim.setEndValue(opacity)
        self._hover_anim.start()

    def enterEvent(self, event):
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.92)
        super().leaveEvent(event)


class ChipNavButton(QPushButton):
    """Flechas de navegación del carrusel: el estilo pinta el botón y el
    glifo se dibuja con QPainter usando roles de la paleta."""

    def __init__(self, direction: str = "left", *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)
        self.setText("")
        self._kind = "chevron_left" if direction == "left" else "chevron_right"

    def paintEvent(self, _event):
        # Deja que el QStyle pinte fondo/hover/pressed como siempre
        # (respeta el tema activo), pero sin texto -- el glifo lo
        # dibujamos nosotros encima con color garantizado.
        super().paintEvent(_event)
        pal = self.palette()
        color = pal.color(QPalette.Highlight) if self.underMouse() else pal.color(QPalette.ButtonText)
        if color.alpha() == 0 or color == pal.color(self.backgroundRole()):
            color = pal.color(QPalette.WindowText)
        painter = QPainter(self)
        rect = QRectF(self.rect())
        _paint_symbolic(painter, self._kind, rect, color)


class ChipButton(QPushButton):
    """Botón tipo "chip"/filtro, marcable. Si se le da un `accent`, se usa
    solo como color decorativo de un icono de punto (igual que el color de
    una etiqueta), nunca como fondo del propio botón — el fondo, borde y
    estados hover/checked los sigue pintando el QStyle nativo."""

    def __init__(self, text: str = "", icon_name: str = "", accent: str = "",
                 radius: int | None = None, parent=None):
        super().__init__(text, parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        _pt(self, 10)
        icon = QIcon.fromTheme(icon_name) if icon_name else QIcon()
        if icon.isNull() and accent:
            icon = _dot_icon(QColor(accent))
        if not icon.isNull():
            self.setIcon(icon)
            self.setIconSize(QSize(14, 14))


class InstallButton(QPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setCursor(Qt.PointingHandCursor)
        _pt(self, 11, bold=True)
        self.setMinimumWidth(110)
        self.setMinimumHeight(34)
        icon = QIcon.fromTheme("list-add", QIcon.fromTheme("download"))
        if not icon.isNull():
            self.setIcon(icon)


class CompactInstallButton(QPushButton):
    """Botón de acción primaria para tarjetas de resultados: relleno con
    el acento del tema, compacto (32 px) y con texto en negrita."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(32)
        self.setMinimumWidth(92)
        self.set_primary(text)

    def set_primary(self, text: str) -> None:
        self.setText(text)
        self.setFlat(False)
        self.setDefault(True)
        font = self.font()
        font.setBold(True)
        self.setFont(font)

    def set_secondary(self, text: str) -> None:
        """Variante discreta para apps que ya están instaladas."""
        self.setText(text)
        self.setDefault(False)
        self.setFlat(True)
        font = self.font()
        font.setBold(False)
        self.setFont(font)


class RemoveButton(QPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setCursor(Qt.PointingHandCursor)
        _pt(self, 11, bold=True)
        self.setMinimumWidth(80)
        self.setMinimumHeight(34)
        icon = QIcon.fromTheme("edit-delete", QIcon.fromTheme("list-remove"))
        if not icon.isNull():
            self.setIcon(icon)


class GhostRemoveButton(QPushButton):
    """Acción destructiva secundaria para filas de la lista: sin marco ni
    relleno en reposo (solo una papelera en rojo suave) que se tiñe al pasar
    el cursor. Ancho fijo e icono solo: no se despliega ni reserva hueco, así
    no empuja ni separa a los widgets vecinos. El texto vive en el tooltip."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)
        self.setFixedSize(34, 32)
        self.setIconSize(QSize(18, 18))
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        self.setIcon(symbolic_icon("trash", color=semantic_color("error", self), size=18))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange and self.isEnabled():
            self._refresh_icon()

    def set_busy(self, text: str) -> None:
        """Estado "eliminando…": deshabilitado (el texto queda en el tooltip)."""
        self.setEnabled(False)
        self.setToolTip(text)
        self.setAccessibleName(text)
        self.setIcon(symbolic_icon("trash", color=self.palette().color(QPalette.Mid), size=18))


class SegmentedControl(QFrame):
    """Selector segmentado de filtros rápidos ([ Todo ][ XBPS ]...): un
    único grupo exclusivo con el mismo aspecto que la barra de pestañas
    principal. Emite `changed(key)` al cambiar de segmento.

    Cada elemento puede ser (clave, texto) o (clave, texto, clave_de_icono);
    con icono de origen se muestra junto al texto. En modo compacto
    (`set_compact(True)`, cuando no hay sitio) los segmentos con icono
    muestran el icono (1,25 veces más grande) y solo el contador; el texto
    completo pasa a tooltip."""

    changed = Signal(str)

    ICON_SIZE = 16
    ICON_SIZE_COMPACT = 20    # 16 × 1,25

    def __init__(self, items: "list[tuple]", parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QButtonGroup
        self.setObjectName("tabsBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 2, 3, 2)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, NavButton] = {}
        self._labels: dict[str, str] = {}
        self._counts: dict[str, int] = {}
        self._icon_keys: dict[str, str] = {}
        self._compact = False
        for item in items:
            key, label = item[0], item[1]
            btn = NavButton(label)
            btn.setCheckable(True)
            btn.setMinimumHeight(0)
            btn.setFixedHeight(28)
            btn.setMinimumWidth(64)
            self._group.addButton(btn)
            lay.addWidget(btn)
            self._buttons[key] = btn
            self._labels[key] = label
            if len(item) > 2 and item[2]:
                self._icon_keys[key] = item[2]
            self._apply_button(key)
            btn.clicked.connect(lambda _c=False, k=key: self.changed.emit(k))
        if items:
            self._buttons[items[0][0]].setChecked(True)

    def _apply_button(self, key: str) -> None:
        from .pkg_icons import source_key_icon
        btn = self._buttons[key]
        icon_key = self._icon_keys.get(key)
        if not icon_key:
            btn.setText(self._labels[key])
            btn.setToolTip("")
            return
        if self._compact:
            # Sin sitio: icono (1,25×) + solo el contador.
            size = self.ICON_SIZE_COMPACT
            count = self._counts.get(key)
            btn.setText("" if count is None else str(count))
            btn.setToolTip(self._labels[key])
            btn.setMinimumWidth(size + 18)
        else:
            size = self.ICON_SIZE
            btn.setText(self._labels[key])
            btn.setToolTip("")
            btn.setMinimumWidth(64)
        btn.setIcon(source_key_icon(icon_key, size))
        btn.setIconSize(QSize(size, size))

    def set_label(self, key: str, text: str, count: "int | None" = None) -> None:
        if key in self._buttons:
            self._labels[key] = text
            if count is None:
                self._counts.pop(key, None)
            else:
                self._counts[key] = count
            self._apply_button(key)

    def set_compact(self, compact: bool) -> None:
        if compact == self._compact:
            return
        self._compact = compact
        for key in self._buttons:
            self._apply_button(key)
        self.updateGeometry()

    def full_width(self) -> int:
        """Ancho que ocuparía con texto e iconos (independiente del modo)."""
        was = self._compact
        self.set_compact(False)
        self.layout().activate()
        width = self.sizeHint().width()
        self.set_compact(was)
        return width

    def set_current(self, key: str) -> None:
        btn = self._buttons.get(key)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

    def current(self) -> str:
        for k, b in self._buttons.items():
            if b.isChecked():
                return k
        return ""


class UpdateButton(QPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setCursor(Qt.PointingHandCursor)
        _pt(self, 11, bold=True)
        self.setMinimumWidth(110)
        self.setMinimumHeight(34)
        icon = QIcon.fromTheme("view-refresh", QIcon.fromTheme("system-software-update"))
        if not icon.isNull():
            self.setIcon(icon)


class BackButton(QPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setCursor(Qt.PointingHandCursor)
        _pt(self, 10)
        self.setMinimumHeight(30)
        icon = QIcon.fromTheme("go-previous")
        if not icon.isNull():
            self.setIcon(icon)


class TaskCancelButton(QPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setCursor(Qt.PointingHandCursor)
        _pt(self, 10)
        self.setFlat(True)


# ═══════════════════════════════════════════════════════════════════════════════

class NativeProgressBar(QProgressBar):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setTextVisible(False)


# ═══════════════════════════════════════════════════════════════════════════════
# Utilidades e icono/botón de categoría compartidos entre HomePage (grid
# 3x2 de "tiles" antes de "Explorar apps") y cualquier otro sitio que
# necesite un icono de tema o el mismo estilo de botón coloreado.

def find_theme_icon(names: list[str]) -> QIcon:
    for name in names:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
    return QIcon()


def mix_color(hex_color: str, factor: float) -> str:
    """Aclara (factor>0) u oscurece (factor<0) un color hex ~factor."""
    c = QColor(hex_color)
    if factor >= 0:
        c = c.lighter(100 + int(factor * 100))
    else:
        c = c.darker(100 + int(-factor * 100))
    return c.name()


def svg_icon(svg_markup: str, size: int = 26) -> QIcon:
    """Renderiza un SVG embebido (string) a un QIcon cuadrado de `size`
    px, con fondo transparente. Se usa para los iconos de categoría:
    dibujados a mano en vez de depender de iconos de tema (que pueden
    no existir o venir en otro color según el tema de iconos del
    sistema)."""
    from PySide6.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(bytearray(svg_markup, encoding="utf-8"))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    renderer.render(p)
    p.end()
    return QIcon(pixmap)


def recolor_icon(icon: QIcon, color: QColor, size: int = 28) -> QIcon:
    """Repinta un icono de tema a un color sólido (aplicado sobre su
    canal alfa), para que sea legible sobre cualquier fondo de color
    sin depender de si el tema de iconos activo lo dibuja oscuro o
    claro."""
    if icon.isNull():
        return icon
    pixmap = icon.pixmap(QSize(size, size))
    if pixmap.isNull():
        return icon
    result = QPixmap(pixmap.size())
    result.fill(Qt.transparent)
    p = QPainter(result)
    p.drawPixmap(0, 0, pixmap)
    p.setCompositionMode(QPainter.CompositionMode_SourceIn)
    p.fillRect(result.rect(), color)
    p.end()
    return QIcon(result)


# Direcciones de degradado distintas para que cada tile tenga un
# diseño un poco propio además de su propia pareja de colores (se
# eligen cíclicamente por índice desde CategoryTileButton).
_GRADIENT_DIRECTIONS = [
    (0, 0, 1, 1),   # diagonal ↘
    (0, 1, 1, 0),   # diagonal ↗
    (0, 0, 0, 1),   # vertical
    (1, 0, 0, 1),   # diagonal ↙
]


class CategoryPill(TintedLabel):
    """Rótulo en forma de píldora con el color propio de una categoría —
    usado en la cabecera de la página de categoría."""

    def __init__(self, text: str, colors: tuple[str, str] = ("#6366F1", "#4347B0"), parent=None):
        super().__init__(text, parent, radius=1000.0, tint=0.18, border=0.3)
        self.setAlignment(Qt.AlignCenter)
        f = self.font()
        f.setBold(True)
        f.setPointSizeF(f.pointSizeF() * 1.1)
        self.setFont(f)
        self.setContentsMargins(22, 6, 22, 6)
        self.setMinimumHeight(34)
        self.set_category(text, colors)

    def set_category(self, text: str, colors: tuple[str, str]) -> None:
        self.setText(text)
        self.set_tint_color(QColor(colors[0]))


class SmoothScrollArea(QScrollArea):
    """QScrollArea con desplazamiento suave con la rueda: cada muesca
    anima hacia un destino acumulado (en vez de saltar de golpe) y se
    mueve un tramo cómodo. Los touchpads (pixelDelta) se siguen 1:1."""

    STEP_PX = 110        # píxeles por muesca de rueda (120 de angleDelta)
    DURATION_MS = 170

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._target = None
        self._anim = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setDuration(self.DURATION_MS)
        self._anim.finished.connect(self._reset_target)
        self.verticalScrollBar().setSingleStep(40)
        # Bandera global "hay scroll en curso" (ver attach_hover_lift).
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(160)
        self._idle_timer.timeout.connect(lambda: _set_scrolling(False))
        self.verticalScrollBar().valueChanged.connect(self._mark_scrolling)

    def _mark_scrolling(self, _value=0) -> None:
        _set_scrolling(True)
        self._idle_timer.start()

    def _reset_target(self) -> None:
        self._target = None

    def wheelEvent(self, event) -> None:
        bar = self.verticalScrollBar()
        if event.modifiers() & Qt.ControlModifier or bar.maximum() <= 0:
            super().wheelEvent(event)
            return
        pixel = event.pixelDelta().y()
        if pixel:                       # touchpad: seguimiento directo
            self._anim.stop()
            self._target = None
            bar.setValue(bar.value() - pixel)
            event.accept()
            return
        notches = event.angleDelta().y() / 120.0
        if not notches:
            super().wheelEvent(event)
            return
        base = self._target if (self._target is not None
                                and self._anim.state() == QPropertyAnimation.Running) else bar.value()
        target = max(bar.minimum(), min(bar.maximum(), int(base - notches * self.STEP_PX)))
        self._target = target
        self._anim.stop()
        self._anim.setStartValue(bar.value())
        self._anim.setEndValue(target)
        self._anim.start()
        event.accept()


class CategoryHero(QFrame):
    """Banner grande de la página de categoría: degradado con el color de
    la categoría, anillos y brillo decorativos, el icono de la categoría
    como marca de agua gigante, título, frase descriptiva y contador de
    apps. Reutiliza los mismos recursos que el tile (SVG + pareja de
    colores), así que cada categoría tiene su propia identidad."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._c1 = QColor("#6366F1")
        self._c2 = QColor("#4347B0")
        self._svg = ""
        self._mark = QPixmap()

        row = QHBoxLayout(self)
        row.setContentsMargins(28, 20, 28, 20)
        row.setSpacing(20)

        self._chip = TintedLabel(radius=20.0, tint=0.30, border=0.0)
        self._chip.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._chip.setFixedSize(76, 76)
        self._chip.setAlignment(Qt.AlignCenter)
        row.addWidget(self._chip, alignment=Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setSpacing(4)
        self._title = QLabel()
        tf = self._title.font()
        tf.setBold(True)
        tf.setPointSizeF(tf.pointSizeF() * 2.3)
        self._title.setFont(tf)
        self._tagline = QLabel()
        self._tagline.setWordWrap(True)
        self._tagline.setMaximumWidth(520)
        pf = self._tagline.font()
        pf.setPointSizeF(pf.pointSizeF() * 1.05)
        self._tagline.setFont(pf)
        self._count = TintedLabel(radius=1000.0, tint=0.22, border=0.3)
        self._count.setContentsMargins(14, 3, 14, 3)
        cf = self._count.font()
        cf.setBold(True)
        self._count.setFont(cf)
        for w in (self._title, self._tagline, self._count):
            w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        col.addStretch(1)
        col.addWidget(self._title)
        col.addWidget(self._tagline)
        col.addSpacing(6)
        col.addWidget(self._count, alignment=Qt.AlignLeft)
        col.addStretch(1)
        row.addLayout(col, stretch=1)

        self._fade = None

    def set_category(self, title: str, tagline: str, count_text: str,
                     colors: tuple[str, str], icon_svg: str) -> None:
        self._c1, self._c2 = QColor(colors[0]), QColor(colors[1])
        self._svg = icon_svg
        self._title.setText(title)
        self._tagline.setText(tagline)
        self._count.setText(count_text)
        self._count.set_tint_color(self._c1)
        self._chip.set_tint_color(self._c1)

        dark = self.palette().color(QPalette.Window).lightness() < 128
        accent = self._c1 if dark else self._c2
        icon = svg_icon(icon_svg.replace("#FFFFFF", accent.name()), 44)
        if not icon.isNull():
            self._chip.setPixmap(icon.pixmap(QSize(44, 44)))
        mark = svg_icon(icon_svg.replace("#FFFFFF", self._c1.name()), 220)
        self._mark = mark.pixmap(QSize(220, 220))
        self.update()
        # Entrada suave al cambiar de categoría. El efecto de opacidad se
        # quita al terminar: dejarlo puesto obliga a repintar el banner
        # entero en un búfer en cada fotograma del scroll y lo hace ir a tirones.
        if self._fade is not None:
            self._fade.stop()
        fx = QGraphicsOpacityEffect(self)
        fx.setOpacity(0.0)
        self.setGraphicsEffect(fx)
        anim = QPropertyAnimation(fx, b"opacity", self)
        anim.setDuration(380)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: self.setGraphicsEffect(None))
        self._fade = anim
        anim.start()

    def setCount(self, count_text: str) -> None:
        self._count.setText(count_text)

    def paintEvent(self, _event) -> None:
        from PySide6.QtGui import QRadialGradient
        window = self.palette().color(QPalette.Window)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(r, 22, 22)
        p.setClipPath(path)

        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0.0, blend(window, self._c1, 0.34))
        grad.setColorAt(0.55, blend(window, self._c2, 0.18))
        grad.setColorAt(1.0, blend(window, self._c1, 0.08))
        p.fillPath(path, grad)

        # Brillo suave detrás del icono grande (lado derecho).
        cx, cy = r.right() - r.height() * 0.55, r.center().y()
        glow = QRadialGradient(QPointF(cx, cy), r.height() * 1.1)
        g0 = QColor(self._c1); g0.setAlpha(110)
        g1 = QColor(self._c1); g1.setAlpha(0)
        glow.setColorAt(0.0, g0)
        glow.setColorAt(1.0, g1)
        p.fillRect(r, glow)

        # Anillos concéntricos decorativos.
        for i, rad in enumerate((r.height() * 0.55, r.height() * 0.85, r.height() * 1.15)):
            ring = QColor(self._c1)
            ring.setAlpha(60 - i * 16)
            p.setPen(QPen(ring, 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rad, rad)

        # Icono de la categoría como marca de agua gigante, inclinado.
        if not self._mark.isNull():
            p.save()
            p.setOpacity(0.22)
            p.translate(cx, cy)
            p.rotate(-12)
            sz = min(r.height() * 1.25, 220)
            p.drawPixmap(QRectF(-sz / 2, -sz / 2, sz, sz).toRect(), self._mark)
            p.restore()

        p.setClipping(False)
        p.setPen(QPen(blend(window, self._c1, 0.55), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 22, 22)
        p.end()


# Mientras se hace scroll, las tarjetas no estrenan sombra: el contenido se
# mueve bajo el puntero y dispararía cientos de enter/leave con efectos.
_SCROLLING = False


def _set_scrolling(active: bool) -> None:
    global _SCROLLING
    _SCROLLING = active


def attach_hover_lift(widget: QWidget, max_blur: float = 26.0) -> None:
    """Sombra suave que crece/encoge con una animación corta al pasar
    el mouse — un detalle ligero de "elevación" para tarjetas y tiles,
    sin tocar el layout (no mueve ni redimensiona el widget).

    Rendimiento: un QGraphicsEffect permanente obliga a pintar cada
    tarjeta en un pixmap aparte y frena el scroll cuando hay cientos. Por
    eso el efecto solo existe mientras el puntero está encima (y no se
    crea durante el scroll); al salir se anima a 0 y se elimina."""
    state = {"effect": None, "anim": None}

    def _drop_effect():
        if state["effect"] is not None:
            widget.setGraphicsEffect(None)   # Qt destruye el efecto
            state["effect"] = None
            state["anim"] = None

    def _animate_to(value: float, remove_when_done: bool):
        effect = state["effect"]
        if effect is None:
            return
        anim = state["anim"]
        if anim is not None:
            anim.stop()
        anim = QPropertyAnimation(effect, b"blurRadius", widget)
        anim.setDuration(150)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(effect.blurRadius())
        anim.setEndValue(value)
        if remove_when_done:
            anim.finished.connect(_drop_effect)
        state["anim"] = anim
        anim.start()

    orig_enter = widget.enterEvent
    orig_leave = widget.leaveEvent

    def _enter(event):
        if not _SCROLLING:
            if state["effect"] is None:
                effect = QGraphicsDropShadowEffect(widget)
                effect.setColor(QColor(0, 0, 0, 90))
                effect.setOffset(0, 2)
                effect.setBlurRadius(0)
                widget.setGraphicsEffect(effect)
                state["effect"] = effect
            _animate_to(max_blur, False)
        orig_enter(event)

    def _leave(event):
        _animate_to(0.0, True)
        orig_leave(event)

    widget.enterEvent = _enter
    widget.leaveEvent = _leave


class CategoryTileButton(QPushButton):
    """Tile de categoría (Create/Work/Play/Socialise/Learn/Develop como en
    GNOME Software), con un estilo discreto: fondo translúcido del color
    de la categoría, borde fino y el icono dentro de un contenedor
    redondeado más marcado. El texto usa el color de texto del tema, así
    que se lee igual en claro y oscuro. No es "checkable": navega a la
    categoría al pulsarla."""

    def __init__(self, icon_svg: str, label: str, colors: tuple[str, str] = ("#6366F1", "#4347B0"),
                 index: int = 0, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(64)
        self.setToolTip(label)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setText("")  # el contenido se dibuja con labels internos

        c1, c2 = QColor(colors[0]), QColor(colors[1])
        self._tint = c1
        dark_theme = self.palette().color(QPalette.Window).lightness() < 128
        icon_color = c1 if dark_theme else c2

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(12)
        row.addStretch(1)

        chip = TintedLabel(radius=11.0, tint=0.24, color=c1, border=0.0)
        chip.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        chip.setFixedSize(38, 38)
        chip.setAlignment(Qt.AlignCenter)
        icon = svg_icon(icon_svg.replace("#FFFFFF", icon_color.name()), 22)
        if not icon.isNull():
            chip.setPixmap(icon.pixmap(QSize(22, 22)))
        row.addWidget(chip, alignment=Qt.AlignVCenter)

        text_lbl = QLabel(label)
        text_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        tf = text_lbl.font()
        tf.setPointSizeF(tf.pointSizeF() * 1.1)
        tf.setBold(True)
        text_lbl.setFont(tf)
        row.addWidget(text_lbl, alignment=Qt.AlignVCenter)
        row.addStretch(1)

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, _event) -> None:
        palette = self.palette()
        window = palette.color(QPalette.Window)
        if self.isDown():
            amount = 0.32
        elif self.underMouse():
            amount = 0.22
        else:
            amount = 0.12
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(blend(window, self._tint, amount))
        painter.setPen(QPen(blend(window, self._tint, amount + 0.2), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        painter.end()
