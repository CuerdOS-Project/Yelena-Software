# Yelena Software — Gestor de tareas
#
# Lista operativa compacta: una fila por tarea con icono de la app, nombre,
# acción, hora y duración, icono de la fuente, estado (punto + texto) y los
# botones reintentar, quitar y expandir. Todos los iconos son SVG.
# El log de la terminal se despliega en línea, justo debajo de su fila.
# Barra superior única: búsqueda, filtro, contadores y "Limpiar".
#
# Criterio visual: sobrio y escaneable. Como mucho un acento de color por
# fila (el punto de estado); botones fantasma sin relleno ni borde que solo
# se tiñen al pasar el cursor; la fuente se muestra con su icono SVG.
# Los colores salen de la paleta activa; solo los acentos semánticos
# (verde/rojo/ámbar) están fijados y se ajustan al brillo del tema.

from __future__ import annotations

import html
import random
import re
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot, QTimer, QSize, QEvent, QRect, QRectF
from PySide6.QtGui import (
    QColor, QPalette, QPainter, QPen, QFont, QIcon,
    QTextCharFormat, QSyntaxHighlighter, QGuiApplication, QCursor, QTextCursor,
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QScrollArea, QFrame,
    QLineEdit, QPlainTextEdit, QPushButton, QStackedWidget, QFileDialog,
    QMessageBox, QToolTip, QSizePolicy, QStackedLayout,
)

from core.i18n import tr
from core.svg_icons import svg_data_uri
from backend.models import Task, TaskState, TaskType
from backend.op_gate import op_gate
from backend.task_manager import TaskManager
from .native_widgets import (
    AlertBanner, NativeProgressBar, CardFrame, SegmentedControl,
    MultilineElideLabel, symbolic_icon, _mix,
)
from .chibi_widget import ChibiPlaceholder
from .icon_widget import AppIconWidget
from .theme import mark_terminal, scaled_font, semantic_color, set_text_color

_ACTIVE   = (TaskState.PENDING, TaskState.RUNNING)
_FINISHED = (TaskState.DONE, TaskState.FAILED, TaskState.CANCELLED)

# Frases de Yelena (ilustración Dreamer) cuando no hay ninguna tarea.
_DREAMER_PHRASE_KEYS = (
    "tasks_empty_dreamer_1",
    "tasks_empty_dreamer_2",
    "tasks_empty_dreamer_3",
    "tasks_empty_dreamer_4",
)

# Tope de líneas conservadas en la consola (evita congelar la UI); igual al
# del registro de la tarea (backend.models.LOG_MAX_LINES).
_MAX_LINES = 10000

# Mínimo entre repintados de una tarea con salida a ráfagas (ms).
_UI_FLUSH_MS = 100

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

_TYPE_KEYS = {
    TaskType.INSTALL:         "task_type_install",
    TaskType.REMOVE:          "task_type_remove",
    TaskType.UPDATE:          "task_type_update",
    TaskType.REFRESH:         "task_type_refresh",
    TaskType.LOCAL_INSTALL:   "task_type_local_install",
    TaskType.LOCAL_REMOVE:    "task_type_local_remove",
    TaskType.LOCAL_REINSTALL: "task_type_local_reinstall",
}

# Clave de traducción por estado (el color lo pone _state_color)
_STATE_KEY = {
    TaskState.PENDING:   "task_pending",
    TaskState.RUNNING:   "task_running",
    TaskState.DONE:      "task_done",
    TaskState.FAILED:    "task_failed",
    TaskState.CANCELLED: "task_cancelled",
}


# ─────────────────────────────────────────────────────────────────────────────
# Utilidades
# ─────────────────────────────────────────────────────────────────────────────

def _is_dark(pal: QPalette) -> bool:
    return pal.color(QPalette.Window).lightness() < 128


def _state_color(state: TaskState, pal: QPalette) -> QColor:
    """Color de acento por estado, con contraste correcto en claro y oscuro."""
    if state == TaskState.RUNNING:
        return pal.color(QPalette.Highlight)
    dark = _is_dark(pal)
    table = {
        TaskState.DONE:      ("#3DBE8B", "#1E7A58"),   # esmeralda/viridian
        TaskState.FAILED:    ("#FF7771", "#B71C1C"),
        TaskState.CANCELLED: ("#FFC247", "#7A4B00"),
        TaskState.PENDING:   ("#B9C0C9", "#50555D"),
    }
    d, l = table.get(state, table[TaskState.PENDING])
    return QColor(d if dark else l)


def _type_label(tt: TaskType) -> str:
    key = _TYPE_KEYS.get(tt)
    text = tr(key) if key else tt.value
    return tt.value if text == key else text


def _clean_line(raw: str) -> str:
    """Quita ANSI y se queda con el último tramo tras '\\r' (barras de progreso)."""
    if "\r" in raw:
        parts = [p for p in raw.split("\r") if p.strip()]
        raw = parts[-1] if parts else ""
    return _ANSI_RE.sub("", raw).rstrip()


