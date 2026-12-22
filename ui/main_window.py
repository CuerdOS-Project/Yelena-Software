# yl-soft — Main Window

from __future__ import annotations


from PySide6.QtCore import (
    Qt, Signal, Slot, QTimer, QSize, QPoint, QEvent,
    QPropertyAnimation, QEasingCurve, QParallelAnimationGroup,
)
from PySide6.QtGui import (
    QKeySequence, QShortcut, QIcon, QActionGroup, QPainter, QPalette,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QLabel, QStackedWidget, QLineEdit,
    QFrame, QApplication, QButtonGroup, QPushButton, QGridLayout,
    QMenu, QMessageBox, QBoxLayout, QSizePolicy,
)

from backend.task_manager import TaskManager
from backend.models import Package, PackageSource, TaskType

from .home_page import HomePage, CATEGORIES, CATEGORY_ICONS_SVG
from .native_widgets import (
    NavButton, StatusDot, CountBadge, STATUS_COLORS, symbolic_icon,
    slide_visible, fade_in,
)
from .theme import semantic_color

from core.i18n import tr, tr_category
from core.svg_icons import svg_icon
import core.settings as app_settings
import core.layout as nav_layout
from backend.update_status import update_status


# Page indices
PAGE_EXPLORE   = 0
PAGE_SEARCH    = 1
PAGE_INSTALLED = 2
PAGE_UPDATES   = 3
PAGE_TASKS     = 4
PAGE_DETAIL    = 5
PAGE_SETTINGS  = 6
PAGE_ABOUT     = 7

_TOTAL_PAGES = 8

QWIDGETSIZE_MAX = 16777215


class _MiddleClickNavButton(NavButton):
    """NavButton que además emite `middle_clicked` con el botón central."""

    middle_clicked = Signal()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MiddleButton:
            if self.rect().contains(e.position().toPoint()):
                self.middle_clicked.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

class _AnimatedOptionsMenu(QMenu):
    """Menú de opciones que entra con un leve deslizamiento y fade-in."""

    def showEvent(self, event):
        super().showEvent(event)
        target = self.pos()
        start = target + QPoint(0, -8)
        self.setWindowOpacity(0.0)
        self.move(start)

        group = QParallelAnimationGroup(self)
        opacity = QPropertyAnimation(self, b"windowOpacity", group)
        opacity.setDuration(170)
        opacity.setStartValue(0.0)
        opacity.setEndValue(1.0)
        opacity.setEasingCurve(QEasingCurve.OutCubic)
        movement = QPropertyAnimation(self, b"pos", group)
        movement.setDuration(190)
        movement.setStartValue(start)
        movement.setEndValue(target)
        movement.setEasingCurve(QEasingCurve.OutCubic)
        group.addAnimation(opacity)
        group.addAnimation(movement)
        self._open_animation = group
        group.start()


def _find_icon(names: list[str], size: int = 20) -> QIcon:
    for name in names:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
    return QIcon()


def _nav_button(icon_names: list[str], label: str, icon_only: bool = False) -> NavButton:
    btn = NavButton()
    icon = _find_icon(icon_names)
    if not icon.isNull():
        btn.setIcon(icon)
        btn.setIconSize(QSize(18, 18))
        if not icon_only:
            btn.setText(f"  {label}")
    elif not icon_only:
        btn.setText(label)
    if icon_only:
        # Solo icono: sin texto, botón cuadrado y con tooltip para que la
        # acción siga siendo identificable sin ocupar espacio horizontal.
        btn.setToolTip(label)
        btn.setFixedSize(36, 36)
    return btn


def _load_app_icon() -> QIcon:
    from backend import store
    return store.find_app_icon()


# Loading placeholder shown while a page is being built

class _PageLoading(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)

        self._lbl = QLabel(tr("loading"))
        self._lbl.setObjectName("loadingTitle")
        self._lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._lbl)

        self._dot = 0
        self._timer = QTimer(self)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        dots = "." * (self._dot % 4)
        self._lbl.setText(tr("loading") + dots)
        self._dot += 1

    def stop(self):
        self._timer.stop()


# Header con reposicionamiento del overlay de búsqueda al redimensionar

class _HeaderWidget(QWidget):
    def __init__(self, on_resize, parent=None):
        super().__init__(parent)
        self._on_resize = on_resize

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._on_resize()


def _pt(widget, pt: int) -> None:
    f = widget.font()
    f.setPointSize(pt)
    widget.setFont(f)


# Main Window

