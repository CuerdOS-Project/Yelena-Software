# Vera_Shop — estado en vivo de una tarea sobre un paquete
#
# Piezas compartidas por las tarjetas de búsqueda y la ficha de detalle para
# mostrar, junto al paquete afectado, qué está haciendo la cola de tareas
# (instalando, eliminando, actualizando, en cola…) con su progreso.

from __future__ import annotations

import re

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QLabel, QProgressBar, QSizePolicy

from core.i18n import tr
from backend.models import Package, Task, TaskState, TaskType
from backend.op_gate import op_gate

# Tareas que el usuario lanza sobre un paquete concreto desde la tienda.
PACKAGE_TASK_TYPES = (TaskType.INSTALL, TaskType.REMOVE, TaskType.UPDATE)

_VERB_KEY = {
    TaskType.INSTALL: "installing",
    TaskType.REMOVE: "removing",
    TaskType.UPDATE: "updating",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def package_key(pkg: Package) -> str:
    """Clave estable de un paquete (misma que usa la búsqueda)."""
    package_id = str(getattr(pkg, "id", "") or pkg.name)
    return f"{pkg.source.value}:{package_id}"


def technical_name(pkg: Package) -> str:
    """Nombre técnico: pkgname (xbps/AppImage), id de AppStream (Flatpak)."""
    if pkg.pkgname:
        return pkg.pkgname
    if pkg.appstream_id:
        return pkg.appstream_id
    return str(pkg.id).split(":", 1)[-1]


def active_task_for(task_manager, pkg: Package | None) -> Task | None:
    """Tarea de instalar/eliminar/actualizar aún viva para este paquete."""
    if task_manager is None or pkg is None:
        return None
    key = package_key(pkg)
    for task in task_manager.active_tasks:
        if task.task_type in PACKAGE_TASK_TYPES and package_key(task.package) == key:
            return task
    return None


def clean_status(raw: str) -> str:
    """Quita ANSI y se queda con el último tramo tras '\\r' (barras de progreso)."""
    raw = raw or ""
    if "\r" in raw:
        parts = [p for p in raw.split("\r") if p.strip()]
        raw = parts[-1] if parts else ""
    return _ANSI_RE.sub("", raw).strip()


def verb(task: Task) -> str:
    key = _VERB_KEY.get(task.task_type)
    return tr(key) if key else tr("task_running")


def status_line(task: Task) -> str:
    """«Instalando… · <última línea del backend>» o «En cola»."""
    if task.state == TaskState.PENDING:
        return tr("task_waiting_update" if op_gate.updates_active else "task_queued_sub")
    text = verb(task)
    detail = clean_status(task.status_text)
    if detail:
        text += f" · {detail}"
    return text


def make_progress_bar(height: int = 5) -> QProgressBar:
    bar = QProgressBar()
    bar.setTextVisible(False)
    bar.setFixedHeight(height)
    bar.setRange(0, 100)
    return bar


def apply_progress(bar: QProgressBar, task: Task) -> None:
    """Barra determinada si hay porcentaje; en marcha sin dato, indeterminada."""
    running = task.state == TaskState.RUNNING
    if running and (task.progress_indeterminate or task.progress <= 0):
        if bar.maximum() != 0:
            bar.setRange(0, 0)
        return
    if bar.maximum() != 100:
        bar.setRange(0, 100)
    bar.setValue(task.progress if running else 0)


class ElideLabel(QLabel):
    """Etiqueta de una sola línea que elide con «…» en vez de ensanchar el
    contenedor (el estado del backend puede ser muy largo)."""

    def __init__(self, text: str = "", muted: bool = False, parent=None):
        super().__init__(parent)
        self._full = ""
        self._muted = muted
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 (API de Qt)
        text = text or ""
        if text == self._full:
            return
        self._full = text
        self.setToolTip(text)
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._full

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self.fontMetrics().height() + 2)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self.fontMetrics().height() + 2)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        role = QPalette.PlaceholderText if self._muted else QPalette.WindowText
        p.setPen(self.palette().color(role))
        elided = self.fontMetrics().elidedText(self._full, Qt.ElideRight, self.width())
        p.drawText(self.rect(), int(self.alignment()) | Qt.AlignVCenter, elided)
        p.end()