def _fmt_duration(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m"


def _fmt_clock(ts: float) -> str:
    if not ts:
        return "—"
    lt = time.localtime(ts)
    if time.strftime("%Y%m%d", lt) == time.strftime("%Y%m%d"):
        return time.strftime("%H:%M:%S", lt)
    return time.strftime("%d/%m %H:%M:%S", lt)


def _task_duration(task: Task) -> float | None:
    if not task.started_at:
        return None
    return (task.finished_at or time.time()) - task.started_at


def _set_icon(btn: QPushButton, kind: str, size: int = 16,
              on_accent: bool = False) -> None:
    """Asigna un icono symbolic (SVG dibujado, color del tema) a un botón y
    recuerda su tipo para repintarlo si cambia la paleta."""
    btn.setProperty("iconKind", kind)
    btn.setProperty("iconOnAccent", on_accent)
    btn.setIconSize(QSize(size, size))
    pal = btn.palette()
    col = pal.color(QPalette.HighlightedText if on_accent else QPalette.ButtonText)
    btn.setIcon(symbolic_icon(kind, color=col, size=size))


def _refresh_icons(root: QWidget) -> None:
    for b in root.findChildren(QPushButton):
        kind = b.property("iconKind")
        if kind:
            _set_icon(b, kind, b.iconSize().width() or 16,
                      bool(b.property("iconOnAccent")))


# ─────────────────────────────────────────────────────────────────────────────
# Etiqueta elidida
# ─────────────────────────────────────────────────────────────────────────────

class _MetaLabel(QLabel):
    """Metadatos en una línea con el mismo aspecto que la versión de las
    tarjetas de «Instaladas» (objectName `cardAppDesc`: toma el estilo del
    tema), separados por un punto SVG en lugar de un glifo de texto."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cardAppDesc")
        self.setTextFormat(Qt.RichText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._parts: list[str] = []

    def parts(self) -> list[str]:
        return list(self._parts)

    def set_parts(self, parts) -> None:
        parts = [x for x in parts if x]
        if parts != self._parts:
            self._parts = parts
            self._render()

    def _render(self) -> None:
        dot = svg_data_uri(
            "dot", self.palette().color(QPalette.PlaceholderText).name())
        sep = f"&nbsp;&nbsp;<img src='{dot}' width='6' height='6'>&nbsp;&nbsp;"
        self.setText(sep.join(html.escape(x) for x in self._parts))
        self._sync_tip()

    def _sync_tip(self) -> None:
        need = self.fontMetrics().horizontalAdvance("   ".join(self._parts))
        self.setToolTip(", ".join(self._parts) if need > self.width() else "")

    def minimumSizeHint(self) -> QSize:
        return QSize(16, super().minimumSizeHint().height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_tip()

    def changeEvent(self, e):
        if e.type() == QEvent.PaletteChange:
            self._render()
        super().changeEvent(e)


# ─────────────────────────────────────────────────────────────────────────────
# Resaltado de la salida
# ─────────────────────────────────────────────────────────────────────────────

_RE_ERR   = re.compile(r"(?i)\b(error|errors|failed|failure|fatal|cannot|can't|unable|denied|"
                       r"no such|not found|traceback|falló|fallo|no se pudo|denegado)\b")
_RE_WARN  = re.compile(r"(?i)\b(warning|warn|deprecated|aviso|advertencia)\b")
_RE_STAGE = re.compile(r"(?i)^\s*(\[\d+/\d+\]\s*)?(downloading|unpacking|configuring|installing|"
                       r"updating|removing|fetching|purging|verifying|checking|extracting|"
                       r"descargando|instalando|actualizando|desinstalando|eliminando)\b")
_RE_OK    = re.compile(r"(?i)\b(done|complete|completed|installed|finished|success|successfully|"
                       r"listo|completad[ao]|correctamente)\b")


class _OutputHighlighter(QSyntaxHighlighter):
    def __init__(self, doc, dark: bool):
        super().__init__(doc)
        self.set_dark(dark, rehighlight=False)

    def set_dark(self, dark: bool, rehighlight: bool = True) -> None:
        def fmt(color: str, italic=False) -> QTextCharFormat:
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            f.setFontItalic(italic)
            return f
        if dark:
            self._err, self._warn = fmt("#F87171"), fmt("#FBBF24")
            self._ok, self._stage = fmt("#4ADE80"), fmt("#7DD3FC")
        else:
            self._err, self._warn = fmt("#B91C1C"), fmt("#92400E")
            self._ok, self._stage = fmt("#15803D"), fmt("#0369A1")
        if rehighlight:
            self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        if _RE_ERR.search(text):
            self.setFormat(0, len(text), self._err)
        elif _RE_WARN.search(text):
            self.setFormat(0, len(text), self._warn)
        elif _RE_STAGE.search(text):
            self.setFormat(0, len(text), self._stage)
        elif _RE_OK.search(text):
            self.setFormat(0, len(text), self._ok)


# ─────────────────────────────────────────────────────────────────────────────
# Controles de la fila: botón fantasma y estado (punto + texto)
# ─────────────────────────────────────────────────────────────────────────────

def _tabular(font: QFont) -> QFont:
    """Cifras de ancho fijo (OpenType `tnum`) para horas y duraciones, de modo
    que las filas no «bailen» cuando cambia un dígito."""
    try:
        font.setFeature(QFont.Tag("tnum"), 1)
    except Exception:           # Qt < 6.7 o fuente sin esa característica
        pass
    return font


def _muted(pal: QPalette, t: float = 0.45) -> QColor:
    """Color de texto atenuado: el de texto mezclado con el fondo de la tarjeta."""
    return _mix(pal.color(QPalette.WindowText), pal.color(QPalette.Base), t)


class _GhostButton(QPushButton):
    """Botón plano: sin relleno ni borde en reposo (icono o texto atenuado);
    al pasar el cursor se tiñe de neutro o, si es destructivo (`danger`), de
    rojo. `outline=True` añade un contorno fino para acciones con texto
    (Copiar, Guardar). Se dibuja a mano para no depender del QSS global, que
    pinta `:checked` con el color de acento."""

    _ICON = 16

    def __init__(self, kind: str = "", text: str = "", tip: str = "", *,
                 danger: bool = False, outline: bool = False,
                 checkable: bool = False, parent=None):
        super().__init__(text, parent)
        self._kind = kind
        self._danger = danger
        self._outline = outline
        self._hot = False
        self._kbd_focus = False        # anillo solo si el foco llegó con Tab
        self._icons: dict[tuple, QIcon] = {}
        self.setCheckable(checkable)
        self.setFlat(True)
        self.setAutoDefault(False)
        self.setDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover, True)
        if tip or text:
            self.setToolTip(tip)
            self.setAccessibleName(tip or text)
        if text:
            self.setFont(scaled_font(self.font(), 0.92))
            self.setFixedHeight(26)
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        else:
            self.setFixedSize(28, 28)

    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self.update()

    def event(self, e):
        t = e.type()
        if t == QEvent.HoverEnter:
            self._hot = True
            self.update()
        elif t in (QEvent.HoverLeave, QEvent.EnabledChange):
            self._hot = False
            self.update()
        return super().event(e)

    def focusInEvent(self, e):
        self._kbd_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason,
                                         Qt.ShortcutFocusReason)
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        self._kbd_focus = False
        super().focusOutEvent(e)

    def _icon(self, kind: str, color: QColor, size: int) -> QIcon:
        key = (kind, color.rgba(), size)
        ic = self._icons.get(key)
        if ic is None:
            ic = self._icons[key] = symbolic_icon(kind, color=color, size=size)
        return ic

    def sizeHint(self) -> QSize:
        text = self.text()
        if not text:
            return QSize(28, 28)
        fm = self.fontMetrics()
        icon_w = (14 + 6) if self._kind else 0
        return QSize(10 + icon_w + fm.horizontalAdvance(text) + 10, 26)

    def paintEvent(self, _e):
        pal = self.palette()
        fg, base = pal.color(QPalette.WindowText), pal.color(QPalette.Base)
        enabled = self.isEnabled()
        hot = enabled and (self._hot or self.isDown())
        tint = semantic_color("error", self) if self._danger else fg
        if not enabled:
            col = _mix(fg, base, 0.72)
        elif hot:
            col = tint
        else:
            col = _mix(fg, base, 0.40)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if hot:
            wash = QColor(tint)
            wash.setAlpha(46 if self.isDown() else 26)
            p.setPen(Qt.NoPen)
            p.setBrush(wash)
            p.drawRoundedRect(r, 4, 4)
        if self._outline:
            edge = _mix(tint, base, 0.55) if hot else _mix(fg, base, 0.80)
            p.setPen(QPen(edge, 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 4, 4)
        if self.hasFocus() and self._kbd_focus:
            p.setPen(QPen(pal.color(QPalette.Highlight), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 3, 3)

        text = self.text()
        if not text:
            s = self._ICON
            rect = QRect((self.width() - s) // 2, (self.height() - s) // 2, s, s)
            self._icon(self._kind, col, s).paint(p, rect)
        else:
            fm = self.fontMetrics()
            icon_w = (14 + 6) if self._kind else 0
            x = (self.width() - (icon_w + fm.horizontalAdvance(text))) / 2
            if self._kind:
                rect = QRect(int(x), (self.height() - 14) // 2, 14, 14)
                self._icon(self._kind, col, 14).paint(p, rect)
            p.setPen(col)
            p.setFont(self.font())
            p.drawText(QRectF(x + icon_w, 0, fm.horizontalAdvance(text) + 2, self.height()),
                       int(Qt.AlignLeft | Qt.AlignVCenter), text)
        p.end()


class _StatusIndicator(QWidget):
    """Estado como punto de color + texto plano (sin píldora rellena).
    Ancho reservado para el texto más largo: así las columnas de todas las
    filas quedan alineadas. El texto solo se colorea en «Error»."""

    _DOT = 7
    _GAP = 7

    def __init__(self, texts, parent=None):
        super().__init__(parent)
        self._state = TaskState.PENDING
        self._text = ""
        reserve = max((self.fontMetrics().horizontalAdvance(t) for t in texts), default=0)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFixedSize(self._DOT + self._GAP + reserve + 2, 22)

    def set_state(self, state: TaskState, text: str) -> None:
        if state != self._state or text != self._text:
            self._state, self._text = state, text
            self.update()

    def paintEvent(self, _e):
        pal = self.palette()
        dot = _state_color(self._state, pal)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cy = self.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        p.drawEllipse(QRectF(0.5, cy - self._DOT / 2, self._DOT, self._DOT))
        p.setPen(dot if self._state == TaskState.FAILED else _muted(pal, 0.12))
        x = self._DOT + self._GAP
        txt = self.fontMetrics().elidedText(self._text, Qt.ElideRight, self.width() - x)
        p.drawText(QRectF(x, 0, self.width() - x, self.height()),
                   int(Qt.AlignLeft | Qt.AlignVCenter), txt)
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# Fila de tarea (lista limpia: borde de 1 px, radio pequeño, sin sombras)
# ─────────────────────────────────────────────────────────────────────────────

class TaskRow(CardFrame):
    """Fila: icono, nombre y metadatos a la izquierda; icono de la fuente, estado
    y botones (reintentar o cancelar, quitar, expandir) a la derecha.
    Al expandir muestra la salida del proceso."""

    cancel_requested  = Signal(str)
    retry_requested   = Signal(str)
    fix_requested     = Signal(str)
    dismiss_requested = Signal(str)

    _R_INNER = 6        # radio del bloque de log (menor que el 10 de la tarjeta)

    def __init__(self, task: Task, parent=None):
        super().__init__(parent)
        self.task_id = task.id
        self._task = task
        self._shown = 0               # índice ABSOLUTO de log ya volcado en la consola
        self._live_shown = False      # el último bloque de la consola es la línea viva
        self._last_state = None       # estado para el que están pintados estado/botones
        self._console_qss = ""
        self.setObjectName("appCard")          # igual que InstalledRow
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)  # como InstalledRow
        root.setSpacing(8)

        # ── cabecera ─────────────────────────────────────────────────────────
        self._head = QWidget()
        head = QHBoxLayout(self._head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(12)
        pkg = task.package
        head.addWidget(AppIconWidget(
            pkg.name, icon_name=pkg.icon_name, icon_url=pkg.icon_url,
            size=36, radius=9, fallback_icon_name=pkg.icon_fallback_name))

        info = QVBoxLayout()
        info.setSpacing(1)
        self._name = MultilineElideLabel(pkg.name, max_lines=1)
        self._name.setObjectName("cardAppName")
        info.addWidget(self._name)
        self._sub = _MetaLabel()
        self._sub.setFont(_tabular(self._sub.font()))
        info.addWidget(self._sub)
        head.addLayout(info, stretch=1)

        # Icono SVG de la fuente de software (sistema, Flatpak, AppImage), el
        # mismo que muestran las tarjetas de «Instaladas».
        from .pkg_icons import PkgTypeBadge
        self._source = PkgTypeBadge.for_package(pkg, 26)
        head.addWidget(self._source, 0, Qt.AlignVCenter)
        self._status = _StatusIndicator([tr(k).rstrip("….").strip()
                                         for k in _STATE_KEY.values()])
        head.addWidget(self._status, 0, Qt.AlignVCenter)
        head.addSpacing(4)

        self._fix_btn = _GhostButton("", tr("tasks_fix"), tr("tasks_fix_tip"),
                                     outline=True)
        self._fix_btn.clicked.connect(lambda: self.fix_requested.emit(self.task_id))
        self._fix_btn.setVisible(False)
        head.addWidget(self._fix_btn, 0, Qt.AlignVCenter)

        # Reintentar (tarea terminada) y Cancelar (tarea activa) comparten
        # hueco, y la papelera lo conserva al ocultarse: así origen y estado
        # quedan en la misma columna en todas las filas.
        self._action = QWidget()
        self._action.setFixedSize(28, 28)
        slot = QStackedLayout(self._action)
        slot.setContentsMargins(0, 0, 0, 0)
        self._retry_btn = _GhostButton("reload", tip=tr("tasks_retry"))
        self._retry_btn.clicked.connect(lambda: self.retry_requested.emit(self.task_id))
        self._cancel_btn = _GhostButton("cancel", tip=tr("tasks_cancel"), danger=True)
        self._cancel_btn.clicked.connect(lambda: self.cancel_requested.emit(self.task_id))
        slot.addWidget(self._retry_btn)
        slot.addWidget(self._cancel_btn)
        self._slot = slot
        head.addWidget(self._action, 0, Qt.AlignVCenter)

        self._trash = _GhostButton("trash", tip=tr("tasks_dismiss"), danger=True)
        self._trash.clicked.connect(lambda: self.dismiss_requested.emit(self.task_id))
        sp = self._trash.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self._trash.setSizePolicy(sp)
        head.addWidget(self._trash, 0, Qt.AlignVCenter)

        self._toggle = _GhostButton("chevron_down", tip=tr("tasks_show_output"),
                                    checkable=True)
        self._toggle.toggled.connect(self._on_toggled)
        head.addWidget(self._toggle, 0, Qt.AlignVCenter)
        self._head.setCursor(Qt.PointingHandCursor)
        root.addWidget(self._head)

        # ── barra de progreso fina (solo activas) ────────────────────────────
        self._progress = NativeProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setFixedHeight(3)
        root.addWidget(self._progress)

        # ── alerta de error (solo tareas fallidas) ───────────────────────────
        self._alert = AlertBanner()
        self._alert.setVisible(False)
        root.addWidget(self._alert)

        # ── salida desplegable ───────────────────────────────────────────────
        self._log_box = QWidget()
        lb = QVBoxLayout(self._log_box)
        lb.setContentsMargins(0, 2, 0, 0)
        lb.setSpacing(6)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        self._log_icon = QLabel()
        self._log_icon.setFixedSize(14, 14)
        bar.addWidget(self._log_icon, 0, Qt.AlignVCenter)
        self._log_title = QLabel("")
        self._log_title.setForegroundRole(QPalette.PlaceholderText)
        self._log_title.setFont(scaled_font(self._log_title.font(), 0.92))
        bar.addWidget(self._log_title, 1, Qt.AlignVCenter)
        self._copy_btn = _GhostButton("copy", tr("tasks_copy_output"), outline=True)
        self._copy_btn.clicked.connect(self._copy)
        self._save_btn = _GhostButton(
            "save", tr("tasks_save_output").rstrip("….").strip(), outline=True)
        self._save_btn.clicked.connect(self._save)
        bar.addWidget(self._copy_btn, 0, Qt.AlignVCenter)
        bar.addWidget(self._save_btn, 0, Qt.AlignVCenter)
        lb.addLayout(bar)

        self._console = QPlainTextEdit()
        self._console.setObjectName("taskConsole")
        self._console.setReadOnly(True)
        self._console.setLineWrapMode(QPlainTextEdit.NoWrap)
        self._console.setMaximumBlockCount(_MAX_LINES + 2)
        mark_terminal(self._console)
        self._console.setUndoRedoEnabled(False)
        self._console.setFixedHeight(180)
        self._hl = _OutputHighlighter(self._console.document(), _is_dark(self.palette()))
        lb.addWidget(self._console)

        # Pie de estado: fuera del bloque de comandos y atenuado.
        self._footer_lbl = QLabel("")
        self._footer_lbl.setFont(scaled_font(self._footer_lbl.font(), 0.92))
        self._footer_lbl.setContentsMargins(2, 0, 0, 0)
        self._footer_lbl.setVisible(False)
        lb.addWidget(self._footer_lbl)
        root.addWidget(self._log_box)
        self._log_box.setVisible(False)

        self.refresh()
        # La paleta (iconos + resaltador) se aplica al construir y cuando
        # cambia el tema; NUNCA por cada línea: rehighlight() recorre todo el
        # documento y congelaba la interfaz con salidas largas.
        self._apply_palette()

    # ── API ──────────────────────────────────────────────────────────────────
    @property
    def task(self) -> Task:
        return self._task

    def log_open(self) -> bool:
        return self._toggle.isChecked()

    def open_log(self) -> None:
        if not self._toggle.isChecked():
            self._toggle.setChecked(True)

    def refresh(self) -> None:
        t = self._task
        st = t.state
        active = st in _ACTIVE
        # Estado y botones solo cambian con el estado: no tocarlos en cada
        # línea de salida (cada setText/setVisible provoca relayout).
        if st != self._last_state:
            self._last_state = st
            self._status.set_state(st, tr(_STATE_KEY[st]).rstrip("….").strip())
            self._slot.setCurrentWidget(self._cancel_btn if active else self._retry_btn)
            self._refresh_alert()
            is_rm = t.task_type == TaskType.REMOVE
            self._fix_btn.setText(
                tr("tasks_fix_remove" if is_rm else "tasks_fix"))
            self._fix_btn.setToolTip(
                tr("tasks_fix_remove_tip" if is_rm else "tasks_fix_tip"))
            self._fix_btn.setFixedWidth(self._fix_btn.sizeHint().width())
            self._fix_btn.setVisible(
                st == TaskState.FAILED and bool(self.fix_packages()))
            self._trash.setVisible(st in _FINISHED)
            self._name.setToolTip(t.package.id)
            self._update_footer()

        self._progress.setVisible(active)
        if active and t.progress_indeterminate:
            if self._progress.maximum() != 0:
                self._progress.setRange(0, 0)
        else:
            if self._progress.maximum() != 100:
                self._progress.setRange(0, 100)
            self._progress.setValue(t.progress)
        self.refresh_sub()

    def _refresh_alert(self) -> None:
        t = self._task
        msg = (t.error_message or "").strip()
        if t.state != TaskState.FAILED or not msg:
            self._alert.setVisible(False)
            return
        deps = self.fix_packages()
        if deps and t.task_type == TaskType.REMOVE:
            self._alert.set_alert(
                "yellow", tr("tasks_remove_deps_title"),
                tr("tasks_remove_deps_msg", pkgs=", ".join(deps)))
        elif deps:
            self._alert.set_alert(
                "yellow", tr("install_update_first_title"), msg)
        else:
            self._alert.set_alert("red", tr("tasks_error_title"), msg)
        self._alert.setVisible(True)

    def fix_packages(self) -> list[str]:
        t = self._task
        if t.task_type not in (TaskType.INSTALL, TaskType.REMOVE):
            return []
        from backend.xbps_error_handler import (
            dependent_packages, shlib_conflict_packages)
        t.flush_log()
        text = "\n".join(t.log_lines)
        if t.task_type == TaskType.REMOVE:
            return dependent_packages(text)
        return shlib_conflict_packages(text)

    def refresh_sub(self) -> None:
        """Acción, hora (duración) y estado, atenuado y con cifras tabulares;
        el separador es un punto SVG."""
        t = self._task
        parts = [_type_label(t.task_type)]
        clock = _fmt_clock(t.started_at or t.created_at)
        d = _task_duration(t)
        if d is not None:
            clock += f" ({_fmt_duration(d)})"
        parts.append(clock)
        if t.state == TaskState.RUNNING:
            status = _clean_line(t.status_text)
            if status:
                parts.append(status)
        elif t.state == TaskState.PENDING:
            key = "task_waiting_update" if op_gate.updates_active else "task_queued_sub"
            parts.append(tr(key))
        self._sub.set_parts(parts)

    def on_progress(self) -> None:
        self.refresh()
        if self.log_open():
            self._sync_output()

    def on_finished(self) -> None:
        self.refresh()
        if self.log_open():
            self._reload_output()

    def resync(self) -> None:
        self.refresh()
        if self.log_open():
            self._sync_output()

    def changeEvent(self, e):
        if e.type() == QEvent.PaletteChange:
            self._apply_palette()
        super().changeEvent(e)

    def _apply_palette(self) -> None:
        pal = self.palette()
        dark = _is_dark(pal)
        if dark != getattr(self, "_hl_dark", None):
            self._hl_dark = dark
            self._hl.set_dark(dark)
        _refresh_icons(self)
        # Bloque de terminal: más oscuro que la fila, borde casi invisible y
        # radio menor que el de la fila para que no parezca «caja dentro de caja».
        base, fg = pal.color(QPalette.Base), pal.color(QPalette.WindowText)
        bg = _mix(base, QColor(0, 0, 0), 0.34) if dark else _mix(base, fg, 0.045)
        qss = (f"QPlainTextEdit#taskConsole {{ background: {bg.name()};"
               f" color: {_mix(fg, bg, 0.10).name()};"
               f" border: 1px solid {_mix(fg, bg, 0.90).name()};"
               f" border-radius: {self._R_INNER}px; padding: 6px 8px; }}")
        if qss != self._console_qss:       # evita bucles entre PaletteChange y la hoja de estilo
            self._console_qss = qss
            self._console.setStyleSheet(qss)
        pm = symbolic_icon("terminal", color=_muted(pal, 0.40),
                           size=14).pixmap(QSize(14, 14))
        self._log_icon.setPixmap(pm)
        self._update_footer()
        self.update()

    # ── despliegue ───────────────────────────────────────────────────────────
    def _on_toggled(self, on: bool) -> None:
        self._toggle.set_kind("chevron_up" if on else "chevron_down")
        self._log_box.setVisible(on)
        if on:
            self._reload_output()
        else:
            self._console.clear()
            self._live_shown = False
            self._live_last = ""
        self.updateGeometry()

    def mousePressEvent(self, e):
        from PySide6.QtWidgets import QAbstractButton
        if (e.button() == Qt.LeftButton
                and not isinstance(self.childAt(e.position().toPoint()), QAbstractButton)
                and e.position().y() <= self._head.geometry().bottom() + 1):
            self._toggle.toggle()
            return
        super().mousePressEvent(e)

    # ── salida ───────────────────────────────────────────────────────────────
    def _footer(self) -> str:
        t = self._task
        if t.state not in _FINISHED:
            return ""
        d = _task_duration(t)
        key = {
            TaskState.DONE:      "tasks_footer_done",
            TaskState.FAILED:    "tasks_footer_failed",
            TaskState.CANCELLED: "tasks_footer_cancelled",
        }[t.state]
        return tr(key, t=_fmt_duration(d) if d is not None else "—")

    def _update_footer(self) -> None:
        """Pie de estado («Finalizada correctamente en 6s») bajo el bloque de
        comandos y atenuado."""
        text = self._footer().strip()
        self._footer_lbl.setVisible(bool(text))
        if not text:
            return
        pal = self.palette()
        col = _muted(pal, 0.40)
        if self._task.state == TaskState.FAILED:
            col = _mix(_state_color(TaskState.FAILED, pal), pal.color(QPalette.Base), 0.20)
        set_text_color(self._footer_lbl, col)
        self._footer_lbl.setText(text)

    def _reload_output(self) -> None:
        t = self._task
        new, total, live = t.read_log(0)
        self._shown = total
        lines = [_clean_line(l) for l in new[-_MAX_LINES:]]
        live_text = _clean_line(live) if live else ""
        if live_text:
            lines.append(live_text)
        if not lines:
            if t.state == TaskState.FAILED and (t.error_message or "").strip():
                lines = [t.error_message.strip()]
            elif t.state == TaskState.PENDING:
                lines = [tr("tasks_output_queued")]
        self._live_shown = bool(live_text) and t.state not in _FINISHED
        self._live_last = live_text if self._live_shown else ""
        self._update_footer()
        self._console.setPlainText("\n".join(lines))
        sb = self._console.verticalScrollBar()
        sb.setValue(sb.maximum())
        self._update_counter(live_text != "")

    def _sync_output(self) -> None:
        """Vuelca solo lo nuevo. La barra de descarga («línea viva») se
        reescribe en su sitio en vez de añadir una línea por cada porcentaje."""
        t = self._task
        new, total, live = t.read_log(self._shown)
        if total < self._shown:
            self._reload_output()
            return
        live_text = _clean_line(live) if live else ""
        if not new and live_text == self._live_last:
            return
        sb = self._console.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 4
        doc = self._console.document()
        cur = QTextCursor(doc)
        cur.beginEditBlock()
        cur.movePosition(QTextCursor.End)
        if self._live_shown:
            # quitar el bloque de la línea viva anterior (y su separador)
            cur.movePosition(QTextCursor.StartOfBlock, QTextCursor.KeepAnchor)
            cur.removeSelectedText()
            cur.deletePreviousChar()
        chunk = [_clean_line(l) for l in new]
        if live_text:
            chunk.append(live_text)
        if chunk:
            cur.movePosition(QTextCursor.End)
            lead = "" if doc.characterCount() <= 1 else "\n"
            cur.insertText(lead + "\n".join(chunk))
        cur.endEditBlock()
        self._shown = total
        self._live_shown = bool(live_text)
        self._live_last = live_text
        if at_bottom:
            sb.setValue(sb.maximum())
        self._update_counter(bool(live_text))

    _live_last = ""

    def _update_counter(self, has_live: bool = False) -> None:
        n = self._shown + (1 if has_live else 0)
        self._log_title.setText(
            f"{tr('tasks_output')} ({tr('tasks_output_lines', n=n)})")
        has = self._console.document().characterCount() > 1
        self._copy_btn.setEnabled(has)
        self._save_btn.setEnabled(has)

    def _copy(self) -> None:
        cur = self._console.textCursor()
        text = (cur.selectedText().replace("\u2029", "\n") if cur.hasSelection()
                else self._console.toPlainText() + "\n")
        QGuiApplication.clipboard().setText(text)
        QToolTip.showText(QCursor.pos(), tr("tasks_copied"), self._copy_btn)

    def _save(self) -> None:
        safe = re.sub(r"[^\w.\-]+", "_", self._task.package.name).strip("_") or "task"
        default = str(Path.home() / f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}.log")
        path, _ = QFileDialog.getSaveFileName(
            self, tr("tasks_save_dialog_title"), default, "Log (*.log *.txt);;*")
        if not path:
            return
        try:
            Path(path).write_text(self._console.toPlainText() + "\n", encoding="utf-8")
        except OSError as e:
            QMessageBox.warning(self, tr("tasks_save_dialog_title"),
                                tr("tasks_save_failed", error=str(e)))


# ─────────────────────────────────────────────────────────────────────────────
# Página principal
# ─────────────────────────────────────────────────────────────────────────────

_LIST_WIDTH_RATIO = 0.8          # las tarjetas ocupan el 80% del ancho


class TasksPage(QWidget):
    """
    Gestor de tareas con el mismo patrón que Instaladas: barra de chips +
    acción principal arriba y tarjetas centradas al 80% del ancho, con la
    salida del proceso desplegable en línea. `show_header` se conserva por
    compatibilidad con incrustaciones.
    """

    active_count_changed = Signal(int)

    def __init__(self, task_manager: TaskManager, parent=None, show_header: bool = True):
        super().__init__(parent)
        self._tm = task_manager
        self._rows: dict[str, TaskRow] = {}
        # Tareas con salida nueva pendiente de pintar: se agrupan y se pintan
        # como mucho cada _UI_FLUSH_MS, sea cual sea la cadencia del proceso.
        self._dirty: set[str] = set()
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(_UI_FLUSH_MS)
        self._flush_timer.timeout.connect(self._flush_dirty)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 20)
        root.setSpacing(10)

        # ── barra local: chips + búsqueda + acción principal ────────────────
        bar = QWidget()
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(0, 0, 0, 0)
        bar_lay.setSpacing(10)

        self._chips = SegmentedControl([
            ("all",    tr("filter_all")),
            ("active", tr("tasks_filter_in_progress")),
            ("done",   tr("tasks_filter_completed")),
            ("failed", tr("tasks_filter_failed")),
        ])
        self._chips.changed.connect(lambda _k: self._apply_filter())
        bar_lay.addWidget(self._chips)

        self._search = QLineEdit()
        self._search.setObjectName("searchBar")
        self._search.setPlaceholderText(tr("tasks_search_placeholder"))
        self._search.setClearButtonEnabled(True)
        self._search.setMinimumWidth(180)
        self._search.setMaximumWidth(320)
        self._search.setFixedHeight(32)
        self._search.textChanged.connect(self._apply_filter)
        self._search.setVisible(False)       # la lupa del menú la muestra/oculta
        bar_lay.addWidget(self._search, stretch=1)
        bar_lay.addStretch(1)

        self._clear_btn = QPushButton(" " + tr("tasks_clear_finished"))
        _set_icon(self._clear_btn, "broom")
        self._clear_btn.setCursor(Qt.PointingHandCursor)
        self._clear_btn.setAutoDefault(False)
        self._clear_btn.setFixedHeight(32)
        self._clear_btn.setFont(scaled_font(self._clear_btn.font(), bold=True))
        self._clear_btn.clicked.connect(self._tm.clear_finished)
        bar_lay.addWidget(self._clear_btn)
        root.addWidget(bar)

        # ── lista de tarjetas centrada al 80% ───────────────────────────────
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self._list = QWidget()
        self._list_layout = QVBoxLayout(self._list)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(6)
        self._list_layout.addStretch(1)

        wrap = QWidget()
        wrap_lay = QHBoxLayout(wrap)
        wrap_lay.setContentsMargins(0, 0, 0, 0)
        wrap_lay.addStretch(1)
        wrap_lay.addWidget(self._list)
        wrap_lay.addStretch(1)
        self._scroll.setWidget(wrap)

        # Estado vacío: chibi + texto centrados en toda el área (horizontal
        # y verticalmente); la lista de tarjetas solo se ve si hay tareas.
        self._empty_lbl = ChibiPlaceholder(
            "yel-chibi-dreamer", self._dreamer_phrase(), size=280)
        self._body = QStackedWidget()
        self._body.addWidget(self._scroll)
        self._body.addWidget(self._empty_lbl)
        root.addWidget(self._body, stretch=1)
        if not show_header:
            self._scroll.setMinimumHeight(360)

        # ── temporizador de duración ─────────────────────────────────────────
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick_clock)

        # ── señales del TaskManager ──────────────────────────────────────────
        tm = task_manager
        tm.task_added.connect(self._on_task_added)
        tm.task_started.connect(self._on_task_changed)
        tm.task_updated.connect(self._on_task_updated)
        tm.task_completed.connect(self._on_task_finished)
        tm.task_cancelled.connect(self._on_task_finished)
        tm.task_removed.connect(self._on_task_removed)
        op_gate.changed.connect(self._refresh_pending_rows)

        for task in self._tm.all_tasks:        # más nuevas arriba
            self._add_row(task)
        self._apply_filter()
        self._refresh_counters()
        self._update_list_width()

    # ── ancho 80% ────────────────────────────────────────────────────────────
    def _update_list_width(self, page_width: int | None = None) -> None:
        w = self.width() if page_width is None else page_width
        if w > 0:
            self._list.setFixedWidth(max(int(w * _LIST_WIDTH_RATIO), 420))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._update_list_width(e.size().width())

    # ── ciclo de vida ────────────────────────────────────────────────────────
    def showEvent(self, e):
        super().showEvent(e)
        self._update_list_width()
        self._clock.start()
        for r in self._rows.values():
            r.resync()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._clock.stop()

    # ── tarjetas ─────────────────────────────────────────────────────────────
    def _add_row(self, task: Task) -> TaskRow:
        row = TaskRow(task)
        row.cancel_requested.connect(self._tm.cancel)
        row.retry_requested.connect(self._retry)
        row.fix_requested.connect(self._fix)
        row.dismiss_requested.connect(self._tm.remove_task)
        self._rows[task.id] = row
        self._list_layout.insertWidget(0, row)     # arriba; el stretch final empuja hacia arriba
        return row

    def select_task(self, task_id: str, show_output: bool = False) -> bool:
        """Localiza una tarea por ID y, opcionalmente, despliega su log."""
        row = self._rows.get(task_id)
        if row is None:
            return False
        if show_output:
            row.open_log()
        QTimer.singleShot(0, lambda r=row: self._scroll.ensureWidgetVisible(r))
        return True

    # ── búsqueda (la lupa del menú superior la muestra / oculta) ─────────────
    def show_search(self) -> None:
        self._search.setVisible(True)
        self._search.setFocus()
        self._search.selectAll()

    def hide_search(self) -> None:
        """Oculta el campo y quita el filtro de texto que tuviera."""
        self._search.setVisible(False)
        if self._search.text():
            self._search.clear()

    def toggle_search(self) -> None:
        if self._search.isVisible():
            self.hide_search()
        else:
            self.show_search()

    def focus_search(self) -> None:
        self.show_search()

    def changeEvent(self, e):
        if e.type() == QEvent.PaletteChange:
            _refresh_icons(self)
        super().changeEvent(e)

    def _visible(self, task: Task) -> bool:
        q = self._search.text().strip().lower()
        if q and q not in task.package.name.lower() and q not in task.package.id.lower():
            return False
        return {
            "all":    True,
            "active": task.state in _ACTIVE,
            "done":   task.state == TaskState.DONE,
            "failed": task.state == TaskState.FAILED,
        }.get(self._chips.current(), True)

    def _apply_filter(self, *_):
        shown = 0
        for r in self._rows.values():
            v = self._visible(r.task)
            r.setVisible(v)
            shown += v
        if shown:
            self._body.setCurrentWidget(self._scroll)
        else:
            if self._body.currentWidget() is not self._empty_lbl:
                # Yelena dice algo distinto cada vez que la lista queda vacía.
                self._empty_lbl.set_texts(self._dreamer_phrase())
            self._body.setCurrentWidget(self._empty_lbl)

    @staticmethod
    def _dreamer_phrase() -> str:
        """Frase aleatoria de Yelena (dormida) para 'no hay tareas'."""
        return tr(random.choice(_DREAMER_PHRASE_KEYS))

    def _tick_clock(self) -> None:
        for r in self._rows.values():
            if r.task.state in _ACTIVE:
                r.refresh_sub()

    # ── slots del TaskManager ────────────────────────────────────────────────
    @Slot(object)
    def _on_task_added(self, task: Task):
        self._add_row(task)
        self._apply_filter()
        self._refresh_counters()

    @Slot(str)
    def _on_task_changed(self, task_id: str):
        r = self._rows.get(task_id)
        if r:
            r.refresh()
        self._apply_filter()
        self._refresh_counters()

    @Slot(str, int, str)
    def _on_task_updated(self, task_id: str, _progress: int, _status: str):
        if not self.isVisible():
            return          # showEvent() resincroniza todo al volver a la página
        self._dirty.add(task_id)
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _flush_dirty(self) -> None:
        ids, self._dirty = self._dirty, set()
        for tid in ids:
            r = self._rows.get(tid)
            if r and r.task.state in _ACTIVE:
                r.on_progress()

    def _on_task_finished(self, *args):
        if args:
            self._dirty.discard(args[0])
        r = self._rows.get(args[0] if args else "")
        if r:
            r.on_finished()
        self._apply_filter()
        self._refresh_counters()

    @Slot(str)
    def _on_task_removed(self, task_id: str):
        self._dirty.discard(task_id)
        r = self._rows.pop(task_id, None)
        if r:
            self._list_layout.removeWidget(r)
            r.deleteLater()
        self._apply_filter()
        self._refresh_counters()

    # ── acciones / contadores ────────────────────────────────────────────────
    def _retry(self, task_id: str) -> None:
        if self._tm.retry(task_id) is not None:
            self._scroll.verticalScrollBar().setValue(0)

    def _fix(self, task_id: str) -> None:
        pkgs = self._tm.shlib_conflicts(task_id)
        task = self._tm.get(task_id)
        if not pkgs or task is None:
            return
        reply = QMessageBox.question(
            self, "Yelena Software",
            tr("tasks_fix_remove_confirm" if task.task_type == TaskType.REMOVE
               else "tasks_fix_confirm", name=task.package.name,
               pkgs="\n".join(f"- {p}" for p in pkgs)),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if reply == QMessageBox.Yes and self._tm.retry_with_conflicts(task_id):
            self._scroll.verticalScrollBar().setValue(0)

    def _refresh_pending_rows(self) -> None:
        for r in self._rows.values():
            if r.task.state == TaskState.PENDING:
                r.refresh_sub()

    def _refresh_counters(self) -> None:
        states = [r.task.state for r in self._rows.values()]
        active = sum(s in _ACTIVE for s in states)
        done = states.count(TaskState.DONE)
        failed = states.count(TaskState.FAILED)
        self._chips.set_label("all", f"{tr('filter_all')} ({len(states)})")
        self._chips.set_label("active", f"{tr('tasks_filter_in_progress')} ({active})")
        self._chips.set_label("done", f"{tr('tasks_filter_completed')} ({done})")
        self._chips.set_label("failed", f"{tr('tasks_filter_failed')} ({failed})")
        self._clear_btn.setEnabled(len(states) - active > 0)
        self.active_count_changed.emit(active)