class MainWindow(QMainWindow):
    # Emitida desde el hilo de auto-sincronización. Una señal se entrega por
    # cola al hilo de la GUI; QTimer.singleShot desde un hilo Python sin event
    # loop nunca se dispara (el aviso de "terminó" se perdía y la página de
    # Actualizaciones quedaba en "buscando" para siempre).
    _auto_sync_finished = Signal()

    def __init__(self, skip_startup_sync: bool = False):
        super().__init__()
        self._skip_startup_sync = bool(skip_startup_sync)
        # Migrar preferencias guardadas por versiones que incluían Phosh.
        if app_settings.get("nav_style", "") == "phosh":
            nav_layout.apply(nav_layout.PRESETS["classic"])
        self.setWindowTitle(tr("app_name"))
        self.resize(980, 642)
        self.setMinimumSize(860, 500)

        self._app_icon = _load_app_icon()
        if not self._app_icon.isNull():
            self.setWindowIcon(self._app_icon)
            QApplication.instance().setWindowIcon(self._app_icon)

        self._apply_system_font()
        self._task_manager = TaskManager(self)
        self._task_activity_color = None
        self._task_activity_on = False
        self._task_activity_timer = QTimer(self)
        self._task_activity_timer.setInterval(420)
        self._task_activity_timer.timeout.connect(self._toggle_task_activity)
        self._task_manager.task_added.connect(self._on_task_activity_changed)
        self._task_manager.task_completed.connect(self._on_task_activity_completed)
        self._task_manager.task_cancelled.connect(self._on_task_cancelled)

        # Arrastrar-y-soltar un .AppImage sobre cualquier parte de la
        # ventana abre el asistente de instalación con el archivo ya
        # cargado (ver dragEnterEvent/dropEvent más abajo).
        self.setAcceptDrops(True)

        # Lazy page registry: None until first visit
        self._pages: list[QWidget | None] = [None] * _TOTAL_PAGES
        self._nav_history: list = []
        self._nav_state = (PAGE_EXPLORE, None)
        self._nav_restoring = False
        self._detail_pkgs: dict = {}
        self._prev_page = PAGE_EXPLORE

        # Build shell (top header + category bar + stack)
        central = QWidget()
        central.setObjectName("centralWidget")
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Ranuras para la barra de navegación: arriba, derecha o inferior.
        # La cabecera se mueve entre ellas (ver _apply_nav_layout) y la
        # posición elegida queda guardada en los ajustes.
        self._nav_slot_top = self._make_nav_slot(QBoxLayout.TopToBottom)
        main_layout.addWidget(self._nav_slot_top)

        self._header = self._build_header()
        self._header_sep = QFrame()
        self._header_sep.setObjectName("headerSeparator")
        self._header_sep.setFrameShadow(QFrame.Sunken)

        # Fila de búsqueda: ocupa el mismo lugar que la barra de categorías
        # (debajo de las pestañas). Se activa/desactiva con el botón de
        # búsqueda de la cabecera y su comportamiento depende de la página
        # activa (ver _toggle_search_bar / _on_search_changed).
        self._search_bar_row = self._build_search_bar_row()

        self._hsep2 = QFrame()
        self._hsep2.setObjectName("headerSeparator")
        self._hsep2.setFrameShape(QFrame.HLine)
        self._hsep2.setFrameShadow(QFrame.Sunken)
        self._hsep2.setFixedHeight(1)

        self._stack = QStackedWidget()
        self._stack.setObjectName("pagesStack")

        # Fill stack with loading placeholders — real pages injected lazily
        self._placeholders: list[_PageLoading] = []
        for _ in range(_TOTAL_PAGES):
            ph = _PageLoading()
            self._placeholders.append(ph)
            self._stack.addWidget(ph)

        content_widget = QWidget()
        # Columna de contenido: buscador + separador + páginas. Queda entre
        # las barras laterales, así que el buscador respeta su espacio.
        content_lay = QVBoxLayout(content_widget)
        content_lay.setContentsMargins(0, 0, 0, 0)
        content_lay.setSpacing(0)
        content_lay.addWidget(self._search_bar_row)
        content_lay.addWidget(self._hsep2)
        # Disposición Yelena: columna de iconos de categoría a la izquierda
        # de las páginas (solo visible en Explorar).
        stack_row = QWidget()
        stack_row_lay = QHBoxLayout(stack_row)
        stack_row_lay.setContentsMargins(0, 0, 0, 0)
        stack_row_lay.setSpacing(0)
        self._cat_side_bar = self._build_cat_side_bar()
        stack_row_lay.addWidget(self._cat_side_bar)
        stack_row_lay.addWidget(self._stack, stretch=1)
        content_lay.addWidget(stack_row, stretch=1)
        self._cat_bar = self._build_category_bar()
        content_lay.addWidget(self._cat_bar)

        body = QWidget()
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)
        self._nav_slot_left = self._make_nav_slot(QBoxLayout.LeftToRight)
        self._body_lay = body_lay
        body_lay.addWidget(self._nav_slot_left)
        body_lay.addWidget(content_widget, stretch=1)
        self._nav_slot_right = self._make_nav_slot(QBoxLayout.LeftToRight)
        body_lay.addWidget(self._nav_slot_right)
        main_layout.addWidget(body, stretch=1)

        self._nav_slot_bottom = self._make_nav_slot(QBoxLayout.TopToBottom)
        main_layout.addWidget(self._nav_slot_bottom)
        # Posición y etiquetas guardadas (arriba / derecha / inferior).
        self._apply_nav_layout()

        self._stack.currentChanged.connect(self._schedule_observe)
        self._stack.currentChanged.connect(self._sync_search_filters)
        self._stack.currentChanged.connect(self._sync_category_bar)
        self._stack.currentChanged.connect(self._on_stack_page_changed)
        self._stack.currentChanged.connect(self._on_stack_changed_refresh_buttons)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self._focus_search)
        QShortcut(QKeySequence("Escape"), self).activated.connect(self._on_escape)
        QShortcut(QKeySequence("Alt+Left"), self).activated.connect(
            lambda: self._back_btn.isEnabled() and self._on_header_back())

        # Build home page eagerly (first visible page); all others are lazy
        QTimer.singleShot(0, self._init_home_page)

        # Polling en tiempo real del estado de actualizaciones (4 colores)
        self._refresh_status_dot()
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(3000)
        self._status_timer.timeout.connect(self._refresh_status_dot)
        self._status_timer.start()

        # El botón de la lupa parpadea mientras se comprueban actualizaciones.
        self._check_blink_on = False
        self._check_blink_timer = QTimer(self)
        self._check_blink_timer.setInterval(420)
        self._check_blink_timer.timeout.connect(self._blink_check_button)
        self._check_blink_timer.start()

        # Sincronizar los repos al iniciar, sin depender de abrir Actualizaciones.
        self._auto_sync_running = False
        self._auto_sync_finished.connect(self._on_auto_sync_done)
        QTimer.singleShot(1200, self._maybe_auto_sync_repos)

    def show_runtime_error(self, details: str = "") -> None:
        """Reporta errores no controlados sin cerrar la tienda (un solo
        aviso a la vez; el detalle completo va al log)."""
        import logging
        logging.getLogger(__name__).error("Error no controlado: %s", details)
        if getattr(self, "_runtime_error_open", False):
            return
        self._runtime_error_open = True
        box = QMessageBox(QMessageBox.Warning, "Yelena Software",
                          "Ocurrió un problema. Cierra y vuelve a ejecutar la tienda.",
                          QMessageBox.Ok, self)
        if details:
            box.setDetailedText(details)
        box.finished.connect(lambda _r: setattr(self, "_runtime_error_open", False))
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.open()

    # Eager init for the first page only

    def _init_home_page(self):
        self._build_page(PAGE_EXPLORE)
        self._stack.setCurrentIndex(PAGE_EXPLORE)
        self._sync_nav_selection(PAGE_EXPLORE)
        if self._should_show_welcome():
            # Se marca como vista solo cuando el usuario pulsa Empezar u
            # Omitir (ver WelcomeScreen.finish).
            self.show_welcome()

    @staticmethod
    def _should_show_welcome() -> bool:
        """Solo en el primer arranque del usuario y nunca en sesión live."""
        if app_settings.get_bool("welcome_shown"):
            return False
        from backend.system_detect import is_live_session
        return not is_live_session()

    # Pantalla de bienvenida (diapositivas al iniciar)

    def show_welcome(self) -> None:
        """Muestra las diapositivas de bienvenida sobre el contenido."""
        if getattr(self, "_welcome", None) is not None:
            return
        from .welcome_screen import WelcomeScreen
        central = self.centralWidget()
        welcome = WelcomeScreen(central)
        welcome.finished.connect(lambda: setattr(self, "_welcome", None))
        welcome.setGeometry(central.rect())
        welcome.show()
        welcome.raise_()
        welcome.setFocus()
        self._welcome = welcome
        central.installEventFilter(self)

    def _welcome_active(self) -> bool:
        w = getattr(self, "_welcome", None)
        return w is not None and w.isVisible()

    # Lazy page factory

    def _build_page(self, page_id: int) -> QWidget:
        """Create a page, replace its placeholder, connect signals."""
        if self._pages[page_id] is not None:
            return self._pages[page_id]

        page = self._create_page(page_id)
        self._pages[page_id] = page
        self._connect_page_signals(page_id, page)
        if hasattr(page, "refresh_back_button"):
            page.refresh_back_button()
        if page_id == PAGE_UPDATES and getattr(self, "_auto_sync_running", False):
            # La página se construyó con la auto-sincronización ya en curso
            # (p. ej. abierta desde el applet con --updates): que lo sepa
            # para no mostrar "al día" antes de tiempo.
            page.set_external_sync(True)

        # Swap placeholder → real page at same stack index
        old = self._placeholders[page_id]
        self._stack.insertWidget(page_id, page)
        self._stack.removeWidget(old)
        old.stop()
        old.deleteLater()

        return page

    def _create_page(self, page_id: int) -> QWidget:
        if page_id == PAGE_EXPLORE:
            return HomePage()
        if page_id == PAGE_SEARCH:
            from .search_page import SearchPage
            return SearchPage(self._task_manager)
        if page_id == PAGE_INSTALLED:
            from .installed_page import InstalledPage
            return InstalledPage(self._task_manager)
        if page_id == PAGE_UPDATES:
            from .updates_page import UpdatesPage
            return UpdatesPage(self)
        if page_id == PAGE_TASKS:
            # El gestor comparte la ventana y el TaskManager principal.
            from .tasks_page import TasksPage
            return TasksPage(self._task_manager)
        if page_id == PAGE_DETAIL:
            from .detail_page import AppDetailPage
            return AppDetailPage(self._task_manager)
        if page_id == PAGE_SETTINGS:
            from .settings_page import SettingsPage
            return SettingsPage()
        if page_id == PAGE_ABOUT:
            from .about_page import AboutPage
            return AboutPage()
        raise ValueError(f"Unknown page_id: {page_id}")

    def _connect_page_signals(self, page_id: int, page: QWidget):
        if page_id == PAGE_EXPLORE:
            page.app_selected.connect(self._open_detail)
            page.explore_shown.connect(self._on_home_explore_shown)
            page.explore_shown.connect(self._schedule_observe)
            page.category_opened.connect(self._schedule_observe)
            page.category_opened.connect(self._on_category_opened)
            page.set_category_tiles_visible(self._cat_mode() == "home")
        elif page_id == PAGE_SEARCH:
            page.app_selected.connect(self._open_detail)
        elif page_id == PAGE_INSTALLED:
            page.app_selected.connect(self._open_detail)
        elif page_id == PAGE_DETAIL:
            page.go_back.connect(self._go_back)
        elif page_id == PAGE_TASKS:
            page.active_count_changed.connect(self._on_tasks_count)
        elif page_id == PAGE_SETTINGS:
            page.language_changed.connect(self._on_language_changed)
            page.sources_changed.connect(self._on_sources_changed)
            page.layout_changed.connect(self._apply_nav_layout)

    def _ensure_page(self, page_id: int) -> QWidget:
        """Return the page, building it now if needed."""
        if self._pages[page_id] is None:
            return self._build_page(page_id)
        return self._pages[page_id]

    # Convenience accessors used by IPC and other callers

    @property
    def _updates_page(self):
        return self._ensure_page(PAGE_UPDATES)

    @property
    def _search_page(self):
        return self._ensure_page(PAGE_SEARCH)

    @property
    def _installed_page(self):
        return self._ensure_page(PAGE_INSTALLED)

    @property
    def _detail_page(self):
        return self._ensure_page(PAGE_DETAIL)

    # System font

    def _apply_system_font(self):
        """No fuerza ninguna fuente: se queda la que Qt 6 toma del sistema
        (platform theme), p. ej. Fira Sans."""
        return

    # Header superior (búsqueda + pestañas + ajustes/acerca de)

    def _build_header(self) -> QWidget:
        header = _HeaderWidget(lambda: self._on_header_resized())
        header.setObjectName("headerBar")

        layout = QGridLayout(header)
        self._header_grid = layout
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)
        # Tres columnas: los laterales absorben exactamente el mismo espacio
        # sobrante, por lo que las pestañas quedan centradas en X=0 de la
        # ventana, no solo entre los botones visibles.
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 0)
        layout.setColumnStretch(2, 1)

        # --- Izquierda: columna vacía del mismo ancho que la derecha, solo
        # para que el grupo búsqueda + pestañas quede centrado en la ventana.
        left_box = QWidget()
        left_box.setFixedWidth(140)
        self._nav_left_box = left_box
        left_lay = QHBoxLayout(left_box)
        left_lay.setContentsMargins(0, 0, 0, 0)
        menu_btn = NavButton()
        menu_btn.setCheckable(False)
        menu_btn.setIcon(symbolic_icon("menu"))
        menu_btn.setIconSize(QSize(16, 16))
        menu_btn.setFixedSize(32, 32)
        menu_btn.setToolTip(tr("nav_menu_tooltip"))
        menu_btn.clicked.connect(self._show_page_menu)
        left_lay.addWidget(menu_btn, alignment=Qt.AlignLeft | Qt.AlignVCenter)
        left_lay.addStretch(1)
        menu_btn.hide()
        self._menu_btn = menu_btn

        back_btn = NavButton()
        back_btn.setCheckable(False)
        back_btn.setIcon(symbolic_icon("chevron_left"))
        back_btn.setIconSize(QSize(18, 18))
        back_btn.setFixedSize(34, 32)
        back_btn.setToolTip(tr("back"))
        back_btn.clicked.connect(self._on_header_back)
        back_btn.setEnabled(False)
        back_btn.hide()
        left_lay.insertWidget(0, back_btn, alignment=Qt.AlignLeft | Qt.AlignVCenter)
        self._back_btn = back_btn

        search_btn = _MiddleClickNavButton("")
        search_btn.setCheckable(False)
        search_btn.middle_clicked.connect(self._open_repo_search)
        search_btn.setIcon(_find_icon(["edit-find-symbolic", "edit-find", "system-search", "search"]))
        search_btn.setIconSize(QSize(16, 16))
        search_btn.setFixedSize(32, 32)
        search_btn.setToolTip(tr("nav_search_short"))
        search_btn.clicked.connect(self._toggle_search_bar)
        self._search_toggle_btn = search_btn

        # --- Centro: búsqueda + pestañas (Explorar / Instaladas / Actualizaciones),
        # agrupadas en una sola barra para leerlas y usarlas como un conjunto ---
        tabs_frame = QFrame()
        tabs_frame.setObjectName("tabsBar")
        tabs_lay = QBoxLayout(QBoxLayout.LeftToRight, tabs_frame)
        self._tabs_lay = tabs_lay
        self._tabs_frame = tabs_frame
        tabs_lay.setContentsMargins(3, 2, 3, 2)
        tabs_lay.setSpacing(2)

        # Estilo Discover: el campo de búsqueda vive arriba de la barra lateral.
        side_search = QWidget()
        self._side_search_host = side_search
        self._side_search_lay = QHBoxLayout(side_search)
        self._side_search_lay.setContentsMargins(0, 0, 0, 2)
        side_search.hide()
        tabs_lay.addWidget(side_search)
        # Estilo Ubuntu: título de la app arriba de la barra lateral.
        side_title = QLabel(self.windowTitle() or "App Center")
        side_title.setAlignment(Qt.AlignCenter)
        side_title.setFixedHeight(34)
        side_title.hide()
        self._side_title = side_title
        self._ubuntu_spacer = None
        tabs_lay.addWidget(side_title)
        tabs_lay.addWidget(search_btn)
        sep = QFrame()
        sep.setFrameShape(QFrame.VLine)
        sep.setFrameShadow(QFrame.Sunken)
        sep.setFixedSize(2, 18)
        self._tabs_sep = sep
        tabs_lay.addSpacing(3)
        tabs_lay.addWidget(sep, alignment=Qt.AlignCenter)
        tabs_lay.addSpacing(3)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: dict[int, NavButton] = {}

        # Mismo ancho para las pestañas; deja espacio suficiente para el
        # rótulo más largo (Actualizaciones) y un margen visual adicional.
        _TAB_WIDTH = 154

        def add_tab(page: int, icon_names: list[str], label: str) -> NavButton:
            btn = _nav_button(icon_names, label)
            btn.setCheckable(True)
            btn.setFixedWidth(_TAB_WIDTH)
            btn.setFixedHeight(32)
            btn.setIconSize(QSize(16, 16))
            btn._nav_label = label
            self._nav_group.addButton(btn)
            tabs_lay.addWidget(btn)
            self._nav_buttons[page] = btn
            return btn

        # Iconos simbólicos (monocromos) primero, con alternativas por si
        # el tema del sistema no los trae.
        explore_btn = add_tab(
            PAGE_EXPLORE,
            ["compass-symbolic", "go-home-symbolic", "view-grid-symbolic", "compass"],
            tr("nav_explore"),
        )
        explore_btn.clicked.connect(self._on_explore_tab_clicked)

        installed_btn = add_tab(
            PAGE_INSTALLED,
            ["emblem-system-symbolic", "system-software-install-symbolic", "applications-system"],
            tr("nav_installed"),
        )
        installed_btn.clicked.connect(lambda: self._nav_to(PAGE_INSTALLED))

        # Tareas: pestaña propia (solo tareas), junto a las demás del centro.
        tasks_btn = add_tab(
            PAGE_TASKS,
            ["view-list-symbolic", "view-list", "system-run-symbolic", "task-due"],
            tr("nav_tasks"),
        )
        tasks_btn.clicked.connect(self._open_tasks_page)
        self._tasks_btn = tasks_btn

        # Actualizaciones y Tareas son páginas distintas; el botón de Tareas
        # abre su gestor dentro del stack principal.
        self._updates_tasks_label = tr("nav_updates")
        updates_btn = add_tab(
            PAGE_UPDATES,
            ["software-update-available-symbolic", "system-software-update-symbolic", "update-manager"],
            self._updates_tasks_label,
        )
        updates_btn.clicked.connect(self._on_updates_tasks_clicked)
        self._updates_tasks_btn = updates_btn
        # El contador/punto pueden pasar a dibujarse DENTRO de la tarjeta de
        # la pestaña cuando hay poco espacio (ver _apply_tab_sizes).
        updates_btn.installEventFilter(self)
        # Con "solo la pestaña activa con etiqueta" hay que reajustar al
        # cambiar de pestaña (se agrupa en el siguiente ciclo de eventos).
        self._nav_group.buttonToggled.connect(
            lambda *_: QTimer.singleShot(0, self._apply_tab_sizes))

        # Contador de actualizaciones pendientes (con el color del nivel de
        # estado). Con 0 se oculta y queda solo el punto de estado.
        status_row = QWidget()
        self._status_row = status_row
        self._indicators_inside = False
        self._tab_sig = None
        status_lay = QHBoxLayout(status_row)
        status_lay.setContentsMargins(0, 0, 0, 0)
        status_lay.setSpacing(4)
        self._updates_count_badge = CountBadge()
        status_lay.addWidget(self._updates_count_badge, alignment=Qt.AlignVCenter)

        self._updates_status_dot = StatusDot(diameter=9)
        self._updates_status_dot.setToolTip(tr("status_gray_title"))
        status_lay.addWidget(self._updates_status_dot)
        tabs_lay.addWidget(status_row, alignment=Qt.AlignCenter)

        self._cat_group = QButtonGroup(self)
        self._cat_group.setExclusive(True)
        self._cat_sep = QFrame()
        self._cat_sep.setFrameShadow(QFrame.Sunken)
        self._cat_buttons: dict[str, NavButton] = {}
        for cat in CATEGORIES[1:]:
            btn = NavButton()
            btn.setCheckable(True)
            btn.setIcon(self._category_icon(cat))
            btn._nav_label = tr_category(cat)
            btn.clicked.connect(lambda _c=False, c=cat: self._open_category(c))
            self._cat_group.addButton(btn)
            self._cat_buttons[cat] = btn

        # --- Derecha: acciones de configuración y Acerca de ---
        right_box = QWidget()
        right_box.setFixedWidth(140)
        right_lay = QBoxLayout(QBoxLayout.LeftToRight, right_box)
        self._right_lay = right_lay
        self._nav_right_box = right_box
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(4)
        right_lay.addStretch(1)

        options_btn = _nav_button(
            ["preferences-other-symbolic", "view-more-symbolic", "open-menu-symbolic", "view-list-symbolic"],
            tr("nav_options_tooltip"),
            icon_only=True,
        )
        if options_btn.icon().isNull():
            options_btn.setIcon(svg_icon(
                "more", 16,
                QApplication.palette().color(QPalette.ButtonText).name()))
        options_btn.setAccessibleName(tr("nav_options_tooltip"))
        options_btn.setObjectName("catalogOptionsButton")
        options_btn.setCheckable(True)
        options_btn.setFixedSize(32, 32)
        options_btn.setIconSize(QSize(16, 16))
        options_btn.clicked.connect(self._show_catalog_options)
        self._options_btn = options_btn
        options_btn.setVisible(False)

        settings_btn = _nav_button(
            ["preferences-system-symbolic", "preferences-system", "configure"],
            tr("nav_settings"),
            icon_only=True,
        )
        settings_btn.setCheckable(True)
        settings_btn.setFixedSize(32, 32)
        settings_btn.setIconSize(QSize(16, 16))
        settings_btn.clicked.connect(lambda: self._nav_to(PAGE_SETTINGS))
        self._settings_btn = settings_btn

        about_btn = _nav_button(
            ["help-about-symbolic", "help-about", "dialog-information"],
            tr("nav_about"),
            icon_only=True,
        )
        about_btn.setFixedSize(32, 32)
        about_btn.setIconSize(QSize(16, 16))
        about_btn.clicked.connect(lambda: self._nav_to(PAGE_ABOUT))
        self._about_btn = about_btn

        # Menú "hamburguesa" (estilos GNOME y COSMIC): Ajustes y Acerca de.
        app_menu_btn = NavButton()
        app_menu_btn.setCheckable(False)
        app_menu_btn.setIcon(symbolic_icon("menu"))
        app_menu_btn.setIconSize(QSize(16, 16))
        app_menu_btn.setFixedSize(32, 32)
        app_menu_btn.setToolTip(tr("nav_menu_tooltip"))
        app_menu_btn.clicked.connect(self._show_app_menu)
        app_menu_btn.hide()
        self._app_menu_btn = app_menu_btn

        right_lay.addWidget(options_btn)
        right_lay.addWidget(settings_btn)
        right_lay.addWidget(about_btn)

        # Las páginas de Configuración y Acerca de resaltan su acción activa.
        self._bottom_buttons: list[tuple[NavButton, int]] = [
            (settings_btn, PAGE_SETTINGS),
            (about_btn, PAGE_ABOUT),
        ]

        self._nav_pages = [PAGE_EXPLORE, PAGE_INSTALLED, PAGE_UPDATES]

        # Clic derecho sobre la barra: cambiar posición y etiquetas.
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_nav_context_menu)

        return header

    # Posición / etiquetas de la barra de navegación

    @staticmethod
    def _make_nav_slot(direction) -> QWidget:
        slot = QWidget()
        lay = QBoxLayout(direction, slot)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        return slot

    @staticmethod
    def _raw_nav_position() -> str:
        pos = app_settings.get("nav_position", "top")
        return pos if pos in ("top", "left", "right", "bottom") else "top"

    @staticmethod
    def _nav_position() -> str:
        return MainWindow._raw_nav_position()

    _SIDEBAR_STYLES = ("discover", "cosmic", "ubuntu")

    @classmethod
    def _nav_style(cls) -> str:
        """Estilo de tienda activo ("discover", "gnome", "cosmic", "ubuntu") o "" si la
        posición guardada no corresponde a su disposición."""
        style = app_settings.get("nav_style", "")
        pos = cls._raw_nav_position()
        if style in cls._SIDEBAR_STYLES and pos == "left":
            return style
        if style in ("gnome", "yelena") and pos == "top":
            return style
        return ""

    def _side_btn_w(self) -> int:
        return 214 if self._nav_style() in self._SIDEBAR_STYLES else 150

    def _search_always(self) -> bool:
        """COSMIC: el buscador es una fila fija arriba del contenido."""
        return self._nav_style() in ("cosmic", "ubuntu")

    def _search_in_side(self) -> bool:
        return self._nav_style() == "discover"

    def _show_app_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction(self._settings_btn.icon(), tr("nav_settings"), lambda: self._nav_to(PAGE_SETTINGS))
        menu.addAction(self._about_btn.icon(), tr("nav_about"), lambda: self._nav_to(PAGE_ABOUT))
        menu.exec(self._app_menu_btn.mapToGlobal(QPoint(0, self._app_menu_btn.height())))

    def _place_search_edit(self, style: str) -> None:
        """Discover mueve el campo de búsqueda a la barra lateral; en el resto
        vuelve a la fila de búsqueda del contenido."""
        want_side = style == "discover"
        if want_side == getattr(self, "_edit_in_side", False):
            return
        self._edit_in_side = want_side
        edit = self._search_edit
        if want_side:
            self._search_inner_lay.removeWidget(edit)
            edit.setMinimumWidth(0)
            edit.setMaximumWidth(QWIDGETSIZE_MAX)
            edit.setClearButtonEnabled(True)
            self._side_search_lay.addWidget(edit)
        else:
            self._side_search_lay.removeWidget(edit)
            edit.setMinimumWidth(320)
            edit.setMaximumWidth(460)
            edit.setClearButtonEnabled(False)
            self._search_inner_lay.insertWidget(0, edit)
        edit.show()
        self._side_search_host.setVisible(want_side)
        if want_side:
            self._side_search_host.setFixedWidth(self._side_btn_w())

    def _apply_nav_style(self, style: str) -> None:
        """Coloca buscador, menú, Ajustes y Acerca de según el estilo."""
        tabs, right = self._tabs_lay, self._right_lay
        left = self._nav_left_box.layout()
        for w in (self._app_menu_btn, self._settings_btn, self._about_btn):
            tabs.removeWidget(w)
            right.removeWidget(w)
        left.removeWidget(self._search_toggle_btn)
        tabs.removeWidget(self._search_toggle_btn)
        tabs.removeWidget(self._side_title)
        self._side_title.setVisible(style == "ubuntu")
        if style == "ubuntu":
            self._side_title.setFixedWidth(self._side_btn_w())
            tabs.insertWidget(0, self._side_title)

        if style == "gnome":
            left.insertWidget(0, self._search_toggle_btn, alignment=Qt.AlignLeft | Qt.AlignVCenter)
            right.addWidget(self._app_menu_btn)
            self._settings_btn.hide()
            self._about_btn.hide()
            self._app_menu_btn.show()
        else:
            tabs.insertWidget(max(tabs.indexOf(self._side_search_host),
                                  tabs.indexOf(self._side_title)) + 1, self._search_toggle_btn)
            if style == "cosmic":
                tabs.insertWidget(0, self._app_menu_btn, alignment=Qt.AlignLeft)
                self._settings_btn.hide()
                self._about_btn.hide()
                self._app_menu_btn.show()
            elif style in ("discover", "ubuntu"):
                # Ajustes y Acerca de van con las páginas, antes de las categorías.
                tabs.addWidget(self._settings_btn, alignment=Qt.AlignCenter)
                tabs.addWidget(self._about_btn, alignment=Qt.AlignCenter)
                self._settings_btn.show()
                self._about_btn.show()
                self._app_menu_btn.hide()
            else:
                right.addWidget(self._settings_btn)
                right.addWidget(self._about_btn)
                self._settings_btn.show()
                self._about_btn.show()
                self._app_menu_btn.hide()

        self._place_search_edit(style)
        if style != "discover":
            self._search_edit.setMaximumWidth(640 if style in ("cosmic", "ubuntu") else 460)
        always = style in ("cosmic", "ubuntu")
        self._search_close_btn.setVisible(not always)
        if always:
            slide_visible(self._search_bar_row, True, animate=False)
        elif getattr(self, "_search_was_always", False):
            slide_visible(self._search_bar_row, False, animate=False)
        self._search_was_always = always
        pad = style in self._SIDEBAR_STYLES
        for btn in (*self._nav_buttons.values(), *self._cat_buttons.values(),
                    self._settings_btn, self._about_btn, self._search_toggle_btn):
            if btn._left_pad != pad:
                btn._left_pad = pad
                btn._w_target = None

    CAT_MODES = ("home", "nav", "bottom", "side")

    def _build_cat_side_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("catSideBar")
        bar.setFixedWidth(56)
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(6)
        lay.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self._cat_side_lay = lay
        sep = QFrame()
        sep.setObjectName("headerSeparator")
        sep.setFrameShape(QFrame.VLine)
        sep.setFrameShadow(QFrame.Sunken)
        sep.setFixedWidth(1)
        wrap = QWidget()
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        wl.addWidget(bar)
        wl.addWidget(sep)
        wrap.setFixedWidth(57)
        wrap._bar = bar
        wrap.hide()
        return wrap

    @classmethod
    def _cat_mode(cls) -> str:
        mode = app_settings.get("cat_nav_mode", "home")
        return mode if mode in cls.CAT_MODES else "home"

    @staticmethod
    def _category_icon(cat: str) -> QIcon:
        color = QApplication.palette().color(QPalette.WindowText).name()
        svg = CATEGORY_ICONS_SVG.get(cat, "").replace("#FFFFFF", color)
        renderer = QSvgRenderer(bytearray(svg, encoding="utf-8"))
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        renderer.render(painter)
        painter.end()
        return QIcon(pm)

    def _build_category_bar(self) -> QWidget:
        bar = QWidget()
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        sep = QFrame()
        sep.setObjectName("headerSeparator")
        sep.setFrameShape(QFrame.HLine)
        sep.setFrameShadow(QFrame.Sunken)
        sep.setFixedHeight(1)
        outer.addWidget(sep)
        row = QHBoxLayout()
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(4)
        outer.addLayout(row)
        self._cat_bar_lay = row
        bar.hide()
        bar.installEventFilter(self)
        self._cat_bar_icons_shown = None
        return bar

    def _apply_category_mode(self) -> None:
        mode = self._cat_mode()
        vertical = self._nav_position() in ("left", "right")
        scale = self._nav_scale()
        spacer = getattr(self, "_ubuntu_spacer", None)
        if spacer is not None:
            self._tabs_lay.removeItem(spacer)
            self._ubuntu_spacer = None
        self._tabs_lay.removeWidget(self._cat_sep)
        self._cat_sep.hide()
        for btn in self._cat_buttons.values():
            self._tabs_lay.removeWidget(btn)
            self._cat_bar_lay.removeWidget(btn)
            self._cat_side_lay.removeWidget(btn)
            btn.hide()

        if mode == "nav":
            if vertical:
                self._cat_sep.setFrameShape(QFrame.HLine)
                self._cat_sep.setFixedSize(
                    self._side_btn_w() - 14 if self._nav_style() else 18, 2)
            else:
                self._cat_sep.setFrameShape(QFrame.VLine)
                self._cat_sep.setFixedSize(2, 18)
            cosmic = self._nav_style() in ("cosmic", "ubuntu")
            insert_at = (self._tabs_lay.indexOf(self._nav_buttons[PAGE_EXPLORE]) + 1
                         if cosmic else -1)
            if not cosmic:
                self._tabs_lay.addWidget(self._cat_sep, alignment=Qt.AlignCenter)
                self._cat_sep.show()
            for btn in self._cat_buttons.values():
                # Aparecen deslizándose desde ancho 0 (ver _apply_cat_sizes).
                btn._w_target = None
                btn.setText("")
                btn.setFixedSize(0, round(32 * scale))
                btn.setIconSize(QSize(round(16 * scale), round(16 * scale)))
                btn._appear = True
                if insert_at >= 0:
                    # COSMIC: las categorías van entre Explorar y el resto.
                    self._tabs_lay.insertWidget(insert_at, btn, alignment=Qt.AlignCenter)
                    insert_at += 1
                else:
                    self._tabs_lay.addWidget(btn, alignment=Qt.AlignCenter)
                btn.show()
            if self._nav_style() == "ubuntu" and insert_at >= 0:
                # Ubuntu: Instaladas / Tareas / Actualizaciones / Ajustes /
                # Acerca de quedan fijos abajo, separados de las categorías.
                from PySide6.QtWidgets import QSpacerItem
                self._ubuntu_spacer = QSpacerItem(0, 8, QSizePolicy.Minimum, QSizePolicy.Expanding)
                self._tabs_lay.insertItem(insert_at, self._ubuntu_spacer)
        elif mode == "side":
            for btn in self._cat_buttons.values():
                btn._w_target = None
                btn._appear = False
                btn.setText("")
                btn.setFixedSize(42, 42)
                btn.setIconSize(QSize(22, 22))
                btn.setToolTip(btn._nav_label)
                btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                self._cat_side_lay.addWidget(btn, alignment=Qt.AlignHCenter)
                btn.show()
        elif mode == "bottom":
            for btn in self._cat_buttons.values():
                btn._w_target = None
                btn.setMinimumWidth(0)
                btn.setMaximumWidth(QWIDGETSIZE_MAX)
                btn.setFixedHeight(32)
                btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                btn.setIconSize(QSize(16, 16))
                self._cat_bar_lay.addWidget(btn)
                btn.show()
            self._cat_bar_icons_shown = None
            self._apply_cat_bar_labels()

        home = self._pages[PAGE_EXPLORE]
        if home is not None:
            home.set_category_tiles_visible(mode == "home")
        self._sync_category_bar()

    def _cat_bar_icon_only(self) -> bool:
        mode = app_settings.get("cat_bar_icons", "off")
        if mode == "auto":
            return self._cat_bar.width() < len(self._cat_buttons) * 112
        return mode == "on"

    def _apply_cat_bar_labels(self) -> None:
        if self._cat_mode() != "bottom":
            return
        icons = self._cat_bar_icon_only()
        # Con etiquetas activas y poco sitio ("auto"), solo la categoría
        # abierta conserva su etiqueta.
        only_current = (icons and app_settings.get_bool("nav_labels")
                        and app_settings.get("cat_bar_icons", "off") == "auto")
        checked = self._cat_group.checkedButton() if only_current else None
        state = (icons, checked)
        if state == self._cat_bar_icons_shown:
            return
        self._cat_bar_icons_shown = state
        for btn in self._cat_buttons.values():
            show_text = (not icons) or (only_current and btn is checked)
            btn.setText(f"  {btn._nav_label}" if show_text else "")
            btn.setToolTip("" if show_text else btn._nav_label)

    def _plan_cats(self, vertical: bool, scale: float) -> dict:
        """{categoria: (texto, ancho)} de los botones de categoría en la barra.
        En barra compacta con etiquetas solo la categoría abierta lleva texto."""
        side = round(36 * scale)
        plan = {}
        if vertical:
            labeled = self._labels_on()
            for cat, btn in self._cat_buttons.items():
                plan[cat] = ((f"  {btn._nav_label}" if labeled else ""),
                             self._side_btn_w() if labeled else side)
            return plan
        compact = self._compact_labels()
        checked = self._cat_group.checkedButton()
        for cat, btn in self._cat_buttons.items():
            if compact and btn is checked:
                plan[cat] = (f"  {btn._nav_label}",
                             min(170, self._tab_natural_width(btn)))
            else:
                plan[cat] = ("", side)
        return plan

    def _cat_nav_extra(self, scale: float) -> int:
        if self._cat_mode() != "nav":
            return 0
        plan = self._plan_cats(False, scale)
        return sum(w + 2 for _t, w in plan.values()) + 8

    def _on_stack_page_changed(self, _index: int) -> None:
        """Aparición suave de la página al cambiar de pestaña."""
        page = self._stack.currentWidget()
        if page is not None and self.isVisible():
            fade_in(page)

    def _sync_category_bar(self, *_args) -> None:
        side = getattr(self, "_cat_side_bar", None)
        if side is not None:
            side.setVisible(self._cat_mode() == "side"
                            and self._stack.currentIndex() == PAGE_EXPLORE)
        slide_visible(
            self._cat_bar,
            self._cat_mode() == "bottom" and self._stack.currentIndex() == PAGE_EXPLORE)

    def _sync_category_buttons(self, category: str | None) -> None:
        self._cat_group.setExclusive(False)
        for cat, btn in self._cat_buttons.items():
            btn.setChecked(cat == category)
        self._cat_group.setExclusive(True)
        self._apply_cat_bar_labels()
        if hasattr(self, "_side_w"):
            QTimer.singleShot(0, self._apply_tab_sizes)

    def _open_category(self, category: str) -> None:
        self._nav_to(PAGE_EXPLORE)
        home = self._pages[PAGE_EXPLORE]
        if home is not None:
            home.open_category(category)
            self._on_category_opened(category)

    def _nav_order(self) -> list[int]:
        try:
            saved = [int(x) for x in app_settings.get("nav_order", "").split(",") if x]
        except ValueError:
            saved = []
        order = [p for p in saved if p in self._nav_buttons]
        return order + [p for p in self._nav_buttons if p not in order]

    def _apply_nav_order(self) -> None:
        lay = self._tabs_lay
        lay.removeWidget(self._status_row)
        for btn in self._nav_buttons.values():
            lay.removeWidget(btn)
        index = lay.indexOf(self._tabs_sep) + 2
        for page in self._nav_order():
            lay.insertWidget(index, self._nav_buttons[page], alignment=Qt.AlignCenter)
            index += 1
            if page == PAGE_UPDATES:
                lay.insertWidget(index, self._status_row, alignment=Qt.AlignCenter)
                index += 1

    def move_nav_tab(self, page: int, step: int) -> None:
        order = self._nav_order()
        i = order.index(page)
        j = i + step
        if not 0 <= j < len(order):
            return
        order[i], order[j] = order[j], order[i]
        app_settings.set_value("nav_order", ",".join(str(p) for p in order))
        app_settings.save()
        self._apply_nav_layout()

    def _tab_at(self, pos) -> int | None:
        widget = self._header.childAt(pos)
        while widget is not None and widget is not self._header:
            for page, btn in self._nav_buttons.items():
                if widget is btn:
                    return page
            widget = widget.parentWidget()
        return None

    NAV_SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)

    def _nav_align(self) -> str:
        if self._nav_position() in ("left", "right") or self._menu_mode():
            return "center"
        return "left" if app_settings.get("nav_align", "center") in ("left", "right") else "center"

    def _menu_mode(self) -> bool:
        return (app_settings.get_bool("nav_menu")
                and self._nav_position() in ("top", "bottom"))

    def _labels_on(self) -> bool:
        if not app_settings.get_bool("nav_labels"):
            return False
        if self._nav_position() in ("left", "right"):
            return True
        return not self._menu_mode() and app_settings.get("nav_align", "center") not in ("left", "right")

    def _compact_labels(self) -> bool:
        """Barra compacta (alineada a la izquierda) con etiquetas activas:
        solo la pestaña (o categoría) activa muestra su etiqueta; el resto
        queda como icono para ahorrar espacio."""
        return (app_settings.get_bool("nav_labels")
                and self._nav_position() in ("top", "bottom")
                and self._nav_align() == "left")

    def _nav_scale(self) -> float:
        """Escala de la barra (1x–2x). Solo vale sin etiquetas: con
        etiquetas activas la barra vuelve siempre a 1x."""
        if self._labels_on() or self._compact_labels():
            return 1.0
        try:
            value = float(app_settings.get("nav_scale", "1"))
        except ValueError:
            return 1.0
        return value if value in self.NAV_SCALES else 1.0

    def _apply_nav_layout(self) -> None:
        """Coloca la barra arriba, a la derecha o abajo y ajusta sus
        etiquetas: de lado se apila en vertical; sin etiquetas solo iconos."""
        pos = self._nav_position()
        vertical = pos in ("left", "right")
        scale = self._nav_scale()
        side_w = reserve = 0
        self._apply_nav_order()
        style = self._nav_style()
        self._apply_nav_style(style)
        for pg in self._pages:
            if pg is not None and hasattr(pg, "refresh_back_button"):
                pg.refresh_back_button()
        self._update_back_btn()

        # 1) Mover cabecera + separador a la ranura que corresponde.
        for slot in (self._nav_slot_top, self._nav_slot_left,
                     self._nav_slot_right, self._nav_slot_bottom):
            lay = slot.layout()
            lay.removeWidget(self._header)
            lay.removeWidget(self._header_sep)
        slot = {"top": self._nav_slot_top, "left": self._nav_slot_left,
                "right": self._nav_slot_right,
                "bottom": self._nav_slot_bottom}[pos]
        lay = slot.layout()
        if pos == "top":
            lay.addWidget(self._header)
            lay.addWidget(self._header_sep)
        elif pos in ("bottom", "right"):
            lay.addWidget(self._header_sep)
            lay.addWidget(self._header)
        else:  # left
            lay.addWidget(self._header)
            lay.addWidget(self._header_sep)
        if vertical:
            self._header_sep.setFrameShape(QFrame.VLine)
            self._header_sep.setMinimumSize(1, 0)
            self._header_sep.setMaximumSize(1, QWIDGETSIZE_MAX)
        else:
            self._header_sep.setFrameShape(QFrame.HLine)
            self._header_sep.setMinimumSize(0, 1)
            self._header_sep.setMaximumSize(QWIDGETSIZE_MAX, 1)
        self._hsep2.setVisible(pos == "top")
        self._header.setSizePolicy(
            QSizePolicy.Preferred if vertical else QSizePolicy.Expanding,
            QSizePolicy.Expanding if vertical else QSizePolicy.Preferred,
        )

        # 2) Reordenar el contenido de la cabecera.
        grid = self._header_grid
        for w in (self._nav_left_box, self._tabs_frame, self._nav_right_box):
            grid.removeWidget(w)
        for i in range(3):
            grid.setColumnStretch(i, 0)
            grid.setRowStretch(i, 0)
        if vertical:
            grid.setContentsMargins(4, 8, 4, 8)
            self._nav_left_box.hide()
            self._menu_btn.hide()
            self._nav_right_box.setMinimumWidth(0)
            self._nav_right_box.setMaximumWidth(QWIDGETSIZE_MAX)
            if style == "ubuntu":
                # El marco ocupa toda la altura para fijar los botones al fondo.
                grid.addWidget(self._tabs_frame, 0, 0, 2, 1, Qt.AlignHCenter)
                grid.addWidget(self._nav_right_box, 2, 0, Qt.AlignBottom | Qt.AlignHCenter)
                grid.setRowStretch(0, 1)
            else:
                grid.addWidget(self._tabs_frame, 0, 0, Qt.AlignTop | Qt.AlignHCenter)
                grid.addWidget(self._nav_right_box, 2, 0, Qt.AlignBottom | Qt.AlignHCenter)
                grid.setRowStretch(1, 1)
        else:
            grid.setContentsMargins(8, 4, 8, 4)
            btn_side = round(32 * scale)
            natural = int(4 * btn_side + 3 * 4 + 8)
            self._menu_btn.setFixedSize(btn_side, btn_side)
            self._menu_btn.setIconSize(QSize(round(16 * scale), round(16 * scale)))
            if self._nav_align() == "left":
                side_w = reserve = natural
                self._nav_left_box.hide()
                self._menu_btn.hide()
                self._nav_right_box.setFixedWidth(side_w)
                grid.addWidget(self._tabs_frame, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)
                grid.addWidget(self._nav_right_box, 0, 2, Qt.AlignRight | Qt.AlignVCenter)
                grid.setColumnStretch(1, 1)
            else:
                menu = self._menu_mode()
                side_w = natural if menu else max(140, natural)
                reserve = 2 * side_w
                self._nav_left_box.show()
                self._menu_btn.setVisible(menu)
                self._nav_right_box.setFixedWidth(side_w)
                self._nav_left_box.setFixedWidth(side_w)
                grid.addWidget(self._nav_left_box, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)
                grid.addWidget(self._tabs_frame, 0, 1, Qt.AlignCenter)
                grid.addWidget(self._nav_right_box, 0, 2, Qt.AlignRight | Qt.AlignVCenter)
                grid.setColumnStretch(0, 1)
                grid.setColumnStretch(2, 1)
        self._nav_right_box.show()

        direction = QBoxLayout.TopToBottom if vertical else QBoxLayout.LeftToRight
        self._tabs_lay.setDirection(direction)
        self._right_lay.setDirection(direction)
        self._tabs_lay.setAlignment(Qt.AlignCenter)
        if vertical:
            self._tabs_sep.setFrameShape(QFrame.HLine)
            self._tabs_sep.setFixedSize(
                self._side_btn_w() - 14 if self._nav_style() else 18, 2)
        else:
            self._tabs_sep.setFrameShape(QFrame.VLine)
            self._tabs_sep.setFixedSize(2, 18)

        # 3) Etiquetas visibles u ocultas (solo iconos) y ancho de cada
        #    pestaña según los ajustes y el espacio disponible.
        self._place_back_btn(vertical)
        self._side_w = 0 if vertical else side_w
        self._side_reserve = reserve
        self._apply_category_mode()
        self.setMinimumSize(320, 480) if self._menu_mode() else self.setMinimumSize(860, 500)
        self._tab_sig = None
        self._apply_tab_sizes()
        self._refresh_side_buttons()
        # Centrar los botones sueltos (lupa/comprobar, pestañas y acciones)
        # sobre el eje de la barra: en vertical quedan en el centro aunque
        # midan distinto ancho.
        for btn in (self._search_toggle_btn, *self._nav_buttons.values()):
            self._tabs_lay.setAlignment(btn, Qt.AlignCenter)
        for btn in (self._options_btn, self._settings_btn, self._about_btn):
            self._right_lay.setAlignment(btn, Qt.AlignCenter)
        if getattr(self, "_checking_state", False):
            self._sync_checking_texts()
        self._header.updateGeometry()

    def _back_in_tabs(self) -> bool:
        """Sin columna izquierda visible, Volver va dentro de la barra."""
        return (self._nav_position() in ("left", "right")
                or self._nav_align() != "center")

    def _place_back_btn(self, vertical: bool) -> None:
        btn = self._back_btn
        left = self._nav_left_box.layout()
        left.removeWidget(btn)
        self._tabs_lay.removeWidget(btn)
        if self._back_in_tabs():
            self._tabs_lay.insertWidget(0, btn, alignment=Qt.AlignCenter)
        else:
            left.insertWidget(0, btn, alignment=Qt.AlignLeft | Qt.AlignVCenter)
        btn.show()

    # --- Adaptación de las pestañas al espacio disponible ---------------

    _TAB_PAD = 34          # margen interno del botón + hueco icono/texto
    _TAB_MAX = 154         # ancho "cómodo" de una pestaña con etiqueta
    _TABS_FIXED = 66       # marco + lupa + separador + huecos de la barra

    def _tab_natural_width(self, btn) -> int:
        """Ancho mínimo para que icono + etiqueta se lean enteros."""
        fm = btn.fontMetrics()
        label = getattr(btn, "_nav_label", "")
        has_icon = not btn.icon().isNull()
        w = fm.horizontalAdvance(f"  {label}" if has_icon else label)
        if has_icon:
            w += btn.iconSize().width()
        return w + self._TAB_PAD

    def _tab_badge_extra(self) -> int:
        """Ancho extra que necesita la pestaña Actualizaciones con etiqueta
        para que el contador (esquina superior derecha) no pise el texto."""
        if self._updates_count_badge.count() <= 0:
            return 0
        return 2 * max(0, 34 - self._TAB_PAD // 2)

    def _tabs_available_width(self) -> int:
        grid = self._header_grid
        m = grid.contentsMargins()
        return (self._header.width() - m.left() - m.right()
                - self._side_reserve - 2 * grid.spacing())

    def _plan_tabs(self, vertical: bool, show_labels: bool, scale: float):
        """Devuelve (modo, {pagina: (con_etiqueta, ancho)}).

        Modos: "full" (todas con etiqueta, ancho fijo), "fit" (todas con
        etiqueta ajustadas a su texto), "current" (solo la activa con
        etiqueta, el resto solo icono) e "icons" (solo iconos)."""
        icon_w = round(36 * scale)
        items = list(self._nav_buttons.items())
        has_icon = {p: not b.icon().isNull() for p, b in items}

        def plan(labeled_pred, width_of):
            return {p: (labeled_pred(p), width_of(p)) for p, _ in items}

        if vertical:
            if show_labels:
                return "full", plan(lambda p: True, lambda p: self._side_btn_w())
            return "icons", plan(lambda p: not has_icon[p], lambda p: icon_w)
        if not show_labels and not self._compact_labels():
            return "icons", plan(lambda p: not has_icon[p], lambda p: icon_w)

        avail = self._tabs_available_width()
        fixed = (self._TABS_FIXED + (38 if self._back_in_tabs() else 0)
                 + self._cat_nav_extra(scale)
                 + self._search_label_extra())
        updates_extra = self._tab_badge_extra()
        if self._compact_labels():
            # Barra compacta: solo la pestaña activa lleva etiqueta.
            current = next((p for p, b in items if b.isChecked()), None)
            if current is not None and has_icon[current]:
                n = min(self._TAB_MAX, self._tab_natural_width(self._nav_buttons[current]))
                if current == PAGE_UPDATES:
                    n += updates_extra
                if fixed + n + icon_w * (len(items) - 1) <= avail:
                    return "current", plan(
                        lambda p: p == current or not has_icon[p],
                        lambda p: n if p == current else icon_w)
            return "icons", plan(lambda p: not has_icon[p], lambda p: icon_w)
        # Con todo el espacio, el contador va fuera de la tarjeta (a su lado).
        outside = 36 + 4 if self._updates_count_badge.count() > 0 else 11 + 4
        if fixed + outside + len(items) * self._TAB_MAX <= avail:
            return "full", plan(lambda p: True, lambda p: self._TAB_MAX)

        need = {}
        for p, b in items:
            n = min(self._TAB_MAX, self._tab_natural_width(b))
            if p == PAGE_UPDATES:
                n += updates_extra
            need[p] = n
        uniform = max(need.values())
        if fixed + len(items) * uniform <= avail:
            return "fit", plan(lambda p: True, lambda p: uniform)
        if fixed + sum(need.values()) <= avail:
            return "fit", plan(lambda p: True, lambda p: need[p])

        current = next((p for p, b in items if b.isChecked()), None)
        if current is not None and has_icon[current]:
            total = fixed + need[current] + icon_w * (len(items) - 1)
            if total <= avail:
                return "current", plan(
                    lambda p: p == current or not has_icon[p],
                    lambda p: need[p] if p == current else icon_w)
        return "icons", plan(lambda p: not has_icon[p], lambda p: icon_w)

    def _apply_tab_sizes(self) -> None:
        """Aplica texto/ancho a las pestañas y coloca el contador de
        actualizaciones: fuera con espacio de sobra, dentro de la tarjeta
        cuando falta."""
        if not hasattr(self, "_side_w") or not hasattr(self, "_nav_buttons"):
            return
        pos = self._nav_position()
        vertical = pos in ("left", "right")
        show_labels = self._labels_on()
        scale = self._nav_scale()
        mode, plan = self._plan_tabs(vertical, show_labels, scale)
        fit = self._visible_tab_count(scale)

        cat_plan = self._plan_cats(vertical, scale) if self._cat_mode() == "nav" else {}
        sig = (mode, tuple(sorted((p, v) for p, v in plan.items())),
               scale, vertical, fit, tuple(sorted(cat_plan.items())),
               self._search_label_extra())
        if sig == self._tab_sig:
            return
        self._tab_sig = sig

        for page, btn in self._nav_buttons.items():
            labeled, width = plan[page]
            label = getattr(btn, "_nav_label", "")
            has_icon = not btn.icon().isNull()
            btn.animate_to(
                width, ((f"  {label}" if has_icon else label) if labeled else ""))
            btn.setFixedHeight(round(32 * scale))
            btn.setIconSize(QSize(round(16 * scale), round(16 * scale)))
            if page != PAGE_UPDATES or not getattr(self, "_checking_state", False):
                btn.setToolTip(self._tab_tooltip(btn))

        self._apply_cat_sizes(cat_plan, scale)
        for i, page in enumerate(self._nav_order()):
            self._nav_buttons[page].setVisible(i < fit)
        self._tabs_sep.setVisible(fit > 0 and self._nav_style() not in (*self._SIDEBAR_STYLES, "gnome"))
        self._place_indicators(inside=(mode != "full") or self._nav_style() in self._SIDEBAR_STYLES)
        self._header.updateGeometry()

    def _apply_cat_sizes(self, plan: dict, scale: float) -> None:
        """Aplica texto/ancho (animados) a los botones de categoría de la barra."""
        for cat, (text, width) in plan.items():
            btn = self._cat_buttons[cat]
            from_zero = getattr(btn, "_appear", False)
            btn._appear = False
            btn.setFixedHeight(round(32 * scale))
            btn.setIconSize(QSize(round(16 * scale), round(16 * scale)))
            btn.setToolTip("" if text else btn._nav_label)
            btn.animate_to(width, text, from_width=0 if from_zero else None)

    def _search_btn_labeled(self) -> bool:
        """En barra compacta con etiquetas, la lupa muestra su palabra
        ("Buscar" / "Comprobar") mientras está activa."""
        if not self._compact_labels():
            return False
        row = getattr(self, "_search_bar_row", None)
        if row is not None and getattr(row, "_slide_shown", row.isVisible()):
            return True
        return (self._stack.currentIndex() == PAGE_UPDATES
                and getattr(self, "_checking_state", False))

    def _search_label_text(self) -> str:
        btn = self._search_toggle_btn
        label = getattr(btn, "_action_label", None) or tr("nav_search_short")
        return f"  {label}" if not btn.icon().isNull() else label

    def _search_label_width(self) -> int:
        btn = self._search_toggle_btn
        fm = btn.fontMetrics()
        return fm.horizontalAdvance(self._search_label_text()) + btn.iconSize().width() + self._TAB_PAD

    def _search_label_extra(self) -> int:
        if not self._search_btn_labeled():
            return 0
        return max(0, self._search_label_width() - 32)

    def _visible_tab_count(self, scale: float) -> int:
        total = len(self._nav_buttons)
        if not self._menu_mode():
            return total
        room = self._tabs_available_width() - self._TABS_FIXED
        return max(0, min(total, room // (round(36 * scale) + 2)))

    def _show_page_menu(self) -> None:
        menu = QMenu(self)
        search = menu.addAction(self._search_toggle_btn.icon(), tr("nav_search_short"))
        search.triggered.connect(self._search_toggle_btn.click)
        for page in self._nav_order():
            btn = self._nav_buttons[page]
            act = menu.addAction(btn.icon(), btn._nav_label)
            act.setCheckable(True)
            act.setChecked(btn.isChecked())
            act.triggered.connect(btn.click)
        menu.addSeparator()
        menu.addAction(self._settings_btn.icon(), tr("nav_settings"), lambda: self._nav_to(PAGE_SETTINGS))
        menu.addAction(self._about_btn.icon(), tr("nav_about"), lambda: self._nav_to(PAGE_ABOUT))
        menu.exec(self._menu_btn.mapToGlobal(QPoint(0, self._menu_btn.height())))

    def _tab_tooltip(self, btn) -> str:
        """Con etiqueta visible no hace falta tooltip; solo icono lleva el
        nombre (y el nº de actualizaciones en esa pestaña)."""
        if btn.text().strip():
            return ""
        label = getattr(btn, "_nav_label", "")
        if btn is getattr(self, "_updates_tasks_btn", None):
            n = self._updates_count_badge.count()
            if n > 0:
                return f"{label} ({n})"
        return label

    def _place_indicators(self, inside: bool) -> None:
        """Mueve contador y punto de estado dentro del botón Actualizaciones
        (superpuestos, en su esquina) o de vuelta a la fila junto a él."""
        btn = self._updates_tasks_btn
        badge, dot = self._updates_count_badge, self._updates_status_dot
        if inside != self._indicators_inside:
            self._indicators_inside = inside
            lay = self._status_row.layout()
            for w in (badge, dot):
                visible = not w.isHidden()
                w.setParent(btn if inside else self._status_row)
                w.setAttribute(Qt.WA_TransparentForMouseEvents, inside)
                w.setVisible(visible)
            if not inside:
                lay.addWidget(badge, alignment=Qt.AlignVCenter)
                lay.addWidget(dot)
            self._status_row.setVisible(not inside)
        badge.set_compact(inside)
        self._reposition_indicators()

    def _reposition_indicators(self) -> None:
        if not getattr(self, "_indicators_inside", False):
            return
        btn = self._updates_tasks_btn
        badge, dot = self._updates_count_badge, self._updates_status_dot
        width = btn.width()
        if not badge.isHidden():
            badge.adjustSize()
            badge.move(width - badge.width() - 2, 2)
            badge.raise_()
        if not dot.isHidden():
            dot.move(width - dot.width() - 5, 5)
            dot.raise_()

    def eventFilter(self, obj, event):
        if (obj is getattr(self, "_cat_bar", None)
                and event.type() in (QEvent.Resize, QEvent.Show)):
            self._apply_cat_bar_labels()
        if (obj is self.centralWidget() and event.type() == QEvent.Resize
                and getattr(self, "_welcome", None) is not None):
            self._welcome.setGeometry(obj.rect())
        if (obj is getattr(self, "_updates_tasks_btn", None)
                and event.type() in (QEvent.Resize, QEvent.Show)):
            self._reposition_indicators()
        return super().eventFilter(obj, event)

    def _on_header_resized(self) -> None:
        """Al cambiar el ancho de la ventana, reparte el espacio entre las
        pestañas (solo en barra horizontal con etiquetas)."""
        if not hasattr(self, "_side_w") or self._side_w <= 0:
            return
        self._apply_tab_sizes()

    def _is_checking_updates(self) -> bool:
        """True solo mientras se comprueba/sincroniza (no al instalar)."""
        if getattr(self, "_auto_sync_running", False):
            return True
        page = self._pages[PAGE_UPDATES]
        if page is not None:
            try:
                return page._process_reason() in ("busy", "external_sync", "check_lock")
            except Exception:
                return False
        return False

    def _blink_check_button(self) -> None:
        """Mientras se comprueban actualizaciones parpadea el botón de
        comprobar si se está en Actualizaciones; en otra pestaña parpadea
        la pestaña Actualizaciones. Fuera de eso, nada parpadea."""
        search_btn = getattr(self, "_search_toggle_btn", None)
        tab_btn = self._nav_buttons.get(PAGE_UPDATES)
        if search_btn is None or tab_btn is None:
            return
        checking = self._is_checking_updates()
        on_updates = self._stack.currentIndex() == PAGE_UPDATES
        if checking != getattr(self, "_checking_state", None):
            self._checking_state = checking
            self._sync_checking_texts()
        self._check_blink_on = (not self._check_blink_on) if checking else False

        # Botón de comprobar (solo en la pestaña Actualizaciones)
        if checking and on_updates:
            search_btn.setCheckable(True)
            search_btn.setChecked(self._check_blink_on)
        elif search_btn.isCheckable():
            search_btn.setChecked(False)
            search_btn.setCheckable(False)

        # Pestaña Actualizaciones (desde cualquier otra pestaña): atenúa
        # y restaura el botón sin tocar cuál pestaña está seleccionada.
        effect = getattr(tab_btn, "_hover_effect", None)
        if effect is not None:
            if checking and not on_updates:
                effect.setOpacity(0.35 if self._check_blink_on else 1.0)
                self._tab_blinking = True
            elif getattr(self, "_tab_blinking", False):
                effect.setOpacity(0.92)
                self._tab_blinking = False

    def _sync_checking_texts(self) -> None:
        """Tooltip "Comprobando actualizaciones…" y texto del botón de
        comprobar mientras corre la comprobación."""
        tab_btn = self._nav_buttons.get(PAGE_UPDATES)
        if tab_btn is not None:
            if getattr(self, "_checking_state", False):
                tab_btn.setToolTip(tr("nav_checking_tooltip"))
            else:
                tab_btn.setToolTip(self._tab_tooltip(tab_btn))
        self._update_search_btn_icon(self._stack.currentIndex())

    def _side_buttons(self):
        return [(getattr(self, n, None), k) for n, k in (
            ("_search_toggle_btn", "nav_search_short"),
            ("_settings_btn", "nav_settings"),
            ("_about_btn", "nav_about"),
        )]

    def _effective_page(self) -> int:
        """Página "de fondo" de la navegación. El detalle de un paquete y
        los resultados de búsqueda se abren encima de otra página (la
        anterior), que es la que cuenta para mostrar el botón de
        comprobar; si no, desaparecía al abrir "Ver detalles"."""
        index = self._stack.currentIndex()
        if index in (PAGE_DETAIL, PAGE_SEARCH):
            return getattr(self, "_prev_page", index)
        return index

    def _on_stack_changed_refresh_buttons(self, _index: int) -> None:
        """_nav_to sincroniza los botones ANTES de cambiar de página, así
        que la visibilidad se calculaba con el índice anterior (botón de
        comprobar ausente al entrar a Actualizaciones o visible al salir).
        Se recalcula cuando el stack ya cambió."""
        if hasattr(self, "_side_w") and hasattr(self, "_search_toggle_btn"):
            self._refresh_side_buttons()

    def _refresh_side_buttons(self) -> None:
        """Con la barra a un lado y etiquetas activas, los botones de acción
        (buscar/comprobar, tareas, ajustes, info) llevan una sola palabra;
        en cualquier otro caso quedan como botones de solo icono."""
        vertical = self._nav_position() in ("left", "right")
        labeled = vertical and self._labels_on()
        scale = self._nav_scale()
        # En Discover/COSMIC el buscador ya está a la vista: la lupa solo
        # aparece en Actualizaciones, donde hace de "comprobar".
        if self._nav_style() in self._SIDEBAR_STYLES:
            self._search_toggle_btn.setVisible(self._effective_page() == PAGE_UPDATES)
        else:
            self._search_toggle_btn.setVisible(True)
        for btn, key in self._side_buttons():
            if btn is None:
                continue
            label = getattr(btn, "_action_label", None) or tr(key)
            if btn is self._search_toggle_btn and not vertical and self._compact_labels():
                if self._search_btn_labeled():
                    btn.animate_to(self._search_label_width(), self._search_label_text())
                else:
                    btn.animate_to(32, "")
                btn.setFixedHeight(32)
                btn.setIconSize(QSize(16, 16))
                continue
            if labeled:
                btn.setFixedSize(self._side_btn_w(), 32)
                btn._put_text(f"  {label}" if not btn.icon().isNull() else label,
                              self._side_btn_w())
            else:
                btn._w_target = None
                btn.setText("")
                side = round(32 * scale)
                btn.setFixedSize(side, side)
            btn.setIconSize(QSize(round(16 * scale), round(16 * scale)))

    @Slot(QPoint)
    def _show_nav_context_menu(self, pos) -> None:
        menu = QMenu(self)
        tab = self._tab_at(pos)
        if tab is not None:
            order = self._nav_order()
            vertical = self._nav_position() in ("left", "right")
            back = menu.addAction(tr("nav_move_up" if vertical else "nav_move_left"))
            back.setEnabled(order.index(tab) > 0)
            back.triggered.connect(lambda _c=False: self.move_nav_tab(tab, -1))
            forward = menu.addAction(tr("nav_move_down" if vertical else "nav_move_right"))
            forward.setEnabled(order.index(tab) < len(order) - 1)
            forward.triggered.connect(lambda _c=False: self.move_nav_tab(tab, 1))
            menu.addSeparator()
        pos_menu = menu.addMenu(tr("settings_nav_position"))
        group = QActionGroup(pos_menu)
        group.setExclusive(True)
        current = self._nav_position()
        for key in ("top", "left", "right", "bottom"):
            act = pos_menu.addAction(tr(f"settings_nav_pos_{key}"))
            act.setCheckable(True)
            act.setChecked(key == current)
            group.addAction(act)
            act.triggered.connect(lambda _c=False, k=key: self.set_nav_layout(position=k))
        preset_menu = menu.addMenu(tr("settings_layout_preset"))
        pgroup = QActionGroup(preset_menu)
        pgroup.setExclusive(True)
        active = nav_layout.detect()
        for name in nav_layout.PRESET_ORDER:
            act = preset_menu.addAction(tr(f"layout_preset_{name}"))
            act.setCheckable(True)
            act.setChecked(name == active)
            pgroup.addAction(act)
            act.triggered.connect(lambda _c=False, n=name: self.set_preset(n))
        if self._nav_position() in ("top", "bottom") and not self._menu_mode():
            align = menu.addAction(tr("settings_nav_align_left"))
            align.setCheckable(True)
            align.setChecked(self._nav_align() == "left")
            align.toggled.connect(
                lambda on: self.set_nav_layout(align="left" if on else "center"))
        cat_menu = menu.addMenu(tr("settings_cat_mode"))
        cgroup = QActionGroup(cat_menu)
        cgroup.setExclusive(True)
        for key in self.CAT_MODES:
            act = cat_menu.addAction(tr(f"settings_cat_mode_{key}"))
            act.setCheckable(True)
            act.setChecked(key == self._cat_mode())
            cgroup.addAction(act)
            act.triggered.connect(lambda _c=False, k=key: self.set_cat_mode(k))
        labels = menu.addAction(tr("settings_nav_show_labels"))
        labels.setCheckable(True)
        labels.setChecked(app_settings.get_bool("nav_labels"))
        labels.toggled.connect(lambda on: self.set_nav_layout(labels=on))
        scale_menu = menu.addMenu(tr("settings_nav_scale"))
        scale_menu.setEnabled(not (self._labels_on() or self._compact_labels()))
        sgroup = QActionGroup(scale_menu)
        sgroup.setExclusive(True)
        cur_scale = self._nav_scale()
        for sc in self.NAV_SCALES:
            act = scale_menu.addAction(f"{sc:g}x")
            act.setCheckable(True)
            act.setChecked(sc == cur_scale)
            sgroup.addAction(act)
            act.triggered.connect(lambda _c=False, v=sc: self.set_nav_layout(scale=v))
        menu.exec(self._header.mapToGlobal(pos))

    def set_cat_mode(self, mode: str) -> None:
        nav_layout.apply({"cat_nav_mode": mode})
        self._apply_nav_layout()

    def set_preset(self, name: str) -> None:
        nav_layout.apply(nav_layout.PRESETS[name])
        self._apply_nav_layout()

    def set_nav_layout(self, position: str | None = None, labels: bool | None = None,
                       scale: float | None = None, align: str | None = None) -> None:
        """Cambia y guarda posición, etiquetas, alineación y escala de la barra."""
        values = {}
        if position is not None:
            values["nav_position"] = position
        if labels is not None:
            values["nav_labels"] = labels
        if align is not None:
            values["nav_align"] = align
        if values:
            nav_layout.apply(values)
        if scale is not None:
            app_settings.set_value("nav_scale", f"{scale:g}")
            app_settings.save()
        self._apply_nav_layout()

    @staticmethod
    def _add_combo_actions(menu: QMenu, combo) -> None:
        """Representa las opciones de un QComboBox como acciones de menú."""
        group = QActionGroup(menu)
        group.setExclusive(True)
        for index in range(combo.count()):
            action = menu.addAction(combo.itemText(index))
            key = combo.itemData(index)
            if isinstance(key, str):
                from .pkg_icons import source_key_icon
                action.setIcon(source_key_icon(key, 18))
            action.setCheckable(True)
            action.setChecked(index == combo.currentIndex())
            group.addAction(action)
            action.triggered.connect(
                lambda _checked=False, c=combo, i=index: c.setCurrentIndex(i)
            )

    def _show_catalog_options(self) -> None:
        """Abre los filtros y acciones que antes ocupaban la barra de búsqueda."""
        current = self._stack.currentIndex()
        menu = _AnimatedOptionsMenu(self)

        if current == PAGE_INSTALLED:
            page = self._pages[PAGE_INSTALLED] or self._installed_page
            source_combo = page._source_combo
            source_menu = menu.addMenu(tr("search_source_label"))
            self._add_combo_actions(source_menu, source_combo)

            right_layout = page._toolbar_right.layout()
            if right_layout is not None and right_layout.count():
                menu.addSeparator()
                add_appimage = menu.addAction(tr("add_appimage_btn"))
                add_appimage.triggered.connect(page._on_add_appimage)
        else:
            page = self._search_page
            source_menu = menu.addMenu(tr("search_source_label"))
            self._add_combo_actions(source_menu, page._source_combo)

            sort_title = tr("search_sort_label").rstrip(" :：")
            sort_menu = menu.addMenu(sort_title)
            self._add_combo_actions(sort_menu, page._sort_combo)

            menu.addSeparator()
            show_hidden = menu.addAction(tr("search_show_hidden"))
            show_hidden.setCheckable(True)
            show_hidden.setChecked(page._hidden_chk.isChecked())
            show_hidden.setToolTip(page._hidden_chk.toolTip())
            show_hidden.toggled.connect(page._hidden_chk.setChecked)

            menu.addSeparator()
            research = menu.addAction(tr("search_research"))
            research.setToolTip(tr("search_research_tooltip"))
            research.triggered.connect(page.research)

        menu.aboutToShow.connect(lambda: self._options_btn.setChecked(True))
        menu.aboutToHide.connect(lambda m=menu: self._options_menu_closed(m))
        self._options_menu = menu
        pos = self._options_btn.mapToGlobal(
            QPoint(0, self._options_btn.height() + 4)
        )
        menu.popup(pos)

    def _options_menu_closed(self, menu: QMenu) -> None:
        if getattr(self, "_options_menu", None) is menu:
            self._options_menu = None
        if hasattr(self, "_options_btn"):
            self._options_btn.setChecked(False)
        menu.deleteLater()

    def _sync_catalog_options_visibility(self) -> None:
        """Las opciones de filtro solo aparecen en resultados o con búsqueda abierta."""
        button = getattr(self, "_options_btn", None)
        if button is None:
            return
        page = self._stack.currentIndex() if hasattr(self, "_stack") else PAGE_EXPLORE
        search_row_open = (
            hasattr(self, "_search_bar_row")
            and self._search_bar_shown()
        )
        visible = page == PAGE_SEARCH or (
            search_row_open and page == PAGE_EXPLORE
        )
        # Filtros y orden ahora viven en la barra local de cada página, así
        # que el menú de opciones superior ya no se muestra.
        button.setVisible(False)
        menu = getattr(self, "_options_menu", None)
        if not visible and menu is not None and menu.isVisible():
            menu.close()

    def _search_btn_icon(self, for_updates: bool) -> QIcon:
        if for_updates:
            return _find_icon([
                "software-update-available-symbolic", "system-software-update-symbolic",
                "system-software-update", "view-refresh-symbolic", "view-refresh",
            ])
        return _find_icon(["edit-find-symbolic", "edit-find", "system-search", "search"])

    def _build_search_bar_row(self) -> QWidget:
        """Fila centrada de búsqueda; filtros y orden se agrupan en el menú superior."""
        row = QFrame()
        row.setObjectName("searchBarRow")
        outer = QHBoxLayout(row)
        outer.setContentsMargins(16, 8, 16, 8)
        outer.setSpacing(10)
        outer.addStretch(1)

        inner = QWidget()
        inner_lay = QHBoxLayout(inner)
        self._search_inner_lay = inner_lay
        inner_lay.setContentsMargins(0, 0, 0, 0)
        inner_lay.setSpacing(8)

        self._search_edit = QLineEdit()
        self._search_edit.setObjectName("searchBar")
        self._search_edit.setPlaceholderText(tr("search_placeholder"))
        self._search_edit.setMinimumWidth(320)
        self._search_edit.setMaximumWidth(460)
        self._search_edit.textChanged.connect(self._on_search_changed)
        self._search_edit.returnPressed.connect(self._on_search_enter)
        inner_lay.addWidget(self._search_edit)

        # Aquí se ancla la barra de filtros de la página de resultados
        # (fuente, vista, ocultos, orden): buscador y filtros en UNA línea.
        self._search_filters_host = QWidget()
        host_lay = QHBoxLayout(self._search_filters_host)
        host_lay.setContentsMargins(0, 0, 0, 0)
        host_lay.setSpacing(8)
        self._search_filters_host.setVisible(False)
        inner_lay.addWidget(self._search_filters_host)

        close_btn = NavButton("")
        self._search_close_btn = close_btn
        close_btn.setCheckable(False)
        close_btn.setIcon(_find_icon(["window-close-symbolic", "window-close"]))
        close_btn.setFixedSize(28, 28)
        close_btn.setToolTip(tr("nav_search_tooltip"))
        close_btn.clicked.connect(self._toggle_search_bar)
        inner_lay.addWidget(close_btn)

        outer.addWidget(inner, 0, Qt.AlignCenter)
        outer.addStretch(1)

        row.setVisible(False)
        return row

    @Slot()
    def _open_repo_search(self) -> None:
        """Clic central en la lupa: lleva a Explorar y abre la búsqueda de
        apps en los repos, desde cualquier página (salvo la de resultados)."""
        current = self._stack.currentIndex()
        if current == PAGE_SEARCH:
            return
        if current != PAGE_EXPLORE:
            self._nav_to(PAGE_EXPLORE)
            current = PAGE_EXPLORE
        if self._search_bar_shown():
            self._search_edit.setFocus()
            self._search_edit.selectAll()
        else:
            self._open_search_bar()

    @Slot()
    def _toggle_search_bar(self) -> None:
        current = self._stack.currentIndex()
        if current == PAGE_INSTALLED:
            # Instaladas tiene su propio campo en la barra local, oculto por
            # defecto: la lupa lo muestra y lo oculta.
            page = self._pages[PAGE_INSTALLED]
            if page is not None:
                page.toggle_search()
            return
        if current == PAGE_TASKS:
            # Tareas tiene su propio campo de búsqueda local, oculto por
            # defecto: la lupa lo muestra y lo oculta (solo filtra tareas).
            page = self._pages[PAGE_TASKS]
            if page is not None:
                page.toggle_search()
            return
        if current == PAGE_UPDATES:
            # En esta pestaña el botón ya no abre una barra de búsqueda:
            # se convirtió por completo en "comprobar actualizaciones"
            # (ver _update_search_btn_icon).
            if self._is_checking_updates():
                return  # ya se está comprobando: sin doble verificación
            if self._pages[PAGE_UPDATES] is not None:
                try:
                    self._pages[PAGE_UPDATES]._refresh_updates()
                except Exception:
                    pass
            return
        if current in (PAGE_ABOUT, PAGE_DETAIL):
            # La búsqueda de apps solo vive en Explorar: desde Acerca de
            # (o un detalle) la lupa lleva allí y la abre.
            self._open_repo_search()
            return
        if self._search_bar_shown():
            self._close_search_bar()
        else:
            self._open_search_bar()

    def _sync_search_filters(self, *_args) -> None:
        """Ancla los filtros de resultados en la fila del buscador mientras se
        ven los resultados con el buscador abierto; si no, los deja en la página."""
        page = self._pages[PAGE_SEARCH]
        if page is None:
            return
        if (self._stack.currentIndex() == PAGE_SEARCH
                and self._search_bar_shown()):
            page.attach_filter_bar(self._search_filters_host)
        else:
            page.detach_filter_bar()

    def _open_search_bar(self) -> None:
        # Recuerda desde qué página se abrió la búsqueda (p. ej. Acerca de)
        # para volver ahí al cerrarla en vez de saltar siempre a Explorar.
        origin = self._stack.currentIndex()
        if origin not in (PAGE_SEARCH, PAGE_DETAIL):
            self._search_origin = origin
        if self._search_always() or self._search_in_side():
            self._search_edit.setFocus()
            self._search_edit.selectAll()
            return
        slide_visible(self._search_bar_row, True)
        self._sync_search_filters()
        self._refresh_search_label()
        self._sync_catalog_options_visibility()
        self._search_edit.clear()
        self._search_edit.setFocus()

    def _hide_search_row(self, animate: bool = True) -> None:
        if self._search_always():
            return
        slide_visible(self._search_bar_row, False, animate=animate)

    def _search_active(self) -> bool:
        if self._search_in_side():
            return bool(self._search_edit.text())
        return self._search_bar_shown()

    def _search_bar_shown(self) -> bool:
        if self._search_always():
            return True
        if self._search_in_side():
            return False
        row = self._search_bar_row
        return bool(getattr(row, "_slide_shown", row.isVisible()))

    def _refresh_search_label(self) -> None:
        """Reajusta etiqueta de la lupa y pestañas (barra compacta)."""
        if hasattr(self, "_side_w"):
            self._refresh_side_buttons()
            QTimer.singleShot(0, self._apply_tab_sizes)

    def _close_search_bar(self) -> None:
        self._hide_search_row()
        self._refresh_search_label()
        self._sync_search_filters()
        self._sync_catalog_options_visibility()
        self._search_edit.clear()
        current = self._stack.currentIndex()
        if current == PAGE_SEARCH:
            # Volver a la página desde la que se abrió la búsqueda (Explorar
            # por defecto) si estábamos viendo resultados.
            target = getattr(self, "_search_origin", PAGE_EXPLORE)
            if target not in (PAGE_EXPLORE, PAGE_ABOUT, PAGE_TASKS):
                target = PAGE_EXPLORE
            self._nav_to(target)
            current = target
        if current == PAGE_INSTALLED and self._pages[PAGE_INSTALLED] is not None:
            try:
                self._pages[PAGE_INSTALLED]._on_search_changed("")
            except Exception:
                pass

    def _update_search_btn_icon(self, page: int) -> None:
        """El botón de búsqueda de la cabecera cambia de icono y función
        según la página activa: en Actualizaciones se convierte en
        "comprobar actualizaciones"; en las demás páginas conserva la
        función de búsqueda. Los filtros están en el nuevo botón de opciones."""
        if page == PAGE_UPDATES:
            self._search_toggle_btn.setIcon(self._search_btn_icon(True))
            checking = getattr(self, "_checking_state", False)
            self._search_toggle_btn.setToolTip(
                tr("nav_checking_tooltip") if checking else tr("applet_check_now"))
            self._search_toggle_btn._action_label = (
                tr("nav_checking_short") if checking else tr("nav_check_short"))
            if self._search_bar_shown():
                self._hide_search_row()
                self._search_edit.clear()
        else:
            self._search_toggle_btn.setIcon(self._search_btn_icon(False))
            self._search_toggle_btn.setToolTip(tr("nav_search_short"))
            self._search_toggle_btn._action_label = tr("nav_search_short")
        self._refresh_side_buttons()

    # Configuración vive en el stack principal como una página más.

    @Slot()
    def _open_settings_page(self) -> None:
        self._nav_to(PAGE_SETTINGS)

    # Barra de categorías (segunda fila): solo iconos por defecto,
    # centrada, y se expande a icono+texto al pasar el mouse por encima
    # o al quedar seleccionada. Visible únicamente en la pestaña Explorar
    # (se oculta en Instaladas, Actualizaciones, Acerca de y mientras se
    # está buscando).

    # Navigation

    def _on_explore_tab_clicked(self):
        """Reclickear "Explorar" siempre vuelve a su vista raíz, aunque
        ya se esté en una categoría."""
        already_on_explore = self._stack.currentIndex() == PAGE_EXPLORE
        self._nav_to(PAGE_EXPLORE)
        if already_on_explore:
            home = self._pages[PAGE_EXPLORE]
            if home is not None:
                home.show_root()

    def _on_updates_tasks_clicked(self):
        """La pestaña antes llamada Pendientes abre solo Actualizaciones."""
        self._nav_to(PAGE_UPDATES)

    def _open_tasks_page(self) -> None:
        """Abre el gestor de tareas como una página de la ventana principal."""
        self._nav_to(PAGE_TASKS)

    def _on_task_activity_changed(self, task) -> None:
        self._refresh_task_activity()
        if task.package.source == PackageSource.APPIMAGE:
            # Las instalaciones AppImage suelen tardar y su descarga puede
            # emitir progreso por carriage-return; lleva al usuario al estado
            # vivo y abre la consola de esa tarea, en lugar de solo parpadear
            # el icono de Tareas.
            task_id = task.id
            self._nav_to(PAGE_TASKS)
            QTimer.singleShot(0, lambda tid=task_id: self._focus_appimage_task(tid))

    def _focus_appimage_task(self, task_id: str, attempts: int = 0) -> None:
        page = self._pages[PAGE_TASKS]
        if page is None:
            if attempts < 20:
                QTimer.singleShot(50, lambda tid=task_id, n=attempts + 1: self._focus_appimage_task(tid, n))
            return
        if not page.select_task(task_id, show_output=True) and attempts < 20:
            QTimer.singleShot(50, lambda tid=task_id, n=attempts + 1: self._focus_appimage_task(tid, n))

    def _on_task_activity_completed(self, task_id: str, success: bool, _message: str) -> None:
        self._refresh_task_activity()
        if not success and self._task_manager.shlib_conflicts(task_id):
            QTimer.singleShot(0, lambda: self._warn_update_first(task_id))

    def _warn_update_first(self, task_id: str) -> None:
        task = self._task_manager.get(task_id)
        if task is None:
            return
        box = QMessageBox(QMessageBox.Warning, "Yelena Software",
                          tr("install_update_first", name=task.package.name), parent=self)
        go = box.addButton(tr("install_update_first_go"), QMessageBox.AcceptRole)
        box.addButton(tr("install_update_first_ok"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is go:
            self._nav_to(PAGE_UPDATES)

    @Slot(str)
    def _on_task_cancelled(self, _task_id: str) -> None:
        """Detiene el blink si una cancelación dejó la cola sin tareas activas."""
        self._refresh_task_activity()

    def _refresh_task_activity(self) -> None:
        """Parpadea verde al instalar y rojo al eliminar."""
        active = self._task_manager.active_tasks
        installing = any(t.task_type in (TaskType.INSTALL, TaskType.LOCAL_INSTALL,
                                         TaskType.LOCAL_REINSTALL) for t in active)
        removing = any(t.task_type in (TaskType.REMOVE, TaskType.LOCAL_REMOVE) for t in active)
        new_color = "install" if installing else "remove" if removing else None
        if new_color == self._task_activity_color:
            return
        self._task_activity_color = new_color
        self._task_activity_on = bool(new_color)
        if new_color:
            self._task_activity_timer.start()
        else:
            self._task_activity_timer.stop()
        self._apply_task_activity_style()

    def _toggle_task_activity(self) -> None:
        if self._task_activity_color:
            self._task_activity_on = not self._task_activity_on
            self._apply_task_activity_style()

    def _apply_task_activity_style(self) -> None:
        btn = getattr(self, "_tasks_btn", None)
        if btn is None:
            return
        if not hasattr(self, "_tasks_base_icon"):
            self._tasks_base_icon = btn.icon()
        kind = {"install": "success", "remove": "error"}.get(self._task_activity_color)
        if kind and self._task_activity_on:
            btn.setIcon(symbolic_icon("terminal", color=semantic_color(kind, btn), size=16))
        else:
            btn.setIcon(self._tasks_base_icon)

    def _has_active_tasks(self) -> bool:
        try:
            return bool(self._task_manager.active_tasks)
        except Exception:
            return False

    def _sync_nav_selection(self, page: int | None) -> None:
        """Refleja qué página está activa en la navegación superior."""
        nav_page = page
        self._sync_category_buttons(None)

        for p, btn in self._nav_buttons.items():
            btn.setChecked(p == nav_page)
        if nav_page not in self._nav_buttons:
            self._nav_group.setExclusive(False)
            for btn in self._nav_buttons.values():
                btn.setChecked(False)
            self._nav_group.setExclusive(True)

        for btn, btn_page in self._bottom_buttons:
            btn.setChecked(btn_page == page)
        self._update_back_btn()

        tasks_btn = getattr(self, "_tasks_btn", None)
        if tasks_btn is not None:
            tasks_btn.setChecked(page == PAGE_TASKS)

        if hasattr(self, "_search_toggle_btn"):
            self._update_search_btn_icon(page if page is not None else -1)
        self._sync_catalog_options_visibility()

    @Slot()
    def _on_home_explore_shown(self):
        """Se volvió de una categoría a la vista principal de Explorar
        (botón 'Volver')."""
        self._sync_nav_selection(PAGE_EXPLORE)

    @Slot(str)
    def _on_category_opened(self, category: str):
        """Se pulsó un tile de categoría dentro de Explorar (HomePage ya
        navegó internamente a su página de categoría): la pestaña
        resaltada arriba queda sin marcar, como una sub-página."""
        self._nav_group.setExclusive(False)
        for btn in self._nav_buttons.values():
            btn.setChecked(False)
        self._nav_group.setExclusive(True)
        self._sync_category_buttons(category)
        self._schedule_observe()

    @Slot(int)
    def _nav_to(self, page: int):
        if getattr(self, "_search_bar_row", None) is not None and self._search_bar_shown():
            self._hide_search_row()
            self._search_edit.clear()
        self._sync_nav_selection(page)
        self._prev_page = self._stack.currentIndex()

        # Build page on first visit (shows placeholder briefly while constructing)
        if self._pages[page] is None:
            # Show placeholder while building
            self._stack.setCurrentIndex(page)
            QTimer.singleShot(0, lambda p=page: self._finish_nav(p))
        else:
            self._stack.setCurrentIndex(page)
        self._sync_catalog_options_visibility()

    def _finish_nav(self, page: int):
        """Called after placeholder is visible — builds the real page.

        Se re-sincroniza también la selección de navegación: el
        singleShot(0) de _init_home_page (encolado en el constructor)
        puede ejecutarse DESPUÉS de esta llamada cuando la navegación
        inicial pide una página distinta de Explorar (p. ej. el applet
        abriendo la tienda con --updates), y ese init pisa la pestaña
        activa dejándola en Explorar aunque el contenido mostrado ya
        sea el correcto. Reafirmar aquí la selección evita ese
        desajuste entre pestaña resaltada y contenido visible."""
        self._build_page(page)
        self._stack.setCurrentIndex(page)
        self._sync_nav_selection(page)

    # IPC slots

    @Slot()
    def raise_only(self):
        """Trae la ventana al frente sin cambiar de página. Usado cuando
        se relanza main.py normalmente (no --updates) y ya hay una
        instancia corriendo (ver _ipc_dispatch en main.py)."""
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.show()
        self.raise_()
        self.activateWindow()

    @Slot()
    def raise_and_show_updates(self):
        self._nav_to(PAGE_UPDATES)
        try:
            self._updates_page._reload_from_cache()
        except Exception:
            pass
        self._refresh_status_dot()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.show()
        self.raise_()
        self.activateWindow()

    @Slot()
    def applet_check_started(self):
        """El applet empezó a buscar actualizaciones: se muestra la búsqueda
        en Actualizaciones como si se hubiera lanzado desde aquí. No roba el
        foco ni sube la ventana."""
        self._nav_to(PAGE_UPDATES)
        self._notify_updates_sync(True)

    @Slot()
    def reload_from_applet(self):
        """El applet terminó una comprobación: refresca estado y lista sin
        construir la página de Actualizaciones si todavía no existe."""
        if not self._auto_sync_running:
            self._notify_updates_sync(False)
        self._refresh_status_dot()
        page = self._pages[PAGE_UPDATES]
        if page is not None:
            try:
                page._reload_from_cache()
            except Exception:
                pass

    @Slot(object)
    def _open_detail(self, pkg: Package):
        self._prev_page = self._stack.currentIndex()
        detail = self._ensure_page(PAGE_DETAIL)
        try:
            detail.load_package(pkg)
        except Exception:
            # página -antes, una excepción aquí abortaba silenciosamente
            import traceback
            traceback.print_exc()
        # La barra de búsqueda no se muestra dentro del detalle del paquete;
        # se recuerda si estaba abierta para restaurarla al volver.
        if self._stack.currentIndex() != PAGE_DETAIL:
            self._search_row_before_detail = self._search_bar_shown()
        self._hide_search_row(animate=False)
        self._stack.setCurrentIndex(PAGE_DETAIL)
        self._sync_search_filters()
        self._sync_nav_selection(None)

    # --- Historial de navegación (botón Volver de la barra superior) ---

    _HISTORY_MAX = 50

    def _current_state(self):
        """Estado de navegación visible: (pagina, categoria) o ("detail", id)."""
        idx = self._stack.currentIndex()
        if idx == PAGE_SEARCH:
            return self._nav_state          # los resultados son transitorios
        if idx == PAGE_DETAIL:
            page = self._pages[PAGE_DETAIL]
            pkg = getattr(page, "_package", None)
            if pkg is not None:
                self._detail_pkgs[pkg.id] = pkg
                return ("detail", pkg.id)
        home = self._pages[PAGE_EXPLORE]
        if idx == PAGE_EXPLORE and home is not None and home.in_category():
            return (PAGE_EXPLORE, home._current_category)
        return (idx, None)

    def _schedule_observe(self, *_args) -> None:
        QTimer.singleShot(0, self._observe_nav)

    def _observe_nav(self) -> None:
        state = self._current_state()
        if state != self._nav_state:
            if self._nav_restoring:
                pass
            elif self._nav_history and self._nav_history[-1] == state:
                self._nav_history.pop()         # se volvió por otra vía
            else:
                self._nav_history.append(self._nav_state)
                del self._nav_history[:-self._HISTORY_MAX]
            self._nav_state = state
        self._update_back_btn()

    def _can_go_back(self) -> bool:
        return (self._stack.currentIndex() == PAGE_SEARCH
                or bool(self._nav_history))

    def _update_back_btn(self) -> None:
        btn = getattr(self, "_back_btn", None)
        if btn is not None and hasattr(self, "_stack"):
            btn.setEnabled(self._can_go_back())

    def _restore_state(self, state) -> None:
        page, extra = state
        if page == "detail":
            pkg = self._detail_pkgs.get(extra)
            if pkg is not None:
                self._open_detail(pkg)
            return
        if page == PAGE_EXPLORE and extra:
            self._open_category(extra)
            return
        self._nav_to(page)
        home = self._pages[PAGE_EXPLORE]
        if page == PAGE_EXPLORE and home is not None and home.in_category():
            home.show_root()

    @Slot()
    def _on_header_back(self) -> None:
        if self._stack.currentIndex() == PAGE_SEARCH:
            self._close_search_bar()
            self._schedule_observe()
            return
        if not self._nav_history:
            return
        target = self._nav_history.pop()
        self._nav_restoring = True
        try:
            self._restore_state(target)
        finally:
            self._nav_state = target
            QTimer.singleShot(0, self._end_restore)
        self._update_back_btn()

    def _end_restore(self) -> None:
        self._nav_restoring = False
        self._observe_nav()

    @Slot()
    def _go_back(self):
        if getattr(self, "_search_row_before_detail", False):
            slide_visible(self._search_bar_row, True, animate=False)
        self._search_row_before_detail = False
        self._stack.setCurrentIndex(self._prev_page)
        self._sync_search_filters()
        self._sync_catalog_options_visibility()
        self._sync_nav_selection(self._prev_page)
        home = self._pages[PAGE_EXPLORE]
        if self._prev_page == PAGE_EXPLORE and home is not None and home.in_category():
            self._on_category_opened(home._current_category)

    # Search

    @Slot(str)
    def _on_search_changed(self, text: str):
        """El comportamiento depende de la página activa:
        - Instaladas: filtra en vivo la lista instalada.
        - Actualizaciones: filtra en vivo la lista de actualizaciones.
        - Explorar: muestra resultados y sugerencias mientras se escribe.
        """
        current = self._stack.currentIndex()
        if current == PAGE_INSTALLED and self._pages[PAGE_INSTALLED] is not None:
            self._pages[PAGE_INSTALLED]._on_search_changed(text)
            return

        if text.strip():
            page = self._search_page
            page.trigger_search(text)
            if current != PAGE_SEARCH:
                self._prev_page = current
                self._stack.setCurrentIndex(PAGE_SEARCH)
                self._sync_nav_selection(None)
            self._sync_search_filters()
            QTimer.singleShot(0, self._sync_search_filters)
            return

        if current == PAGE_SEARCH:
            page = self._pages[PAGE_SEARCH]
            if page is not None:
                page.trigger_search("")
            target = getattr(self, "_search_origin", PAGE_EXPLORE)
            if target not in (PAGE_EXPLORE, PAGE_ABOUT, PAGE_TASKS):
                target = PAGE_EXPLORE
            if self._pages[target] is None:
                target = PAGE_EXPLORE
            self._stack.setCurrentIndex(target)
            self._sync_nav_selection(target)
            self._sync_search_filters()

    @Slot()
    def _on_search_enter(self):
        current = self._stack.currentIndex()
        if current in (PAGE_INSTALLED, PAGE_UPDATES):
            # Esas páginas ya filtran en vivo con cada tecla: Enter no
            # abre una página de resultados aparte.
            return
        text = self._search_edit.text().strip()
        if text:
            self._search_page.trigger_search(text)
            self._search_page.force_search()
            if self._stack.currentIndex() != PAGE_SEARCH:
                self._prev_page = self._stack.currentIndex()
                self._stack.setCurrentIndex(PAGE_SEARCH)
                self._sync_nav_selection(None)
            self._sync_search_filters()
            QTimer.singleShot(0, self._sync_search_filters)

    @Slot()
    def _on_escape(self):
        if self._welcome_active():
            self._welcome.finish()
            return
        if self._search_active():
            self._close_search_bar()

    @Slot()
    def _focus_search(self):
        if self._welcome_active():
            return
        if self._stack.currentIndex() == PAGE_INSTALLED:
            page = self._pages[PAGE_INSTALLED]
            if page is not None:
                page.show_search()      # Ctrl+F: mostrar y enfocar (no alternar)
            return
        if self._stack.currentIndex() == PAGE_TASKS:
            page = self._pages[PAGE_TASKS]
            if page is not None:
                page.show_search()
            return
        if self._stack.currentIndex() == PAGE_UPDATES:
            self._toggle_search_bar()  # dispara "comprobar actualizaciones"
            return
        if not self._search_bar_shown():
            self._open_search_bar()
        else:
            self._search_edit.setFocus()
            self._search_edit.selectAll()

    # Auto-sync de repos al arrancar

    def _maybe_auto_sync_repos(self):
        # El applet ya está comprobando y comparte su resultado por la caché
        # y el canal IPC. Repetir la consulta al abrir --updates duplica el
        # trabajo y puede dejar la vista de carga esperando una segunda tarea.
        if self._skip_startup_sync:
            return
        try:
            if not app_settings.get_bool("check_updates_on_startup"):
                return
        except Exception:
            return
        if self._auto_sync_running:
            return
        self._auto_sync_running = True
        self._notify_updates_sync(True)

        import threading

        def _thread():
            try:
                from backend import repo_sync as _repo_sync
                # Sin privilegios: no debe pedir contraseña solo por abrir
                # el programa. La sincronización real (con privilegios)
                # queda para cuando el usuario la pida explícitamente.
                _repo_sync.refresh_pending_updates_local()
            except Exception:
                pass
            finally:
                self._auto_sync_running = False
                self._auto_sync_finished.emit()

        threading.Thread(target=_thread, daemon=True).start()

    def _notify_updates_sync(self, active: bool) -> None:
        page = self._pages[PAGE_UPDATES]
        if page is not None:
            try:
                page.set_external_sync(active)
            except Exception:
                pass

    def _on_auto_sync_done(self):
        self._notify_updates_sync(False)
        # Vuelve al hilo de GUI: refresca el punto de estado y, si la
        # página de Actualizaciones ya está construida, su lista también.
        self._refresh_status_dot()
        updates_page = self._pages[PAGE_UPDATES]
        if updates_page is not None:
            try:
                updates_page._reload_from_cache()
            except Exception:
                pass

    # Status dot (alerta de actualizaciones, 4 colores)

    def _refresh_status_dot(self):
        if not app_settings.get_bool("show_update_status"):
            self._updates_status_dot.setVisible(False)
            self._updates_count_badge.set_count(0)
            self._tab_sig = None
            self._apply_tab_sizes()
            if self._pages[PAGE_UPDATES] is not None:
                try:
                    self._pages[PAGE_UPDATES].refresh_status_banner()
                except Exception:
                    pass
            return
        try:
            status = update_status.compute()
        except Exception:
            self._updates_status_dot.setVisible(True)
            return
        self._updates_status_dot.set_status(status.level)
        tooltip = tr(status.title_key)
        if status.count:
            tooltip = f"{tooltip} ({status.count})"
        self._updates_status_dot.setToolTip(tooltip)
        # Con paquetes pendientes manda el contador (coloreado por nivel);
        # sin ellos, el punto sigue informando del estado (al día, error...).
        self._updates_count_badge.set_count(
            status.count, STATUS_COLORS.get(status.level, STATUS_COLORS["gray"]))
        self._updates_count_badge.setToolTip(tooltip)
        self._updates_status_dot.setVisible(status.count <= 0)
        # El contador cambia de ancho/visibilidad: reajusta pestañas y
        # reposiciona el indicador dentro de la tarjeta si va superpuesto.
        self._tab_sig = None
        self._apply_tab_sizes()
        self._reposition_indicators()
        # Si la página de Updates ya existe, que también refresque su banner
        if self._pages[PAGE_UPDATES] is not None:
            try:
                self._pages[PAGE_UPDATES].refresh_status_banner()
            except Exception:
                pass

    # Tasks badge (pestaña unificada Actualizaciones + Tareas)

    @staticmethod
    def _set_nav_button_label(btn: NavButton, label: str) -> None:
        """Actualiza el texto de una pestaña conservando su icono."""
        btn._nav_label = label
        if btn.icon().isNull():
            btn.setText(label)
        else:
            btn.setText(f"  {label}")

    @Slot(int)
    def _on_tasks_count(self, count: int):
        # El contador de tareas ya no se mezcla con Actualizaciones.
        btn = getattr(self, "_tasks_btn", None)
        if btn is not None:
            btn.setToolTip(tr("nav_tasks") if count <= 0 else f"{tr('nav_tasks')} ({count})")

    @Slot()
    def _on_sources_changed(self):
        """Refresh cached AM search results after a repository install/sync."""
        home = self._pages[PAGE_EXPLORE] if len(self._pages) > PAGE_EXPLORE else None
        if home is not None and hasattr(home, "refresh_package_filters"):
            home.refresh_package_filters()
        try:
            from core import search_cache
            search_cache.invalidate("appimage:am-FUSION")
            search_cache.invalidate("xbps:fpm")
        except Exception:
            pass
        pages = getattr(self, "_pages", [])
        page = pages[PAGE_SEARCH] if len(pages) > PAGE_SEARCH else None
        query = getattr(page, "_last_query", "").strip() if page is not None else ""
        if query:
            page._run_search()

    # Language change

    @Slot(str)
    def _on_language_changed(self, lang: str):
        self._search_edit.setPlaceholderText(tr("search_placeholder"))

        page_labels = {
            PAGE_EXPLORE:   tr("nav_explore"),
            PAGE_INSTALLED: tr("nav_installed"),
            PAGE_TASKS:     tr("nav_tasks"),
        }
        for page, label in page_labels.items():
            btn = self._nav_buttons.get(page)
            if btn is not None:
                self._set_nav_button_label(btn, label)

        self._updates_tasks_label = tr("nav_updates")
        self._set_nav_button_label(self._nav_buttons[PAGE_UPDATES], self._updates_tasks_label)
        self._search_toggle_btn._action_label = None
        self._update_search_btn_icon(self._stack.currentIndex())
        self._apply_nav_layout()
        try:
            count = len(self._task_manager.active_tasks)
        except Exception:
            count = 0
        self._on_tasks_count(count)

        self._settings_btn.setToolTip(tr("nav_settings"))

        bottom_labels = {PAGE_ABOUT: tr("nav_about")}
        for btn, page in self._bottom_buttons:
            label = bottom_labels.get(page)
            if label is None:
                continue
            # Estos botones son solo-icono (ver _nav_button/icon_only): no
            # se les debe volver a poner texto al cambiar de idioma, solo
            # refrescar el tooltip traducido.
            btn.setToolTip(label)

    # Cierre de la aplicación — avisar si hay trabajo en curso

    def _has_work_in_progress(self) -> bool:
        try:
            if self._task_manager.active_tasks:
                return True
        except Exception:
            pass
        updates_page = self._pages[PAGE_UPDATES]
        if updates_page is not None:
            try:
                if updates_page._proc_mgr.is_running():
                    return True
            except Exception:
                pass
        return False

    def _shutdown_detail_workers(self) -> None:
        detail_page = self._pages[PAGE_DETAIL]
        if detail_page is not None:
            try:
                detail_page.shutdown_screenshot_workers()
            except Exception:
                pass

    def closeEvent(self, event):
        if not self._has_work_in_progress():
            search_page = self._pages[PAGE_SEARCH]
            if search_page is not None:
                search_page.shutdown_workers()
            self._shutdown_detail_workers()
            event.accept()
            return
        from PySide6.QtWidgets import QMessageBox
        reply = QMessageBox.warning(
            self,
            tr("app_name"),
            tr("confirm_exit_busy_message"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            search_page = self._pages[PAGE_SEARCH]
            if search_page is not None:
                search_page.shutdown_workers()
            self._shutdown_detail_workers()
            event.accept()
        else:
            event.ignore()

    # Arrastrar-y-soltar AppImages — soltar un .AppImage en cualquier
    # parte de la ventana abre el asistente de instalación con el
    # archivo ya cargado.

    @staticmethod
    def _dropped_appimage_paths(event) -> list[str]:
        md = event.mimeData()
        if not md.hasUrls():
            return []
        paths = []
        for url in md.urls():
            if not url.isLocalFile():
                continue
            p = url.toLocalFile()
            if p.lower().endswith(".appimage"):
                paths.append(p)
        return paths

    def dragEnterEvent(self, event):
        if not self._welcome_active() and self._dropped_appimage_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if not self._welcome_active() and self._dropped_appimage_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = [] if self._welcome_active() else self._dropped_appimage_paths(event)
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self._install_dropped_appimages(paths)

    def _install_dropped_appimages(self, paths: list[str]) -> None:
        """Abre el asistente de instalación por cada AppImage soltado."""
        from .appimage_wizard import run_appimage_install_wizard
        for path in paths:
            run_appimage_install_wizard(self, self._task_manager, initial_path=path)
