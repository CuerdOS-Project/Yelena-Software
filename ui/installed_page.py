# yl-soft — Installed Apps page

from __future__ import annotations
from typing import List

from PySide6.QtCore import (
    Qt, Signal, QThread, Slot, QTimer, QPropertyAnimation, QEasingCurve,
    QObject, QEvent, QSize,
)
from PySide6.QtGui import QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QScrollArea, QFrame, QStackedWidget,
    QGridLayout, QMessageBox, QGraphicsOpacityEffect, QComboBox, QLineEdit,
    QPushButton,
)

from core.i18n import tr
import core.settings as app_settings
from backend.models import Package, PackageSource, TaskType
from backend.task_manager import TaskManager
from backend.system_detect import show_xbps, show_flatpak, show_appimage
from .icon_widget import AppIconWidget
from .theme import scaled_font
from .chibi_widget import ChibiPlaceholder
from .native_widgets import (
    BadgeLabel, CardFrame, GhostRemoveButton, MultilineElideLabel,
    SegmentedControl, SlidingLoadingBar, animate_grid_reflow,
)

GRID_COLUMNS = 4          # valor por defecto / fallback antes del primer resize
GRID_COLUMN_CHOICES = (2, 3, 4, 6)  # cuadrícula adaptable: 2/3/4/6 columnas
GRID_TILE_MIN_WIDTH = 190  # ancho mínimo aproximado de una tarjeta (usado para decidir cuántas columnas caben)


def _is_dev_package(pkg: Package) -> bool:
    """Heurística para identificar paquetes de desarrollo/librerías."""
    n = pkg.name.lower()
    return (
        n.endswith(("-devel", "-dev", "-dbg", "-doc"))
        or n.startswith("lib")
        or "-devel-" in n
    )


def _pkg_key(pkg: Package) -> tuple:
    return (pkg.source.value, pkg.name)


def _pkg_fallback_icon(pkg: Package) -> str:
    return pkg.icon_fallback_name


def _child_is_button(widget, pos) -> bool:
    from PySide6.QtWidgets import QAbstractButton
    return isinstance(widget.childAt(pos), QAbstractButton)


# Installed Row

def _source_icon(pkg):
    from .pkg_icons import PkgTypeBadge
    return PkgTypeBadge.for_package(pkg, 26)


class _SmoothWheel(QObject):
    """Rueda de ratón con avance amplio y animado; el touchpad se deja intacto."""

    def __init__(self, scroll: QScrollArea, px_per_notch: int = 150):
        super().__init__(scroll)
        self._bar = scroll.verticalScrollBar()
        self._px = px_per_notch
        self._target = None
        self._anim = QPropertyAnimation(self._bar, b"value", self)
        self._anim.setDuration(170)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._reset)
        scroll.viewport().installEventFilter(self)

    def _reset(self):
        self._target = None

    def eventFilter(self, obj, event):
        if event.type() != QEvent.Wheel or event.modifiers() & Qt.ControlModifier:
            return False
        if not event.pixelDelta().isNull():
            return False
        dy = event.angleDelta().y()
        if not dy:
            return False
        base = self._target if self._target is not None else self._bar.value()
        target = max(self._bar.minimum(),
                     min(self._bar.maximum(), base - round(dy / 120 * self._px)))
        self._target = target
        self._anim.stop()
        self._anim.setStartValue(self._bar.value())
        self._anim.setEndValue(target)
        self._anim.start()
        event.accept()
        return True


class InstalledRow(CardFrame):
    open_detail      = Signal(object)
    remove_requested = Signal(object)

    def __init__(self, pkg: Package, parent=None):
        super().__init__(parent)
        self.pkg = pkg
        self.setObjectName("appCard")
        self.setMinimumHeight(56)
        self.setMaximumHeight(72)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)

        icon = AppIconWidget(
            pkg.name, icon_name=pkg.icon_name, icon_url=pkg.icon_url,
            size=36, radius=9, fallback_icon_name=_pkg_fallback_icon(pkg)
        )
        layout.addWidget(icon)

        info = QVBoxLayout()
        info.setSpacing(1)
        name_lbl = MultilineElideLabel(pkg.name, max_lines=1)
        name_lbl.setObjectName("cardAppName")
        info.addWidget(name_lbl)

        ver_lbl = QLabel(pkg.version or pkg.summary)
        ver_lbl.setObjectName("cardAppDesc")
        info.addWidget(ver_lbl)
        layout.addLayout(info, stretch=1)

        badge = _source_icon(pkg)
        layout.addWidget(badge)
        if pkg.is_32bit:
            layout.addWidget(BadgeLabel(
                tr("badge_32bit"), "architecture",
                tooltip=tr("warning_32bit"), show_icon=False,
            ))

        self._remove_btn = GhostRemoveButton(tr("remove"))
        self._remove_btn.clicked.connect(self._on_remove)
        layout.addWidget(self._remove_btn)

        self.setCursor(Qt.PointingHandCursor)

    def _on_remove(self):
        self._remove_btn.set_busy(tr("removing"))
        self.remove_requested.emit(self.pkg)

    def mousePressEvent(self, event):
        if _child_is_button(self, event.position().toPoint()):
            super().mousePressEvent(event)
            return
        super().mousePressEvent(event)
        self.open_detail.emit(self.pkg)


