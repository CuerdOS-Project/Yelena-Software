# Vera_Shop — App Detail Page

from __future__ import annotations

import html
from urllib.request import Request, urlopen

from PySide6.QtCore import Qt, Signal, Slot, QThread, QSize, QTimer
from PySide6.QtGui import QFont, QIcon, QTextCursor, QTextBlockFormat, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QScrollArea, QFrame, QSizePolicy, QTextBrowser, QComboBox, QPushButton,
)

from core.i18n import tr, tr_category
from backend.models import Package, PackageSource, PackageStatus, TaskType
from backend.task_manager import TaskManager
from .icon_widget import AppIconWidget
from .native_widgets import BadgeLabel, InstallButton, RemoveButton, UpdateButton, BackButton, fade_in
from .theme import TintedLabel, semantic_color
from .task_status import (
    PACKAGE_TASK_TYPES, ElideLabel, active_task_for, apply_progress,
    make_progress_bar, package_key, status_line,
)


def _pkg_fallback_icon(pkg: Package) -> str:
    """Fallback coherente por fuente, centralizado en Package."""
    return pkg.icon_fallback_name


def _make_sep():
    f = QFrame()
    f.setObjectName("separator")
    f.setFrameShape(QFrame.HLine)
    return f


def _meta_row(label: str, value: str) -> QWidget:
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 2, 0, 2)
    lbl = QLabel(label)
    lbl.setObjectName("detailMeta")
    lbl.setFixedWidth(110)
    val = QLabel(value or "—")
    val.setObjectName("detailMetaValue")
    val.setWordWrap(True)
    h.addWidget(lbl)
    h.addWidget(val, stretch=1)
    return w



class _StarsWidget(QWidget):
    """Valoración dibujada con estrellas vectoriales (sin caracteres de texto)."""
    _SIZE = 16

    def __init__(self, parent=None):
        super().__init__(parent)
        self._filled = -1
        self.setFixedSize(self._SIZE * 5 + 8, self._SIZE)
        self.setVisible(False)

    def set_filled(self, n: int) -> None:
        self._filled = n
        self.setVisible(n >= 0)
        self.update()

    def paintEvent(self, _event):
        from PySide6.QtGui import QPainter, QColor
        from PySide6.QtCore import QRectF
        from .native_widgets import _paint_symbolic
        if self._filled < 0:
            return
        p = QPainter(self)
        color = QColor("#F5B301")
        for i in range(5):
            r = QRectF(i * (self._SIZE + 2), 0, self._SIZE, self._SIZE)
            _paint_symbolic(p, "star_filled" if i < self._filled else "star", r, color)
        p.end()


