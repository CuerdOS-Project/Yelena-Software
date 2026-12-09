from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor, QConicalGradient, QPainter, QPainterPath, QPalette, QPen,
)
from PySide6.QtWidgets import QWidget

from .theme import blend

_SWEEP_DEG_PER_SEC = 140.0
_PLANE_COUNT = 5
_PLANE_SHAPE = (
    (0.0, -1.0), (0.12, -0.3), (0.9, 0.15), (0.9, 0.3), (0.12, 0.1),
    (0.1, 0.6), (0.35, 0.8), (0.35, 0.92), (0.0, 0.82), (-0.35, 0.92),
    (-0.35, 0.8), (-0.1, 0.6), (-0.12, 0.1), (-0.9, 0.3), (-0.9, 0.15),
    (-0.12, -0.3),
)


class _Plane:
    __slots__ = ("x", "y", "heading", "speed")

    def __init__(self, inside: bool):
        self.respawn(inside)

    def respawn(self, inside: bool = False) -> None:
        if inside:
            r = math.sqrt(random.uniform(0.05, 0.8))
            a = random.uniform(0, math.tau)
        else:
            r = 1.05
            a = random.uniform(0, math.tau)
        self.x, self.y = r * math.cos(a), r * math.sin(a)
        target = random.uniform(0, math.tau)
        tx, ty = 0.6 * math.cos(target) * random.random(), 0.6 * math.sin(target) * random.random()
        self.heading = math.atan2(ty - self.y, tx - self.x)
        self.speed = random.uniform(0.05, 0.11)

    def step(self, dt: float) -> None:
        self.x += math.cos(self.heading) * self.speed * dt
        self.y += math.sin(self.heading) * self.speed * dt
        if self.x * self.x + self.y * self.y > 1.12 ** 2:
            self.respawn()


class RadarView(QWidget):
    def __init__(self, size: int = 220, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._planes = [_Plane(True) for _ in range(_PLANE_COUNT)]
        self._t0 = time.monotonic()
        self._last = self._t0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(now - self._last, 0.1)
        self._last = now
        for plane in self._planes:
            plane.step(dt)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._t0 = self._last = time.monotonic()
        self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def paintEvent(self, event):  # noqa: N802 (Qt override)
        pal = self.palette()
        accent = pal.color(QPalette.Highlight)
        base = pal.color(QPalette.Window)
        text = pal.color(QPalette.WindowText)
        grid = blend(base, text, 0.22)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height())
        radius = side / 2 - 3
        p.translate(self.width() / 2, self.height() / 2)

        fill = QColor(accent)
        fill.setAlphaF(0.08)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawEllipse(QPointF(0, 0), radius, radius)

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(grid, 1))
        for k in (1, 2, 3):
            r = radius * k / 3
            p.drawEllipse(QPointF(0, 0), r, r)
        p.drawLine(QPointF(-radius, 0), QPointF(radius, 0))
        p.drawLine(QPointF(0, -radius), QPointF(0, radius))

        sweep = (-(time.monotonic() - self._t0) * _SWEEP_DEG_PER_SEC) % 360
        cone = QConicalGradient(QPointF(0, 0), sweep)
        head = QColor(accent)
        head.setAlphaF(0.55)
        tail = QColor(accent)
        tail.setAlphaF(0.0)
        cone.setColorAt(0.0, head)
        cone.setColorAt(0.28, tail)
        cone.setColorAt(1.0, tail)
        p.setPen(Qt.NoPen)
        p.setBrush(cone)
        p.drawEllipse(QPointF(0, 0), radius, radius)

        line = QColor(accent)
        p.setPen(QPen(line, 1.6))
        rad = math.radians(sweep)
        p.drawLine(QPointF(0, 0), QPointF(radius * math.cos(rad), -radius * math.sin(rad)))

        p.setPen(QPen(blend(base, text, 0.45), 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), radius, radius)

        scale = max(5.0, radius * 0.055)
        for plane in self._planes:
            bearing = math.degrees(math.atan2(-plane.y, plane.x)) % 360
            elapsed = (bearing - sweep) % 360
            glow = max(0.0, 1.0 - elapsed / 330.0) ** 1.6
            alpha = 0.1 + 0.9 * glow
            color = QColor(accent)
            color.setAlphaF(alpha)
            p.save()
            p.translate(plane.x * radius, plane.y * radius)
            p.rotate(math.degrees(plane.heading) + 90)
            path = QPainterPath()
            for i, (px, py) in enumerate(_PLANE_SHAPE):
                pt = QPointF(px * scale, py * scale)
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            path.closeSubpath()
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawPath(path)
            p.restore()
            if glow > 0.7:
                ring = QColor(accent)
                ring.setAlphaF((glow - 0.7) * 1.5)
                p.setPen(QPen(ring, 1))
                p.setBrush(Qt.NoBrush)
                grow = scale * (1.6 + (1 - glow) * 6)
                p.drawEllipse(QPointF(plane.x * radius, plane.y * radius), grow, grow)

        self._draw_dish(p, radius * 0.15, sweep, accent, base, text)

    @staticmethod
    def _draw_dish(p: QPainter, u: float, sweep: float, accent: QColor,
                   base: QColor, text: QColor) -> None:
        p.save()
        p.setPen(QPen(blend(base, text, 0.35), 1))
        p.setBrush(base)
        p.drawEllipse(QPointF(0, 0), u * 1.35, u * 1.35)
        p.rotate(-sweep)
        bowl = QPainterPath()
        steps = 14
        for i in range(steps + 1):
            y = -1.0 + 2.0 * i / steps
            pt = QPointF((y * y * 0.9 - 0.5) * u, y * u)
            bowl.moveTo(pt) if i == 0 else bowl.lineTo(pt)
        pen = QPen(accent, 2.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(bowl)
        p.setPen(QPen(accent, 1.4))
        focus = QPointF(-0.2 * u, 0)
        p.drawLine(QPointF(-0.5 * u, 0), focus)
        p.setPen(Qt.NoPen)
        p.setBrush(accent)
        p.drawEllipse(focus, u * 0.14, u * 0.14)
        p.restore()