# Installed Tile (vista de cuadrícula)

class InstalledTile(CardFrame):
    """Tarjeta compacta usada en la vista de cuadrícula (4 columnas)."""

    open_detail      = Signal(object)
    remove_requested = Signal(object)

    def __init__(self, pkg: Package, parent=None):
        super().__init__(parent)
        self.pkg = pkg
        self.setObjectName("appTile")
        self.setMinimumHeight(150)
        self.setMaximumHeight(170)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 10)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignTop)

        top_row = QHBoxLayout()
        icon = AppIconWidget(
            pkg.name, icon_name=pkg.icon_name, icon_url=pkg.icon_url,
            size=40, radius=10, fallback_icon_name=_pkg_fallback_icon(pkg)
        )
        top_row.addWidget(icon)
        top_row.addStretch()

        badge = _source_icon(pkg)
        top_row.addWidget(badge, 0, Qt.AlignTop)
        if pkg.is_32bit:
            top_row.addWidget(BadgeLabel(
                tr("badge_32bit"), "architecture",
                tooltip=tr("warning_32bit"), show_icon=False,
            ), 0, Qt.AlignTop)

        layout.addLayout(top_row)

        # Una sola línea elidida: con wordWrap sin límite un nombre largo
        # se envolvía a 2-3 líneas y desbordaba la altura fija de la
        # tarjeta, cortándose contra la fila/tarjeta siguiente.
        name_lbl = MultilineElideLabel(pkg.name, max_lines=1)
        name_lbl.setObjectName("cardAppName")
        layout.addWidget(name_lbl)

        ver_lbl = QLabel(pkg.version or pkg.summary)
        ver_lbl.setObjectName("cardAppDesc")
        layout.addWidget(ver_lbl)

        layout.addStretch()

        self._remove_btn = GhostRemoveButton(tr("remove"))
        self._remove_btn.clicked.connect(self._on_remove)
        layout.addWidget(self._remove_btn, alignment=Qt.AlignRight)

        self.setCursor(Qt.PointingHandCursor)

    def _on_remove(self):
        self._remove_btn.set_busy(tr("removing"))
        self.remove_requested.emit(self.pkg)

    def mousePressEvent(self, event):
        if _child_is_button(self, event.position().toPoint()):
            super().mousePressEvent(event)
            return
        super().mousePressEvent(event)
        self.open_detail.emit(self.pkg)


# Loader — emite paquetes por fuente a medida que cada backend responde

class InstalledLoader(QThread):
    # Emite cada vez que un backend termina: (source_key, packages)
    source_ready = Signal(str, list)
    # Emite cuando todos los backends terminaron
    all_done     = Signal()

    def run(self):
        import core.settings as app_settings

        sources = []
        if show_flatpak() and app_settings.get_bool("show_flatpak"):
            sources.append(("flatpak", self._load_flatpak))
        if show_xbps() and app_settings.get_bool("show_xbps"):
            sources.append(("xbps", self._load_xbps))
        if show_appimage():
            sources.append(("appimage", self._load_appimage))

        for key, fn in sources:
            try:
                pkgs = fn()
            except Exception:
                pkgs = []
            self.source_ready.emit(key, pkgs)

        self.all_done.emit()

    def _load_flatpak(self) -> list:
        from backend import flatpak_backend
        return flatpak_backend.list_installed()

    def _load_xbps(self) -> list:
        from engine.package_engine import get_inventory_backend
        backend = get_inventory_backend()
        if backend.xbps_available():
            return backend.list_installed()
        return []

    def _load_appimage(self) -> list:
        from backend import appimage_backend
        if appimage_backend.is_available():
            return appimage_backend.list_installed()
        return []