class _TaskPanel(QWidget):
    """Proceso en vivo de la tarea del paquete: texto de estado, porcentaje
    y barra de progreso. Sustituye a los botones mientras hay una tarea."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("detailTaskPanel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(12)
        self._status = ElideLabel("")
        font = self._status.font()
        font.setPointSize(12)
        font.setBold(True)
        self._status.setFont(font)
        row.addWidget(self._status, stretch=1)
        self._percent = QLabel("")
        self._percent.setObjectName("detailMeta")
        row.addWidget(self._percent)
        lay.addLayout(row)

        self._bar = make_progress_bar(8)
        lay.addWidget(self._bar)

    def set_task(self, task) -> None:
        self._status.setText(status_line(task))
        apply_progress(self._bar, task)
        determinate = self._bar.maximum() != 0 and task.progress > 0
        self._percent.setText(f"{task.progress}%" if determinate else "")


class _AMMetaWorker(QThread):
    """Obtiene tamaño/versión (release remota) y ficha (`fpm aimg info`) de una
    app am-FUSION sin bloquear la interfaz."""

    resolved = Signal(str, dict)

    def __init__(self, pkg_id: str, name: str, parent=None):
        super().__init__(parent)
        self._pkg_id = pkg_id
        self._name = name

    def run(self):
        data: dict = {}
        try:
            from backend import appimage_backend, appimage_meta
            meta = appimage_meta.fetch(self._name)
            if meta:
                data.update(meta)
            info = appimage_backend.am_info(self._name)
            if info:
                data["info"] = info.get("text", "")
                data["website"] = info.get("website", "")
        except Exception:
            pass
        self.resolved.emit(self._pkg_id, data)


class _PkgDetailsWorker(QThread):
    """Completa la ficha de un paquete XBPS/Flatpak (tamaños, licencia,
    mantenedor, web, dependencias) sin bloquear la interfaz."""

    resolved = Signal(str, dict)

    def __init__(self, pkg_id: str, source: str, name: str, parent=None):
        super().__init__(parent)
        self._pkg_id = pkg_id
        self._source = source
        self._name = name

    def run(self):
        data: dict = {}
        try:
            if self._source == PackageSource.XBPS.value:
                # Siempre el backend nativo: lee el repositorio y el paquete
                # instalado, y trae mantenedor/licencia/web aunque el motor
                # activo (FPM) no los exponga.
                from backend import xbps_backend
                det = xbps_backend.get_details(self._name)
                if det:
                    data = {
                        "size_bytes": det.size_bytes,
                        "disk_size_bytes": det.disk_size_bytes,
                        "license": det.license,
                        "developer": det.developer,
                        "website": det.website,
                        "dependencies": list(det.dependencies or []),
                        "architecture": det.architecture,
                        "repository": det.repository,
                    }
            elif self._source == PackageSource.FLATPAK.value:
                from backend import flatpak_backend
                data = flatpak_backend.get_extra_info(self._name) or {}
        except Exception:
            data = {}
        self.resolved.emit(self._pkg_id, data)


class _ScreenshotWorker(QThread):
    """Descarga capturas en segundo plano y limita tamaño/tiempo por imagen."""

    loaded = Signal(str, str, bytes)

    def __init__(self, pkg_id: str, urls: list[str], parent=None):
        super().__init__(parent)
        self._pkg_id = pkg_id
        self._urls = urls

    def run(self):
        max_bytes = 8 * 1024 * 1024
        for url in self._urls:
            if self.isInterruptionRequested():
                break
            data = b""
            try:
                request = Request(url, headers={"User-Agent": "Yelena Software"})
                with urlopen(request, timeout=8) as response:
                    content_type = response.headers.get_content_type()
                    if content_type.startswith("image/"):
                        data = response.read(max_bytes + 1)
                        if len(data) > max_bytes:
                            data = b""
            except Exception:
                pass
            self.loaded.emit(self._pkg_id, url, data)


class AppDetailPage(QWidget):
    """
    Full-screen app detail view.
    Emits `go_back` when the user presses Back.
    """

    go_back = Signal()

    def __init__(self, task_manager: TaskManager, parent=None):
        super().__init__(parent)
        self._tm = task_manager
        self._package: Package | None = None
        self._switching_source = False
        self._meta_looked_up: set[str] = set()
        self._meta_workers: list[QThread] = []
        self._details_looked_up: set[str] = set()
        self._details_pending: set[str] = set()
        self._screenshot_workers: list[_ScreenshotWorker] = []
        self._screenshot_tiles: dict[str, QLabel] = {}
        self._screenshot_package_id: str | None = None

        self.setObjectName("detailPage")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Scroll container
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        root.addWidget(scroll)
        self._scroll = scroll

        # Pantalla "Cargando…" breve: la ficha aparece con un fundido en
        # lugar de pintarse de golpe.
        self._loading_lbl = QLabel(tr("loading"))
        self._loading_lbl.setObjectName("loadingTitle")
        self._loading_lbl.setAlignment(Qt.AlignCenter)
        self._loading_lbl.hide()
        root.addWidget(self._loading_lbl, stretch=1)
        self._loading_dots = 0
        self._loading_timer = QTimer(self)
        self._loading_timer.setInterval(260)
        self._loading_timer.timeout.connect(self._tick_loading)
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._reveal_content)

        content = QWidget()
        content.setObjectName("detailPage")
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(32, 28, 32, 32)
        self._content_layout.setSpacing(18)
        scroll.setWidget(content)
        self._content_widget = content

        # Back button
        back_btn = BackButton(tr("back"))
        back_btn.setMinimumWidth(80)
        back_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        back_btn.clicked.connect(self.go_back)
        self._content_layout.addWidget(back_btn, alignment=Qt.AlignLeft)
        self._back_btn = back_btn
        self.refresh_back_button()

        # Cabecera: icono grande + nombre, desarrollador y categoría
        hero = QHBoxLayout()
        hero.setSpacing(28)

        self._icon = AppIconWidget("App", size=144, radius=32)
        hero.addWidget(self._icon, alignment=Qt.AlignVCenter)

        name_col = QVBoxLayout()
        name_col.setSpacing(3)

        name_col.addStretch()
        self._name_lbl = QLabel(tr("details_app_name_placeholder"))
        self._name_lbl.setObjectName("detailName")
        self._name_lbl.setWordWrap(True)
        self._name_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        name_font = self._name_lbl.font()
        name_font.setPointSize(30)
        name_font.setWeight(QFont.Bold)
        self._name_lbl.setFont(name_font)
        name_col.addWidget(self._name_lbl)

        self._developer_lbl = QLabel("")
        self._developer_lbl.setObjectName("detailMetaValue")
        dev_font = self._developer_lbl.font()
        dev_font.setPointSize(13)
        self._developer_lbl.setFont(dev_font)
        name_col.addWidget(self._developer_lbl)

        self._category_lbl = QLabel("")
        self._category_lbl.setObjectName("detailMeta")
        cat_font = self._category_lbl.font()
        cat_font.setPointSize(11)
        self._category_lbl.setFont(cat_font)
        name_col.addWidget(self._category_lbl)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        badge_row.setContentsMargins(0, 6, 0, 0)
        from .pkg_icons import PkgTypeBadge
        self._source_badge = PkgTypeBadge("flatpak", 26)
        badge_row.addWidget(self._source_badge)

        self._installed_badge = BadgeLabel(tr("badge_installed"), "installed", show_icon=False)
        self._installed_badge.setVisible(False)
        badge_row.addWidget(self._installed_badge)

        self._arch_badge = BadgeLabel(
            tr("badge_32bit"), "architecture",
            tooltip=tr("warning_32bit"), show_icon=False,
        )
        self._arch_badge.setVisible(False)
        badge_row.addWidget(self._arch_badge)

        self._stars_lbl = _StarsWidget()
        self._stars_lbl.setObjectName("stars")
        badge_row.addWidget(self._stars_lbl)
        badge_row.addStretch()
        name_col.addLayout(badge_row)
        name_col.addStretch()
        hero.addLayout(name_col, stretch=1)
        self._content_layout.addLayout(hero)

        # Fila de acciones: selector de fuente + botones
        actions = QHBoxLayout()
        actions.setSpacing(10)

        self._source_selector = QComboBox()
        self._source_selector.setObjectName("detailSourceSelector")
        self._source_selector.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self._source_selector.setMinimumWidth(120)
        self._source_selector.setToolTip(tr("search_source_label"))
        self._source_selector.currentIndexChanged.connect(self._on_source_changed)
        self._source_label = QLabel(tr("search_source_label"))
        self._source_label.setObjectName("detailMeta")
        self._source_label.setVisible(False)
        self._source_selector.setVisible(False)
        actions.addWidget(self._source_label)
        actions.addWidget(self._source_selector)

        self._install_btn = InstallButton(tr("install"))
        self._install_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._install_btn.clicked.connect(self._on_install)
        actions.addWidget(self._install_btn)

        self._update_btn = UpdateButton(tr("update"))
        self._update_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._update_btn.setVisible(False)
        self._update_btn.clicked.connect(self._on_update)
        actions.addWidget(self._update_btn)

        self._edit_btn = UpdateButton(tr("wiz_edit_btn"))
        self._edit_btn.setIcon(QIcon.fromTheme("document-edit", QIcon.fromTheme("edit-rename")))
        self._edit_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._edit_btn.setVisible(False)
        self._edit_btn.clicked.connect(self._on_edit_appimage)
        actions.addWidget(self._edit_btn)

        self._remove_btn = RemoveButton(tr("remove"))
        self._remove_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._remove_btn.setVisible(False)
        self._remove_btn.clicked.connect(self._on_remove)
        actions.addWidget(self._remove_btn)
        actions.addStretch()
        self._content_layout.addLayout(actions)

        self._task_panel = _TaskPanel()
        self._task_panel.setVisible(False)
        self._content_layout.addWidget(self._task_panel)
        self._content_layout.addWidget(_make_sep())

        # Fila de datos clave (se reconstruye en load_package)
        self._stats_row = QHBoxLayout()
        self._stats_row.setSpacing(40)
        self._content_layout.addLayout(self._stats_row)

        self._links_lbl = QLabel("")
        self._links_lbl.setObjectName("detailMetaValue")
        self._links_lbl.setTextFormat(Qt.RichText)
        self._links_lbl.setOpenExternalLinks(True)
        self._links_lbl.setVisible(False)
        self._content_layout.addWidget(self._links_lbl)
        self._content_layout.addWidget(_make_sep())

        # Summary
        self._summary_lbl = QLabel()
        self._summary_lbl.setObjectName("detailDesc")
        self._summary_lbl.setWordWrap(True)
        self._content_layout.addWidget(self._summary_lbl)

        self._arch_warning_lbl = TintedLabel(tr("warning_32bit"), radius=4.0, tint=0.11,
                                             border=0.0, left_bar=True)
        self._arch_warning_lbl.setObjectName("architectureWarning")
        self._arch_warning_lbl.setWordWrap(True)
        self._arch_warning_lbl.setContentsMargins(11, 8, 8, 8)
        self._arch_warning_lbl.set_tint_color(semantic_color("warning", self._arch_warning_lbl))
        self._arch_warning_lbl.setVisible(False)
        self._content_layout.addWidget(self._arch_warning_lbl)

        # Cuerpo de la ficha: contenido editorial a la izquierda y detalles
        # técnicos del paquete a la derecha.
        self._screenshots_panel = QFrame()
        self._screenshots_panel.setObjectName("detailScreenshots")
        self._screenshots_panel.setMinimumHeight(150)
        self._screenshots_panel.setMaximumHeight(230)
        shot_lay = QVBoxLayout(self._screenshots_panel)
        shot_lay.setContentsMargins(10, 8, 10, 8)
        shot_lay.setSpacing(6)
        shot_title = QLabel(tr("details_screenshots"))
        shot_title.setObjectName("sectionSub")
        shot_lay.addWidget(shot_title)
        self._screenshot_scroll = QScrollArea()
        self._screenshot_scroll.setWidgetResizable(True)
        self._screenshot_scroll.setFrameShape(QFrame.NoFrame)
        self._screenshot_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._screenshot_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._screenshot_strip = QWidget()
        self._screenshot_strip_layout = QHBoxLayout(self._screenshot_strip)
        self._screenshot_strip_layout.setContentsMargins(0, 0, 0, 0)
        self._screenshot_strip_layout.setSpacing(8)
        self._screenshot_scroll.setWidget(self._screenshot_strip)
        shot_lay.addWidget(self._screenshot_scroll, stretch=1)
        self._screenshots_panel.setVisible(False)

        self._desc_browser = QTextBrowser()
        self._desc_browser.setObjectName("detailDesc")
        self._desc_browser.setFrameShape(QFrame.NoFrame)
        self._desc_browser.viewport().setAutoFillBackground(False)
        self._desc_browser.setMinimumHeight(130)
        self._desc_browser.setMaximumHeight(320)
        self._desc_browser.setOpenExternalLinks(True)

        self._changelog_title = QLabel(tr("details_changelog"))
        self._changelog_title.setObjectName("sectionHeader")
        self._changelog_browser = QTextBrowser()
        self._changelog_browser.setObjectName("detailChangelog")
        self._changelog_browser.setFrameShape(QFrame.NoFrame)
        self._changelog_browser.setMinimumHeight(80)
        self._changelog_browser.setMaximumHeight(220)

        self._content_layout.addWidget(self._screenshots_panel)
        self._description_title = QLabel(tr("details_description"))
        self._description_title.setObjectName("sectionHeader")
        description_font = self._description_title.font()
        description_font.setBold(True)
        self._description_title.setFont(description_font)
        self._content_layout.addWidget(self._description_title, alignment=Qt.AlignLeft)
        self._content_layout.addWidget(self._desc_browser)
        self._content_layout.addWidget(self._changelog_title)
        self._content_layout.addWidget(self._changelog_browser)
        self._content_layout.addWidget(_make_sep())

        details_lbl = QLabel(tr("details_package"))
        details_lbl.setObjectName("sectionHeader")
        details_font = details_lbl.font()
        details_font.setBold(True)
        details_lbl.setFont(details_font)
        self._content_layout.addWidget(details_lbl, alignment=Qt.AlignLeft)
        self._meta_container = QVBoxLayout()
        self._meta_container.setSpacing(4)
        self._content_layout.addLayout(self._meta_container)
        self._dependencies_button = QPushButton(tr("details_view_dependencies"))
        self._dependencies_button.setObjectName("detailsDependenciesButton")
        self._dependencies_button.clicked.connect(self._toggle_dependencies)
        self._content_layout.addWidget(self._dependencies_button, alignment=Qt.AlignLeft)
        self._dependencies_browser = QTextBrowser()
        self._dependencies_browser.setObjectName("detailsDependencies")
        self._dependencies_browser.setMaximumHeight(180)
        self._dependencies_browser.setVisible(False)
        self._content_layout.addWidget(self._dependencies_browser)

        self._content_layout.addStretch(1)

        # La cola manda: cualquier tarea de este paquete (lanzada aquí, desde
        # la búsqueda o antes de abrir la ficha) se refleja en vivo.
        self._tm.task_added.connect(self._on_task_added)
        self._tm.task_started.connect(self._on_task_event)
        self._tm.task_updated.connect(self._on_task_progress)
        self._tm.task_cancelled.connect(self._on_task_event)
        self._tm.task_completed.connect(self._on_task_finished)

    # Public

    def refresh_back_button(self) -> None:
        """En la disposición Yelena el botón Volver vive en la barra superior."""
        import core.layout as nav_layout
        btn = getattr(self, "_back_btn", None)
        if btn is not None:
            btn.setVisible(not nav_layout.back_in_header())

    def _tick_loading(self) -> None:
        self._loading_dots = (self._loading_dots + 1) % 4
        self._loading_lbl.setText(tr("loading").rstrip("….") + "." * self._loading_dots
                                  if self._loading_dots else tr("loading").rstrip("….") )

    def _reveal_content(self) -> None:
        self._loading_timer.stop()
        self._loading_lbl.hide()
        self._scroll.show()
        self._scroll.verticalScrollBar().setValue(0)
        fade_in(self._scroll, 260)

    def load_package(self, pkg: Package):
        """Muestra "Cargando…" un instante y revela la ficha con fundido."""
        self._reveal_timer.stop()
        self._scroll.hide()
        self._loading_dots = 0
        self._loading_lbl.setText(tr("loading"))
        self._loading_lbl.show()
        self._loading_timer.start()
        try:
            self._load_package_impl(pkg)
        finally:
            self._reveal_timer.start(320)

    def _load_package_impl(self, pkg: Package):
        self._package = pkg

        variants = []
        seen_sources = set()
        for variant in getattr(pkg, "_source_variants", (pkg,)):
            source_key = variant.source_label
            if source_key in seen_sources:
                continue
            seen_sources.add(source_key)
            variants.append(variant)
        self._source_selector.blockSignals(True)
        self._source_selector.clear()
        for variant in variants:
            self._source_selector.addItem(variant.source_label, variant)
            self._source_selector.setItemData(
                self._source_selector.count() - 1,
                variant.source_label,
                Qt.ToolTipRole,
            )
        self._source_selector.setVisible(len(variants) > 1)
        self._source_label.setVisible(len(variants) > 1)
        for index, variant in enumerate(variants):
            if variant.id == pkg.id:
                self._source_selector.setCurrentIndex(index)
                break
        self._source_selector.blockSignals(False)

        # Icon
        self._icon._app_name  = pkg.name
        self._icon._icon_name = pkg.icon_name
        self._icon._icon_url  = pkg.icon_url
        self._icon._fallback_icon_name = _pkg_fallback_icon(pkg)
        self._icon._render_gradient_fallback()          # show placeholder immediately
        self._icon._load_icon()                         # resolve real icon

        # Name & badges
        self._name_lbl.setText(pkg.name)
        self._developer_lbl.setText(pkg.developer or "")
        self._developer_lbl.setVisible(bool(pkg.developer))
        self._category_lbl.setText(tr_category(pkg.category))
        self._category_lbl.setVisible(bool(pkg.category))
        self._rebuild_stats(pkg)
        self._arch_badge.setVisible(pkg.is_32bit)
        self._arch_warning_lbl.setVisible(pkg.is_32bit)

        self._source_badge.set_package(pkg)

        # Stars
        if pkg.rating > 0:
            filled = round(pkg.rating / 2)
            self._stars_lbl.set_filled(filled)
        else:
            self._stars_lbl.set_filled(-1)

        self._refresh_buttons()

        # Summary & description — evitar mostrar el mismo texto dos veces
        has_desc = bool(pkg.description and pkg.description.strip())

        if not has_desc:
            # Sin descripción extendida: no reservar ni mostrar esa sección.
            self._summary_lbl.setText(pkg.summary)
            self._summary_lbl.setVisible(True)
            self._description_title.setVisible(False)
            self._desc_browser.setVisible(False)
        else:
            # Hay descripción: comprobar si es duplicado del resumen
            summary_is_dup = (
                pkg.summary.strip() == pkg.description.strip() or
                pkg.description.strip().startswith(pkg.summary.strip())
            )
            self._summary_lbl.setText("" if summary_is_dup else pkg.summary)
            self._summary_lbl.setVisible(not summary_is_dup)
            self._description_title.setVisible(True)
            self._set_description_text(pkg.description)
            self._desc_browser.setVisible(True)

        changelog = getattr(pkg, "changelog", "") or ""
        self._changelog_browser.setPlainText(changelog)
        self._changelog_browser.setVisible(bool(getattr(pkg, "changelog", "")))
        self._changelog_title.setVisible(bool(getattr(pkg, "changelog", "")))

        self._prepare_screenshots(pkg)

        self._rebuild_meta_and_deps(pkg)

        self._start_am_meta_lookup(pkg)
        self._start_details_lookup(pkg)

    def _rebuild_meta_and_deps(self, pkg: Package, keep_deps_open: bool = False) -> None:
        deps_open = keep_deps_open and self._dependencies_browser.isVisible()
        # Clear and rebuild metadata rows
        while self._meta_container.count():
            item = self._meta_container.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self._meta_container.addWidget(_meta_row(tr("meta_type"), pkg.source_label))
        if pkg.architecture or pkg.is_32bit:
            arch_value = pkg.architecture or ("i686 / 32-bit" if pkg.is_32bit else "")
            self._meta_container.addWidget(_meta_row(tr("meta_architecture"), arch_value))
        if pkg.repository:
            self._meta_container.addWidget(_meta_row(tr("meta_repository"), pkg.repository))
        if pkg.appstream_id:
            self._meta_container.addWidget(_meta_row(tr("meta_app_id"), pkg.appstream_id))
        if pkg.developer:
            label = tr("meta_maintainer") if pkg.source == PackageSource.XBPS else tr("meta_developer")
            self._meta_container.addWidget(_meta_row(label, pkg.developer))
        if pkg.license:
            self._meta_container.addWidget(_meta_row(tr("meta_license"), pkg.license))

        dependencies = list(getattr(pkg, "dependencies", []) or [])
        self._dependencies_browser.setPlainText(
            "\n".join(dependencies) if dependencies else tr("details_no_dependencies")
        )
        self._dependencies_browser.setVisible(deps_open)
        self._dependencies_button.setText(self._deps_button_text(len(dependencies), deps_open))

    @staticmethod
    def _deps_button_text(count: int, visible: bool) -> str:
        if visible:
            return (tr("details_hide_dependencies_count", count=count) if count
                    else tr("details_hide_dependencies"))
        return (tr("details_view_dependencies_count", count=count) if count
                else tr("details_view_dependencies"))

    # Ficha ampliada: tamaños, licencia, mantenedor, web y dependencias

    def _start_details_lookup(self, pkg: Package) -> None:
        if pkg.source not in (PackageSource.XBPS, PackageSource.FLATPAK):
            return
        needs = (
            pkg.size_bytes <= 0 or pkg.disk_size_bytes <= 0 or not pkg.license
            or not pkg.developer or not pkg.website
            or (pkg.source == PackageSource.XBPS and not pkg.dependencies)
        )
        if not needs or pkg.id in self._details_looked_up:
            return
        self._details_looked_up.add(pkg.id)
        self._details_pending.add(pkg.id)
        name = pkg.appstream_id if pkg.source == PackageSource.FLATPAK else (pkg.pkgname or pkg.name)
        worker = _PkgDetailsWorker(pkg.id, pkg.source.value, name, parent=self)
        self._meta_workers.append(worker)
        worker.resolved.connect(self._on_details)
        worker.finished.connect(lambda w=worker: self._meta_workers.remove(w)
                                if w in self._meta_workers else None)
        worker.start()
        self._rebuild_stats(pkg)   # muestra "…" mientras llega el tamaño en disco

    @Slot(str, dict)
    def _on_details(self, pkg_id: str, data: dict) -> None:
        self._details_pending.discard(pkg_id)
        pkg = self._package
        if pkg is None or pkg.id != pkg_id:
            return
        if data:
            download = int(data.get("size_bytes") or 0)
            disk = int(data.get("disk_size_bytes") or 0)
            if pkg.disk_size_bytes <= 0:
                if disk > 0:
                    pkg.disk_size_bytes = disk
                elif pkg.is_installed and pkg.size_bytes > 0 and download > 0:
                    # En la lista de instalados size_bytes era el tamaño en disco.
                    pkg.disk_size_bytes = pkg.size_bytes
            if download > 0:
                pkg.size_bytes = download
            for attr in ("license", "developer", "website", "architecture", "repository"):
                if data.get(attr) and not getattr(pkg, attr):
                    setattr(pkg, attr, str(data[attr]))
            if data.get("dependencies") and not pkg.dependencies:
                pkg.dependencies = list(data["dependencies"])
            self._developer_lbl.setText(pkg.developer or "")
            self._developer_lbl.setVisible(bool(pkg.developer))
        self._rebuild_stats(pkg)
        self._rebuild_meta_and_deps(pkg, keep_deps_open=True)
        self._refresh_buttons()

    def _rebuild_stats(self, pkg: Package) -> None:
        while self._stats_row.count():
            item = self._stats_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        entries = []
        if pkg.size_bytes > 0:
            entries.append((tr("details_download_size"), pkg.size_str))
        if pkg.disk_size_bytes > 0 or (pkg.is_installed and pkg.size_bytes > 0):
            entries.append((tr("details_disk_size"), pkg.disk_size_str))
        elif pkg.id in self._details_pending:
            entries.append((tr("details_disk_size"), "…"))
        elif pkg.is_installed:
            entries.append((tr("details_disk_size"), pkg.disk_size_str))
        if pkg.license:
            entries.append((tr("meta_license"), pkg.license))
        if pkg.version:
            entries.append((tr("meta_version"), pkg.version))
        for label, value in entries:
            box = QWidget()
            col = QVBoxLayout(box)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(2)
            lbl = QLabel(label)
            lbl.setObjectName("detailMeta")
            val = QLabel(value)
            val.setObjectName("detailMetaValue")
            val_font = val.font()
            val_font.setBold(True)
            val.setFont(val_font)
            col.addWidget(lbl)
            col.addWidget(val)
            self._stats_row.addWidget(box)
        self._stats_row.addStretch()

        site = (pkg.website or "").strip()
        if site.startswith(("http://", "https://")):
            safe = html.escape(site, quote=True)
            self._links_lbl.setText(f'<a href="{safe}">{html.escape(tr("meta_website"))}</a>')
            self._links_lbl.setVisible(True)
        else:
            self._links_lbl.setVisible(False)

    def _toggle_dependencies(self) -> None:
        visible = not self._dependencies_browser.isVisible()
        self._dependencies_browser.setVisible(visible)
        count = len(getattr(self._package, "dependencies", []) or []) if self._package else 0
        self._dependencies_button.setText(
            tr("details_hide_dependencies_count", count=count) if visible and count
            else tr("details_view_dependencies_count", count=count) if count
            else tr("details_hide_dependencies") if visible
            else tr("details_view_dependencies")
        )

    @Slot(int)
    def _on_source_changed(self, index: int) -> None:
        if self._switching_source or index < 0:
            return
        variant = self._source_selector.itemData(index)
        if not isinstance(variant, Package) or self._package is variant:
            return
        self._switching_source = True
        try:
            self.load_package(variant)
        finally:
            self._switching_source = False

    def _prepare_screenshots(self, pkg: Package) -> None:
        for worker in self._screenshot_workers:
            worker.requestInterruption()
        while self._screenshot_strip_layout.count():
            item = self._screenshot_strip_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._screenshot_tiles.clear()
        self._screenshot_package_id = pkg.id

        urls: list[str] = []
        for entry in (pkg.screenshots or [])[:5]:
            if isinstance(entry, dict):
                url = (entry.get("imgDesktopUrl") or entry.get("imgMobileUrl")
                       or entry.get("url") or entry.get("source") or "")
            else:
                url = str(entry or "")
            url = str(url).strip()
            if url.startswith(("https://", "http://")) and url not in urls:
                urls.append(url)

        self._screenshots_panel.setVisible(bool(urls))
        if not urls:
            return

        for url in urls:
            tile = TintedLabel(tr("details_screenshot_loading"), radius=8.0, tint=0.08,
                               border=0.25, dashed=True)
            tile.setContentsMargins(6, 6, 6, 6)
            tile.setObjectName("detailScreenshotTile")
            tile.setAlignment(Qt.AlignCenter)
            tile.setFixedSize(220, 144)
            tile.setWordWrap(True)
            self._screenshot_strip_layout.addWidget(tile)
            self._screenshot_tiles[url] = tile

        worker = _ScreenshotWorker(pkg.id, urls, self)
        self._screenshot_workers.append(worker)
        worker.loaded.connect(self._on_screenshot_loaded)
        worker.finished.connect(lambda w=worker: self._retire_screenshot_worker(w))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    @Slot(str, str, bytes)
    def _on_screenshot_loaded(self, pkg_id: str, url: str, data: bytes) -> None:
        if pkg_id != self._screenshot_package_id:
            return
        tile = self._screenshot_tiles.get(url)
        if tile is None:
            return
        pixmap = QPixmap()
        if not data or not pixmap.loadFromData(data):
            tile.hide()
            if not any(not label.isHidden() for label in self._screenshot_tiles.values()):
                self._screenshots_panel.hide()
            return
        target = QSize(tile.width() - 12, tile.height() - 12)
        tile.setText("")
        tile.set_plain(True)
        tile.setContentsMargins(0, 0, 0, 0)
        tile.setPixmap(pixmap.scaled(target, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _retire_screenshot_worker(self, worker: _ScreenshotWorker) -> None:
        if worker in self._screenshot_workers:
            self._screenshot_workers.remove(worker)

    def shutdown_screenshot_workers(self) -> None:
        workers = list(self._screenshot_workers)
        for worker in workers:
            worker.requestInterruption()
        for worker in workers:
            if worker.isRunning():
                worker.wait(9000)

    # am-FUSION: datos que el catálogo de AM no trae

    def _start_am_meta_lookup(self, pkg: Package) -> None:
        if (pkg.source != PackageSource.APPIMAGE or pkg.repository != "am-FUSION"
                or pkg.id in self._meta_looked_up):
            return
        self._meta_looked_up.add(pkg.id)
        worker = _AMMetaWorker(pkg.id, pkg.pkgname or pkg.name, parent=self)
        self._meta_workers.append(worker)
        worker.resolved.connect(self._on_am_meta)
        worker.finished.connect(lambda w=worker: self._meta_workers.remove(w)
                                if w in self._meta_workers else None)
        worker.start()

    @Slot(str, dict)
    def _on_am_meta(self, pkg_id: str, data: dict) -> None:
        pkg = self._package
        if pkg is None or pkg.id != pkg_id or not data:
            return
        changed = False
        if pkg.size_bytes <= 0 and data.get("size"):
            pkg.size_bytes = int(data["size"])
            changed = True
        if not pkg.version and data.get("version"):
            pkg.version = str(data["version"])
            changed = True
        info = str(data.get("info") or "").strip()
        if info and (not pkg.description.strip() or pkg.description.strip() == pkg.summary.strip()):
            pkg.description = info
            changed = True
        if data.get("website") and not pkg.website:
            pkg.website = str(data["website"])
            changed = True
        if changed:
            self.load_package(pkg)

    # Button state helper

    def _set_description_text(self, description: str) -> None:
        """Rellena _desc_browser con texto plano, aplicando color, tamaño
        de fuente e interlineado con QFont/QTextBlockFormat nativos de Qt
        (sin HTML ni CSS: nada de setHtml() ni atributos style=...)."""
        self._desc_browser.clear()

        font = self._desc_browser.font()
        font.setPointSize(10)
        self._desc_browser.setFont(font)

        cursor = self._desc_browser.textCursor()
        block_fmt = QTextBlockFormat()
        # La firma de setLineHeight (y si el segundo argumento debe ser el
        _line_height_type = QTextBlockFormat.ProportionalHeight
        for args in (
            (160.0, _line_height_type),
            (160.0, getattr(_line_height_type, "value", _line_height_type)),
            (160, _line_height_type),
        ):
            try:
                block_fmt.setLineHeight(*args)
                break
            except TypeError:
                continue
        cursor.setBlockFormat(block_fmt)

        from backend.text_clean import clean_description
        cursor.insertText(clean_description(description or ""))
        self._desc_browser.setTextCursor(cursor)
        self._desc_browser.moveCursor(QTextCursor.Start)

    def _refresh_buttons(self):
        """Sync button visibility/text to current package status."""
        if not self._package:
            return
        installed = self._package.is_installed
        has_update = self._package.status == PackageStatus.UPDATE_AVAILABLE
        # AppImage no ofrece versión remota; el usuario selecciona el reemplazo manualmente.
        is_appimage = self._package.source == PackageSource.APPIMAGE
        is_am_fusion = is_appimage and self._package.repository == "am-FUSION"
        # am-FUSION se actualiza solo desde la zona de Actualizaciones.
        show_update = not is_am_fusion and (has_update or (is_appimage and installed))

        # Con una tarea en marcha, el proceso ocupa el sitio de los botones.
        task = active_task_for(self._tm, self._package)
        busy = task is not None
        self._task_panel.setVisible(busy)
        self._source_selector.setEnabled(not busy)
        if busy:
            self._task_panel.set_task(task)

        self._installed_badge.setVisible(installed)
        self._install_btn.setVisible(not installed and not busy)
        self._install_btn.setEnabled(True)
        size_suffix = f" ({self._package.size_str})" if self._package.size_bytes > 0 else ""
        self._install_btn.setText(f"{tr('install')}{size_suffix}")
        self._remove_btn.setVisible(installed and not busy)
        self._remove_btn.setEnabled(True)
        self._remove_btn.setText(tr("remove"))
        is_local_appimage = is_appimage and not is_am_fusion
        self._edit_btn.setVisible(installed and is_local_appimage and not busy)
        self._edit_btn.setText(tr("wiz_edit_btn"))
        self._update_btn.setVisible(show_update and not busy)
        self._update_btn.setEnabled(True)
        self._update_btn.setText(tr("update"))

    # Slots

    def _on_install(self):
        if not self._package:
            return
        import core.settings as app_settings
        if app_settings.get_bool("confirm_before_install"):
            from PySide6.QtWidgets import QMessageBox
            reply = QMessageBox.question(
                self,
                tr("install"),
                tr("confirm_install_message", name=self._package.name),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if reply != QMessageBox.Yes:
                return
        self._tm.submit(self._package, TaskType.INSTALL)   # task_added refresca la ficha

    def _on_remove(self):
        if not self._package:
            return
        from .remove_confirm import confirm_removal
        extra = confirm_removal(self, self._package)
        if extra is None:
            return
        self._tm.submit(self._package, TaskType.REMOVE, extra)

    def _on_update(self):
        if not self._package:
            return
        if self._package.source == PackageSource.APPIMAGE:
            if self._package.repository != "am-FUSION":
                self._on_update_appimage()
            return
        self._tm.submit(self._package, TaskType.UPDATE)

    def _on_edit_appimage(self):
        """Edita un AppImage local ya instalado con el mismo asistente de
        instalación (datos, categoría, ícono y formatos)."""
        if not self._package:
            return
        from .appimage_wizard import run_appimage_install_wizard
        run_appimage_install_wizard(self, self._tm, edit_pkg=self._package,
                                    on_done=self._refresh_buttons)

    def _on_update_appimage(self):
        """Actualiza un AppImage ya instalado: pide el archivo .AppImage
        nuevo y reemplaza el viejo mediante aimg (no hay servidor de por
        medio, es un reemplazo local del archivo)."""
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from backend import appimage_backend
        if not appimage_backend.is_available():
            QMessageBox.warning(self, tr("update"), tr("add_appimage_error_no_fpm"))
            return

        path, _ = QFileDialog.getOpenFileName(
            self, tr("update_appimage_pick_file"), "",
            "AppImage (*.AppImage *.appimage)",
        )
        if not path:
            return

        self._package.source_path = path
        self._tm.submit(self._package, TaskType.UPDATE)

    def _is_mine(self, task) -> bool:
        return (self._package is not None
                and task is not None
                and task.task_type in PACKAGE_TASK_TYPES
                and package_key(task.package) == package_key(self._package))

    def _on_task_added(self, task) -> None:
        if self._is_mine(task):
            self._refresh_buttons()

    @Slot(str)
    def _on_task_event(self, task_id: str) -> None:
        if self._is_mine(self._tm.get(task_id)):
            self._refresh_buttons()

    @Slot(str, int, str)
    def _on_task_progress(self, task_id: str, _progress: int, _status: str) -> None:
        task = self._tm.get(task_id)
        if self._is_mine(task) and self._task_panel.isVisible():
            self._task_panel.set_task(task)

    @Slot(str, bool, str)
    def _on_task_finished(self, task_id: str, success: bool, message: str):
        task = self._tm.get(task_id)
        if not self._is_mine(task):
            return

        if success:
            status = (PackageStatus.NOT_INSTALLED if task.task_type == TaskType.REMOVE
                      else PackageStatus.INSTALLED)
            self._package.status = status
            task.package.status = status
            self._rebuild_stats(self._package)

        # Refresh button states (re-enable on failure too)
        self._refresh_buttons()

    # Ancho responsivo: mismo criterio que HomePage (80% del ancho de
    # la ventana), para que el detalle de un paquete no se estire de
    # punta a punta en pantallas anchas.

    def _content_width(self) -> int:
        return max(360, int(self.width() * 0.8))

    def _apply_responsive_layout(self):
        margin = max(20, (self.width() - self._content_width()) // 2)
        self._content_layout.setContentsMargins(margin, 28, margin, 32)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_responsive_layout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_responsive_layout()