class _FilterLoading(QWidget):
    """Animated 'searching…' placeholder shown briefly while the installed
    list is being filtered."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)

        self._lbl = QLabel(tr("loading"))
        self._lbl.setObjectName("loadingTitle")
        self._lbl.setAlignment(Qt.AlignCenter)
        self._lbl.setToolTip(tr("installed_filtering_tooltip"))
        lay.addWidget(self._lbl)

        self._dot = 0
        self._timer = QTimer(self)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        dots = "." * (self._dot % 4)
        self._lbl.setText(tr("loading") + dots)
        self._dot += 1

    def showEvent(self, event):
        super().showEvent(event)
        self._dot = 0
        self._lbl.setText(tr("loading"))
        self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()


# Installed Page

class InstalledPage(QWidget):
    app_selected = Signal(object)

    def __init__(self, task_manager: TaskManager, parent=None):
        super().__init__(parent)
        self._tm = task_manager
        self._all_pkgs: List[Package] = []
        self._pending_sources: set[str] = set()
        # Las fuentes pueden terminar antes que la cola visual de tarjetas.
        # Se mantiene separado para no mostrar un progreso obsoleto después
        # de que el backend ya terminó.
        self._sources_done = False
        self._current_source = "all"
        self._search_query   = ""
        self._loader: InstalledLoader | None = None
        self._reload_pending = False

        # key -> InstalledRow / InstalledTile, persistent across filters and
        self._row_widgets: dict[tuple, "InstalledRow"] = {}
        self._tile_widgets: dict[tuple, "InstalledTile"] = {}
        self._pkgs_by_source: dict[str, list] = {}

        # Vista única en filas (estilo GNOME Software): ya no se ofrece
        # cuadrícula. El código de InstalledTile/_grid_* queda sin usar
        # pero se conserva por si se necesita reactivar más adelante.
        self._view_mode = "list"

        # Lista VIRTUALIZADA: _row_widgets solo contiene las filas que están
        # en pantalla (+ colchón); el resto de paquetes no tiene widgets.
        self._visible_pkgs: List[Package] = []
        self._index_of: dict[tuple, int] = {}
        self._row_h = 64
        self._row_measured = False
        self._removing: set[tuple] = set()
        self._apply_pending = False

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self._apply_filter)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 20)
        root.setSpacing(0)   # separaciones explícitas más abajo

        # Controles ocultos que el menú superior manipula; no se muestran
        # junto al campo de búsqueda.
        left = QWidget()
        left.setObjectName("installedToolbarLeft")
        left_lay = QHBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(8)

        self._source_combo = QComboBox()
        self._source_combo.setObjectName("installedSourceCombo")
        self._source_modes = ["all"]
        self._source_combo.addItem(tr("filter_all"), "all")
        if show_flatpak():
            self._source_combo.addItem(tr("filter_flatpak"), "flatpak")
            self._source_modes.append("flatpak")
        if show_xbps():
            self._source_combo.addItem(tr("filter_xbps"), "xbps")
            self._source_modes.append("xbps")
        if show_appimage():
            self._source_combo.addItem(tr("filter_appimage"), "appimage")
            self._source_modes.append("appimage")
        self._source_combo.currentIndexChanged.connect(self._on_source_combo_changed)
        left_lay.addWidget(self._source_combo)

        right = QWidget()
        right.setObjectName("installedToolbarRight")
        right_lay = QHBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(8)

        self._toolbar_left = left
        self._toolbar_right = right
        # El combo queda como modelo oculto (lo siguen usando el menú de
        # opciones y el filtrado); la UI visible es la barra local de abajo.
        left.setVisible(False)
        right.setVisible(False)

        # Barra local: búsqueda fija + filtros por fuente + acción principal.
        bar = QWidget()
        bar.setObjectName("installedFilterBar")
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(0, 0, 0, 0)
        bar_lay.setSpacing(10)

        self._local_search = QLineEdit()
        self._local_search.setObjectName("searchBar")
        self._local_search.setPlaceholderText(tr("search_placeholder"))
        self._local_search.setClearButtonEnabled(True)
        self._local_search.setMinimumWidth(200)
        self._local_search.setMaximumWidth(320)
        self._local_search.setFixedHeight(32)
        self._local_search.textChanged.connect(self._on_search_changed)
        bar_lay.addWidget(self._local_search, stretch=1)
        # Oculta por defecto: la lupa de la cabecera la muestra/oculta.
        self._local_search.setVisible(False)
        esc = QShortcut(QKeySequence(Qt.Key_Escape), self._local_search)
        esc.setContext(Qt.WidgetShortcut)
        esc.activated.connect(self.hide_search)

        source_labels = {"all": tr("filter_all"), "flatpak": tr("filter_flatpak"),
                         "xbps": tr("filter_xbps"), "appimage": tr("filter_appimage")}
        self._source_names = source_labels
        self._source_bar = bar
        self._source_seg = SegmentedControl(
            [(k, source_labels[k], None if k == "all" else k)
             for k in self._source_modes])
        self._source_seg.changed.connect(self._filter_source)
        # Con una sola fuente solo habría "Todo": se oculta (ver
        # _update_source_compact, que también alterna con el desplegable).
        self._source_seg.setVisible(len(self._source_modes) > 1)
        bar_lay.addWidget(self._source_seg)

        # Modo Phosh (menú compacto): en vez de segmentos, un desplegable.
        from .pkg_icons import source_key_icon
        self._source_dd = QComboBox()
        self._source_dd.setObjectName("installedSourceDropdown")
        for k in self._source_modes:
            self._source_dd.addItem(source_key_icon(k, 18), source_labels[k], k)
        self._source_dd.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self._source_dd.currentIndexChanged.connect(
            lambda i: self._filter_source(self._source_modes[i])
            if 0 <= i < len(self._source_modes) else None)
        self._source_dd.setVisible(False)
        bar_lay.addWidget(self._source_dd)
        self._source_counts: dict = {}

        bar_lay.addStretch(1)

        if show_appimage():
            add_ai_btn = QPushButton(tr("add_appimage_btn"))
            add_ai_btn.setCursor(Qt.PointingHandCursor)
            add_ai_btn.setFixedHeight(32)
            icon = QIcon.fromTheme("list-add-symbolic", QIcon.fromTheme("list-add"))
            if not icon.isNull():
                add_ai_btn.setIcon(icon)
            else:
                from .native_widgets import symbolic_icon
                add_ai_btn.setIcon(symbolic_icon(
                    "plus", color=add_ai_btn.palette().color(QPalette.ButtonText), size=16))
                add_ai_btn.setText(" " + tr("add_appimage_btn"))
            add_ai_btn.setFont(scaled_font(add_ai_btn.font(), bold=True))
            add_ai_btn.clicked.connect(self._on_add_appimage)
            bar_lay.addWidget(add_ai_btn)
        root.addWidget(bar)

        # Barra de carga (la misma de búsqueda) con fundido. Ocupa parte del
        # hueco entre filtros y lista, así que no desplaza nada al aparecer.
        root.addSpacing(4)
        self._loading_bar = SlidingLoadingBar(self, fade=True)
        root.addWidget(self._loading_bar)
        root.addSpacing(3)

        # Vista de lista
        list_scroll = QScrollArea()
        list_scroll.setWidgetResizable(True)
        list_scroll.setFrameShape(QFrame.NoFrame)

        self._list = QWidget()   # sin layout: filas colocadas a mano
        # Las tarjetas ocupan el 60% del ancho disponible, centradas
        # horizontalmente (antes iban de borde a borde). self._list
        # recibe un ancho fijo recalculado en resizeEvent; los stretch
        # de los lados hacen el centrado (ver _update_list_width).
        list_wrap = QWidget()
        list_wrap_layout = QHBoxLayout(list_wrap)
        list_wrap_layout.setContentsMargins(0, 0, 0, 0)
        list_wrap_layout.addStretch(1)
        list_wrap_layout.addWidget(self._list, 0, Qt.AlignTop)
        list_wrap_layout.addStretch(1)
        list_scroll.setWidget(list_wrap)
        self._list_scroll = list_scroll
        self._list_wheel = _SmoothWheel(list_scroll)
        list_scroll.verticalScrollBar().valueChanged.connect(self._sync_rows)

        # Vista de cuadrícula (4 columnas)
        grid_scroll = QScrollArea()
        grid_scroll.setWidgetResizable(True)
        grid_scroll.setFrameShape(QFrame.NoFrame)

        self._grid_container = QWidget()
        self._grid_layout = QGridLayout(self._grid_container)
        self._grid_layout.setContentsMargins(0, 0, 0, 0)
        self._grid_layout.setSpacing(10)
        self._grid_columns = GRID_COLUMNS
        for c in range(self._grid_columns):
            self._grid_layout.setColumnStretch(c, 1)

        # El grid por sí solo se estira para llenar el alto del scroll area,
        # lo que centra verticalmente las tarjetas cuando hay pocas. Lo
        # envolvemos en un contenedor con un "stretch" al final para que
        # las tarjetas queden ancladas arriba y el espacio sobrante quede
        # abajo, sin perder el estiramiento horizontal de las columnas.
        grid_wrap = QWidget()
        grid_wrap_layout = QVBoxLayout(grid_wrap)
        grid_wrap_layout.setContentsMargins(0, 0, 0, 0)
        grid_wrap_layout.setSpacing(0)
        grid_wrap_layout.addWidget(self._grid_container)
        grid_wrap_layout.addStretch(1)
        grid_scroll.setWidget(grid_wrap)
        self._grid_scroll = grid_scroll
        self._grid_wheel = _SmoothWheel(grid_scroll)

        self._view_stack = QStackedWidget()
        self._view_stack.addWidget(list_scroll)   # index 0
        self._view_stack.addWidget(grid_scroll)   # index 1 (sin usar)
        self._view_stack.setCurrentIndex(0)

        self._filter_loading = _FilterLoading()

        # Estado vacío: se muestra cuando el filtro/fuente/búsqueda actual
        # no tiene ningún resultado, en vez de dejar la lista en blanco
        # sin explicación (p.ej. filtrar por "XBPS" cuando no hay ningún
        # paquete XBPS instalado).
        self._empty_state = ChibiPlaceholder(
            "yel-chibi-plans", tr("installed_empty"), size=300)

        self._content_stack = QStackedWidget()
        self._content_stack.addWidget(self._view_stack)     # idx 0
        self._content_stack.addWidget(self._filter_loading) # idx 1
        self._content_stack.addWidget(self._empty_state)    # idx 2
        root.addWidget(self._content_stack)

        self._start_loader(use_cache_first=True)
        self._tm.task_completed.connect(self._on_task_completed)
        self._update_list_width()

    def _load_from_cache(self):
        """Muestra instantáneamente el último listado conocido (guardado en
        disco la sesión anterior) mientras el escaneo real corre atrás."""
        from backend import installed_cache
        cached = installed_cache.load_cache()
        if not cached:
            return False
        self._pkgs_by_source = cached
        self._all_pkgs = [p for plist in cached.values() for p in plist]
        if not self._reconcile_rows():
            self._apply_filter()
        return True

    def _start_loader(self, use_cache_first: bool = False):
        # Varias operaciones terminadas seguidas no deben lanzar escaneos
        # XBPS/Flatpak concurrentes que luego sobrescriban la vista.
        if self._loader is not None and self._loader.isRunning():
            self._reload_pending = True
            return
        if use_cache_first:
            self._load_from_cache()

        self._loading_bar.start()
        self._pending_sources = set()
        self._sources_done = False
        import core.settings as app_settings
        if show_flatpak() and app_settings.get_bool("show_flatpak"):
            self._pending_sources.add("flatpak")
        if show_xbps()    and app_settings.get_bool("show_xbps"):
            self._pending_sources.add("xbps")
        if show_appimage():
            self._pending_sources.add("appimage")

        loader = InstalledLoader(self)
        self._loader = loader
        loader.source_ready.connect(self._on_source_ready)
        loader.all_done.connect(self._on_all_done)
        loader.finished.connect(self._on_loader_finished)
        loader.start()

    @Slot()
    def _on_loader_finished(self):
        if self._reload_pending:
            self._reload_pending = False
            QTimer.singleShot(150, self._start_loader)

    @Slot(str, list)
    def _on_source_ready(self, source_key: str, pkgs: list):
        """Agrega paquetes de un backend y actualiza la lista sin recrear
        las filas ya existentes (solo añade/quita lo que cambió)."""
        self._pending_sources.discard(source_key)

        try:
            from backend.blacklist import filter_packages
            pkgs = filter_packages(pkgs)
        except Exception:
            pass

        self._pkgs_by_source[source_key] = pkgs
        self._all_pkgs = [p for plist in self._pkgs_by_source.values() for p in plist]
        if not self._reconcile_rows():
            self._apply_filter()

    @Slot()
    def _on_all_done(self):
        self._sources_done = True
        # Con una recarga pendiente la barra sigue: no parpadea entre ambas.
        if not self._reload_pending:
            self._loading_bar.stop()
        try:
            from backend import installed_cache
            installed_cache.save_cache(self._pkgs_by_source)
        except Exception:
            pass

    @Slot(str, bool, str)
    def _on_task_completed(self, task_id: str, success: bool, _msg: str):
        task = self._tm._tasks.get(task_id)
        if task and task.task_type == TaskType.REMOVE:
            self._removing.clear()
            if not success:
                self._reset_live_rows()   # restaura el botón "Quitar"
        if task and task.task_type in (TaskType.REMOVE, TaskType.INSTALL) and success:
            # Invalidar la caché de búsquedas: una instalación/desinstalación
            # puede cambiar el tamaño (installed_size cambia tras instalar)
            # o el estado "instalado" que se muestra en los resultados.
            try:
                from core import search_cache
                search_cache.invalidate()
            except Exception:
                pass
            self._start_loader()

    def get_toolbar_widgets(self) -> tuple[QWidget, QWidget]:
        """Compatibilidad: devuelve los contenedores ocultos de filtros/acciones."""
        return self._toolbar_left, self._toolbar_right

    def _on_add_appimage(self):
        from .appimage_wizard import run_appimage_install_wizard
        run_appimage_install_wizard(self, self._tm)

    def _on_source_combo_changed(self, index: int):
        if index < 0 or index >= len(self._source_modes):
            return
        self._filter_source(self._source_modes[index])

    def _filter_source(self, key: str):
        self._current_source = key
        if key in self._source_modes:
            idx = self._source_modes.index(key)
            if self._source_combo.currentIndex() != idx:
                self._source_combo.blockSignals(True)
                self._source_combo.setCurrentIndex(idx)
                self._source_combo.blockSignals(False)
        if hasattr(self, "_source_seg"):
            self._source_seg.set_current(key)
        dd = getattr(self, "_source_dd", None)
        if dd is not None and key in self._source_modes:
            dd.blockSignals(True)
            dd.setCurrentIndex(self._source_modes.index(key))
            dd.blockSignals(False)
        self._apply_filter()

    def _on_search_changed(self, text: str):
        self._search_query = text.strip().lower()
        self._show_filtering()

    def _show_filtering(self):
        """Reinicia el debounce del filtro (sin pantalla de carga: filtrar
        ya no recrea widgets)."""
        self._filter_timer.start()

    def _apply_filter(self):
        """Refresca la vista según filtro/búsqueda. Llamadas repetidas se
        agrupan en una sola; ya no se recrean widgets, así que es instantáneo."""
        if self._apply_pending:
            return
        self._apply_pending = True
        QTimer.singleShot(0, self._run_apply)

    def _run_apply(self):
        self._apply_pending = False
        self._do_apply_filter()

    def _filtered(self) -> List[Package]:
        pkgs = self._all_pkgs
        if self._current_source == "flatpak":
            pkgs = [p for p in pkgs if p.source == PackageSource.FLATPAK]
        elif self._current_source == "xbps":
            pkgs = [p for p in pkgs if p.source.value == "xbps"]
        elif self._current_source == "appimage":
            pkgs = [p for p in pkgs if p.source == PackageSource.APPIMAGE]
        if not app_settings.get_bool("show_dev_packages"):
            pkgs = [p for p in pkgs if not _is_dev_package(p)]
        if self._search_query:
            q = self._search_query
            pkgs = [
                p for p in pkgs
                if q in p.name.lower() or q in (p.summary or "").lower()
            ]
        return pkgs

    def _set_view_mode(self, mode: str) -> None:
        if mode not in ("list", "grid") or mode == self._view_mode:
            # Aunque no cambie, mantenemos los botones sincronizados
            self._view_list_btn.setChecked(self._view_mode == "list")
            self._view_grid_btn.setChecked(self._view_mode == "grid")
            return
        self._view_mode = mode
        self._view_list_btn.setChecked(mode == "list")
        self._view_grid_btn.setChecked(mode == "grid")
        self._view_stack.setCurrentIndex(1 if mode == "grid" else 0)

        # Guardar la preferencia para la próxima vez que se abra el programa
        app_settings.set_value("installed_view", mode)
        app_settings.save()

        self._show_filtering()

    def _update_summary(self, _pkgs: List[Package] = None) -> None:
        """Contadores dentro del propio selector de fuente:
        Todo (N) · XBPS (n) · Flatpak (n) · AppImage (n). Respetan la
        búsqueda y el ajuste de paquetes de desarrollo, pero no el filtro
        de fuente (si no, las demás fuentes siempre mostrarían 0)."""
        pkgs = self._all_pkgs
        if not app_settings.get_bool("show_dev_packages"):
            pkgs = [p for p in pkgs if not _is_dev_package(p)]
        if self._search_query:
            q = self._search_query
            pkgs = [p for p in pkgs
                    if q in p.name.lower() or q in (p.summary or "").lower()]
        counts = {
            "all": len(pkgs),
            "flatpak": sum(1 for p in pkgs if p.source == PackageSource.FLATPAK),
            "xbps": sum(1 for p in pkgs if p.source.value == "xbps"),
            "appimage": sum(1 for p in pkgs if p.source == PackageSource.APPIMAGE),
        }
        for key in self._source_modes:
            self._source_seg.set_label(
                key, f"{self._source_names[key]} ({counts[key]})", counts[key])
        self._source_counts = counts
        self._update_source_compact()

    def _update_source_compact(self) -> None:
        """Filtros de fuente según espacio y modo.

        Normal: segmentos con icono + texto (+ contador). Sin sitio: icono +
        solo contador. Modo Phosh: un desplegable, que también se reduce a
        icono + contador cuando falta espacio."""
        seg = getattr(self, "_source_seg", None)
        dd = getattr(self, "_source_dd", None)
        bar = getattr(self, "_source_bar", None)
        if seg is None or dd is None or bar is None:
            return
        multi = len(self._source_modes) > 1
        phosh = app_settings.get_bool("nav_menu")
        seg.setVisible(multi and not phosh)
        dd.setVisible(multi and phosh)
        if not multi:
            return
        lay = bar.layout()
        used, n = 0, 0
        for i in range(lay.count()):
            w = lay.itemAt(i).widget()
            if w is None or w is seg or w is dd or not w.isVisibleTo(bar):
                continue
            used += w.minimumWidth() if w is self._local_search else w.sizeHint().width()
            n += 1
        m = lay.contentsMargins()
        avail = bar.width() - m.left() - m.right() - used - lay.spacing() * (n + 1)

        counts = getattr(self, "_source_counts", {})
        full = {k: (f"{self._source_names[k]} ({counts[k]})" if k in counts
                    else self._source_names[k]) for k in self._source_modes}
        if phosh:
            fm = dd.fontMetrics()
            full_w = max(fm.horizontalAdvance(t) for t in full.values()) + 18 + 44
            compact = full_w > avail
            for i, k in enumerate(self._source_modes):
                short = str(counts[k]) if (compact and k in counts) else full[k]
                dd.setItemText(i, short)
                dd.setItemData(i, full[k], Qt.ToolTipRole)
            dd.setIconSize(QSize(20, 20) if compact else QSize(16, 16))
        else:
            seg.set_compact(seg.full_width() > avail)

    def showEvent(self, event):
        super().showEvent(event)
        self._update_source_compact()

    def show_search(self) -> None:
        self._local_search.setVisible(True)
        self._local_search.setFocus()
        self._local_search.selectAll()

    def hide_search(self) -> None:
        """Oculta el campo y quita el filtro de texto que tuviera."""
        self._local_search.setVisible(False)
        if self._local_search.text():
            self._local_search.clear()   # dispara _on_search_changed("")

    def toggle_search(self) -> None:
        if self._local_search.isVisible():
            self.hide_search()
        else:
            self.show_search()

    def focus_search(self) -> None:
        self.show_search()

    def _do_apply_filter(self):
        visible_pkgs = []
        seen = set()
        for p in self._filtered():
            k = _pkg_key(p)
            if k not in seen:
                seen.add(k)
                visible_pkgs.append(p)
        visible_keys = seen
        self._update_summary(visible_pkgs)

        self._visible_pkgs = visible_pkgs
        self._index_of = {_pkg_key(p): i for i, p in enumerate(visible_pkgs)}
        if self._view_mode == "grid":
            self._layout_grid(visible_pkgs, visible_keys)
        else:
            self._apply_list_geometry()

        if not visible_pkgs:
            self._empty_state.set_texts(self._empty_state_text())
            self._content_stack.setCurrentWidget(self._empty_state)
        else:
            self._content_stack.setCurrentWidget(self._view_stack)

    def _empty_state_text(self) -> str:
        """Mensaje de estado vacío según el filtro/búsqueda actuales:
        distingue entre 'no hay nada instalado en absoluto' y 'no hay
        nada instalado que coincida con este filtro/búsqueda'."""
        if self._search_query:
            return tr("installed_empty_search", q=self._search_query)
        if self._current_source != "all":
            source_labels = {
                "flatpak":  tr("filter_flatpak"),
                "xbps":     tr("filter_xbps"),
                "appimage": tr("filter_appimage"),
            }
            source = source_labels.get(self._current_source, self._current_source)
            return tr("installed_empty_filtered", source=source)
        return tr("installed_empty")

    def _compute_grid_columns(self) -> int:
        """Calcula cuántas columnas caben en el ancho disponible del área
        de scroll de la cuadrícula, eligiendo entre 2/3/4/6 (la opción más
        grande que aún deja cada tarjeta con al menos GRID_TILE_MIN_WIDTH
        de ancho)."""
        viewport = getattr(self, "_grid_scroll", None)
        width = viewport.viewport().width() if viewport is not None else self.width()
        if width <= 0:
            width = self.width()
        spacing = self._grid_layout.spacing() if self._grid_layout is not None else 10

        best = GRID_COLUMN_CHOICES[0]
        for cols in GRID_COLUMN_CHOICES:
            total_spacing = spacing * (cols - 1)
            tile_width = (width - total_spacing) / cols
            if tile_width >= GRID_TILE_MIN_WIDTH:
                best = cols
            else:
                break
        return best

    def _update_grid_columns(self) -> bool:
        """Recalcula el número de columnas según el ancho actual. Devuelve
        True si cambió (y por lo tanto conviene re-layoutear la cuadrícula)."""
        new_cols = self._compute_grid_columns()
        if new_cols == self._grid_columns:
            return False

        old_cols = self._grid_columns
        self._grid_columns = new_cols

        # Quitar el stretch de las columnas que sobran / añadir a las nuevas
        if new_cols < old_cols:
            for c in range(new_cols, old_cols):
                self._grid_layout.setColumnStretch(c, 0)
        for c in range(new_cols):
            self._grid_layout.setColumnStretch(c, 1)
        return True

    def _layout_grid(self, visible_pkgs: List[Package], visible_keys: set) -> None:
        """Recoloca las tarjetas visibles en la cuadrícula, con un número
        de columnas (2/3/4/6) que se adapta al ancho disponible.
        Las tarjetas no visibles se ocultan y se quitan del layout para que
        no dejen huecos."""
        cols_changed = self._update_grid_columns()
        self._grid_container.setUpdatesEnabled(False)

        # Sacar todas las tarjetas del grid layout (no las destruye)
        for key, tile in self._tile_widgets.items():
            self._grid_layout.removeWidget(tile)
            tile.setVisible(key in visible_keys)

        for idx, pkg in enumerate(visible_pkgs):
            key = _pkg_key(pkg)
            tile = self._tile_widgets.get(key) or self._make_tile(pkg)
            row, col = divmod(idx, self._grid_columns)
            self._grid_layout.addWidget(tile, row, col)

        self._grid_container.setUpdatesEnabled(True)
        if cols_changed:
            animate_grid_reflow(self._grid_container)

    def _confirm_and_remove(self, pkg: Package, widget) -> None:
        if app_settings.get_bool("confirm_before_remove"):
            reply = QMessageBox.warning(
                self,
                tr("remove"),
                tr("confirm_remove_message", name=pkg.name),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                # Restaurar el botón de la fila/tarjeta, ya que se había
                # deshabilitado de forma optimista al pulsar "Quitar"
                try:
                    widget._remove_btn.setEnabled(True)
                    widget._remove_btn.setText(tr("remove"))
                except Exception:
                    pass
                return
        self._removing.add(_pkg_key(pkg))
        self._tm.submit(pkg, TaskType.REMOVE)

    def _reconcile_rows(self):
        """Ya no se crean widgets por paquete (lista virtualizada). Solo se
        descartan tarjetas de cuadrícula obsoletas. Devuelve False para que
        el llamador refresque el filtro."""
        current_keys = {_pkg_key(p) for p in self._all_pkgs}
        for key in list(self._tile_widgets.keys()):
            if key not in current_keys:
                tile = self._tile_widgets.pop(key)
                self._grid_layout.removeWidget(tile)
                tile.deleteLater()
        return False

    def _make_row(self, pkg: Package) -> "InstalledRow":
        row = InstalledRow(pkg)
        row.open_detail.connect(self.app_selected)
        row.remove_requested.connect(
            lambda p, w=row: self._confirm_and_remove(p, w)
        )
        if _pkg_key(pkg) in self._removing:
            row._remove_btn.set_busy(tr("removing"))
        return row

    def _make_tile(self, pkg: Package) -> "InstalledTile":
        tile = InstalledTile(pkg)
        tile.open_detail.connect(self.app_selected)
        tile.remove_requested.connect(
            lambda p, w=tile: self._confirm_and_remove(p, w)
        )
        self._tile_widgets[_pkg_key(pkg)] = tile
        return tile

    def _apply_list_geometry(self) -> None:
        pitch = self._row_h + 4
        n = len(self._visible_pkgs)
        h = n * pitch - 4 if n else 0
        if self._list.height() != h or self._list.minimumHeight() != h:
            self._list.setFixedHeight(h)
        w = self._list.width()
        for key, row in self._row_widgets.items():
            i = self._index_of.get(key)
            if i is None:
                continue
            row.setFixedSize(w, self._row_h)
            row.move(0, i * pitch)
        self._sync_rows()

    def _sync_rows(self, *_args) -> None:
        """Crea/destruye filas según lo que se ve en pantalla."""
        pkgs = self._visible_pkgs
        live = self._row_widgets
        n = len(pkgs)
        pitch = self._row_h + 4
        top = self._list_scroll.verticalScrollBar().value()
        vh = self._list_scroll.viewport().height()
        first = max(0, top // pitch - 10)
        last = min(n, (top + vh) // pitch + 11)
        keep_first = max(0, first - 20)
        keep_last = min(n, last + 20)
        keep = {_pkg_key(pkgs[i]) for i in range(keep_first, keep_last)}
        for key in [k for k in live if k not in keep]:
            row = live.pop(key)
            row.hide()
            row.deleteLater()
        w = self._list.width()
        for i in range(first, last):
            pkg = pkgs[i]
            key = _pkg_key(pkg)
            if key in live:
                continue
            try:
                row = self._make_row(pkg)
            except Exception:
                import traceback
                traceback.print_exc()
                continue
            row.setParent(self._list)
            if not self._row_measured:
                self._row_measured = True
                h = max(56, min(72, row.sizeHint().height()))
                if h != self._row_h:
                    self._row_h = h
                    pitch = h + 4
                    QTimer.singleShot(0, self._apply_list_geometry)
            row.setFixedSize(w, self._row_h)
            row.move(0, i * pitch)
            row.show()
            live[key] = row

    def _reset_live_rows(self) -> None:
        # Se vacía el dict ANTES de tocar los widgets: hide()/deleteLater()
        # pueden disparar señales que re-entran en _sync_rows y modifican
        # _row_widgets durante la iteración (RuntimeError).
        rows = list(self._row_widgets.values())
        self._row_widgets.clear()
        for row in rows:
            row.hide()
            row.deleteLater()
        self._sync_rows()

    def showEvent(self, event):
        """Al volver a esta página, Qt a veces deja el grid/lista con un
        layout desactualizado si algo se agregó mientras estaba oculta
        (por ejemplo una fuente lenta que terminó de cargar en segundo
        plano). Forzamos un re-layout completo al reaparecer, salvo que
        todavía se estén creando tarjetas (ahí ya se revela solo al
        terminar, ver _process_create_queue)."""
        super().showEvent(event)
        self._update_list_width()
        self._apply_filter()

    def _update_list_width(self, page_width: int | None = None) -> None:
        """Fija el ancho de las tarjetas de la vista de lista al 60% del
        ancho disponible; los stretch a los lados (ver list_wrap) hacen
        que queden centradas horizontalmente."""
        if page_width is None:
            page_width = self.width()
        if page_width <= 0:
            return
        self._list.setFixedWidth(max(int(page_width * 0.6), GRID_TILE_MIN_WIDTH))
        self._apply_list_geometry()
        QTimer.singleShot(0, self._sync_rows)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        m = 12 if event.size().width() < 500 else 20
        self.layout().setContentsMargins(m, 16, m, 20)
        self._update_list_width(event.size().width())
        self._update_source_compact()

        # Solo relayoutear la cuadrícula si el ancho actual implicaría un
        # número de columnas distinto (2/3/4/6) al que está usando ahora;
        # evita recalcular en cada píxel mientras se arrastra el borde de
        # la ventana. Debounced con un QTimer para no trabar el redimensionado.
        if self._view_mode == "grid" and self._compute_grid_columns() != self._grid_columns:
            if not hasattr(self, "_grid_resize_timer"):
                self._grid_resize_timer = QTimer(self)
                self._grid_resize_timer.setSingleShot(True)
                self._grid_resize_timer.setInterval(120)
                self._grid_resize_timer.timeout.connect(self._relayout_grid_on_resize)
            self._grid_resize_timer.start()

    def _relayout_grid_on_resize(self):
        if self._view_mode != "grid":
            return
        visible_pkgs = self._filtered()
        visible_keys = {_pkg_key(p) for p in visible_pkgs}
        self._layout_grid(visible_pkgs, visible_keys)
        self._fade_in_grid()

    def _fade_in_grid(self):
        """Transición ligera (fade) al recolocar la cuadrícula tras un
        cambio de columnas, para que el reacomodo no se sienta abrupto.
        Es puramente cosmética: si algo falla, se ignora sin más."""
        try:
            effect = self._grid_container.graphicsEffect()
            if not isinstance(effect, QGraphicsOpacityEffect):
                effect = QGraphicsOpacityEffect(self._grid_container)
                self._grid_container.setGraphicsEffect(effect)

            anim = getattr(self, "_grid_fade_anim", None)
            if anim is not None and anim.state() == QPropertyAnimation.Running:
                anim.stop()

            effect.setOpacity(0.35)
            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(160)
            anim.setStartValue(0.35)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            self._grid_fade_anim = anim
            anim.start()
        except Exception:
            pass
