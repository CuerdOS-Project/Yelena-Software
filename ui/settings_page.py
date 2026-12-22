# Yelena Software — Settings Page

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Signal, QTimer, QThread
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QCheckBox, QComboBox, QFrame, QScrollArea, QRadioButton,
    QButtonGroup, QStackedWidget, QMessageBox,
)

import core.settings as app_settings
import core.layout as nav_layout
from .native_widgets import InstallButton, SegmentedControl
from core.i18n import tr, set_language, SUPPORTED
from backend.system_detect import show_xbps, show_flatpak

# Ruta del PID file del applet (misma convención que applet.py)
_CONFIG_DIR     = Path.home() / ".config" / "yl-soft"
_APPLET_PID_FILE = _CONFIG_DIR / "applet.pid"

# Mismo path que usa main.py para el socket IPC de instancia única.
_IPC_SOCK_PATH = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "yl-soft.sock"
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _section_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("sectionHeader")
    f = lbl.font()
    f.setPointSize(11)
    f.setBold(True)
    lbl.setFont(f)
    return lbl


def _sep() -> QFrame:
    f = QFrame()
    f.setObjectName("separator")
    f.setFrameShape(QFrame.HLine)
    return f


def _is_applet_pid(pid: int) -> bool:
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return any(part.endswith(b"applet.py") or part.endswith(b"yl-soft-applet")
               for part in cmdline)


def _read_applet_pid() -> int | None:
    """Lee el PID del applet desde el lock file. Devuelve None si no existe o no es válido."""
    try:
        text = _APPLET_PID_FILE.read_text().strip()
        pid = int(text)
        # Verificar que el proceso realmente existe
        os.kill(pid, 0)
        return pid if _is_applet_pid(pid) else None
    except (FileNotFoundError, ValueError, ProcessLookupError, PermissionError):
        return None


def _restart_applet() -> None:
    """
    Mata el applet si está corriendo y lo relanza.
    - Envía SIGTERM para cierre limpio.
    - Relanza el mismo ejecutable con los mismos args que tenía.
    """
    pid = _read_applet_pid()
    if pid is not None:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass

    # Localizar applet.py relativo al directorio del settings_page
    _root = Path(__file__).resolve().parent.parent
    applet_script = _root / "applet.py"

    try:
        subprocess.Popen(
            [sys.executable, str(applet_script)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as exc:
        print(f"[settings] Could not restart applet: {exc}")


def _restart_app() -> None:
    """
    Reinicia el proceso principal de Yelena Software preservando todos
    los argumentos de línea de comandos originales.
    """
    _restart_applet()
    # Usar QTimer para dar tiempo al diálogo de cerrarse antes de exec()
    QTimer.singleShot(150, _do_restart)


def _do_restart() -> None:
    """Reemplaza el proceso actual con una nueva instancia."""
    # execv conserva los descriptores abiertos; borrar el socket evita que
    # la nueva instancia crea que ya hay otro proceso activo.
    try:
        _IPC_SOCK_PATH.unlink(missing_ok=True)
    except Exception as exc:
        print(f"[settings] could not remove stale IPC socket: {exc}")
    try:
        os.execv(sys.executable, [sys.executable] + sys.argv)
    except Exception as exc:
        print(f"[settings] execv failed: {exc}")
        # Fallback: lanzar nueva instancia y salir
        try:
            subprocess.Popen(
                [sys.executable] + sys.argv,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            pass
        from PySide6.QtWidgets import QApplication
        QApplication.instance().quit()


class _RemoteAddWorker(QThread):
    """Ejecuta `flatpak remote-add` en un hilo aparte para no congelar la
    interfaz mientras flatpak espera la contraseña/polkit."""
    finished_ = Signal(str, bool, str)  # (key, ok, message)

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self._key = key

    def run(self):
        from backend import flatpak_backend
        ok, msg = flatpak_backend.remote_add(self._key)
        self.finished_.emit(self._key, ok, msg)


class _RemoteActionWorker(QThread):
    """Ejecuta una operación de gestión sobre un remoto Flatpak."""
    finished_ = Signal(str, str, bool, str)  # (key, action, ok, message)

    def __init__(self, key: str, action: str, parent=None):
        super().__init__(parent)
        self._key = key
        self._action = action

    def run(self):
        from backend import flatpak_backend
        if self._action == "remove":
            ok, msg = flatpak_backend.remote_remove(self._key)
        else:
            ok, msg = flatpak_backend.remote_set_default(self._key)
        self.finished_.emit(self._key, self._action, ok, msg)


class _MirrorStatusWorker(QThread):
    """Consulta el estado opcional de mirrors PLUTO sin bloquear la interfaz."""
    finished_ = Signal(object)

    def run(self):
        try:
            from backend import fpm_backend
            self.finished_.emit(fpm_backend.get_mirror_status())
        except Exception:
            self.finished_.emit(None)


class _AMFusionStatusWorker(QThread):
    """Consulta si FPM conoce y tiene activo el repositorio am-FUSION."""
    finished_ = Signal(object)

    def run(self):
        try:
            from backend import appimage_backend
            self.finished_.emit(appimage_backend.am_fusion_status())
        except Exception:
            self.finished_.emit(None)


class _AMFusionInstallWorker(QThread):
    """Instala el backend AM si hace falta y sincroniza am-FUSION vía FPM."""
    progress_ = Signal(str)
    finished_ = Signal(bool, str)

    def run(self):
        try:
            from backend import appimage_backend
            ok, message = False, ""
            for kind, value in appimage_backend.install_am_fusion_events():
                if kind in ("status", "output"):
                    self.progress_.emit(str(value))
                elif kind == "result":
                    ok, message = value
            self.finished_.emit(ok, message)
        except Exception as error:
            self.finished_.emit(False, str(error))


class _AMFusionUninstallWorker(QThread):
    """Desactiva am-FUSION en FPM (desinstalar am-pack)."""
    finished_ = Signal(bool, str)

    def run(self):
        try:
            from backend import appimage_backend
            ok, message = appimage_backend.uninstall_am_fusion()
            self.finished_.emit(ok, message)
        except Exception as error:
            self.finished_.emit(False, str(error))


class SettingsPage(QWidget):
    """Settings / preferences page."""

    language_changed = Signal(str)   # new lang code
    sources_changed = Signal()
    layout_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsPage")

        # Idioma activo al abrir la página (para detectar si cambió)
        self._original_lang = app_settings.get("language", "auto")
        self._remote_workers: dict[str, QThread] = {}
        self._remote_action_workers: dict[tuple[str, str], "_RemoteActionWorker"] = {}
        self._mirror_status_worker: _MirrorStatusWorker | None = None
        self._am_fusion_status_worker: _AMFusionStatusWorker | None = None
        self._am_fusion_install_worker: _AMFusionInstallWorker | None = None
        self._am_fusion_uninstall_worker: _AMFusionUninstallWorker | None = None
        self._am_fusion_enabled = False
        self._am_fusion_log_lines: list[str] = []
        self._flatpak_default_remote = ""
        # La recomendación de reinicio solo se muestra una vez por sesión,
        # aunque el usuario añada varios repositorios Flatpak.
        self._flatpak_restart_notice_shown = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        tab_bar = QWidget()
        tab_bar.setObjectName("settingsTabBar")
        tab_bar_layout = QHBoxLayout(tab_bar)
        tab_bar_layout.setContentsMargins(20, 16, 20, 8)
        tab_bar_layout.setSpacing(10)
        self._tab_keys = {"general": 0, "store": 1, "packages": 2}
        self._tab_control = SegmentedControl([
            ("general", tr("settings_tab_general")),
            ("store", tr("settings_tab_store")),
            ("packages", tr("settings_tab_packages")),
        ])
        self._tab_control.changed.connect(self._select_settings_tab)
        tab_bar_layout.addWidget(self._tab_control)
        tab_bar_layout.addStretch(1)
        root.addWidget(tab_bar)

        self._tab_pages = QStackedWidget()
        self._tab_pages.setObjectName("settingsTabPages")
        root.addWidget(self._tab_pages, stretch=1)

        general_page = QWidget()
        general_scroll = QScrollArea()
        general_scroll.setWidgetResizable(True)
        general_scroll.setFrameShape(QFrame.NoFrame)
        general_content = QWidget()
        general_v = QVBoxLayout(general_content)
        general_v.setContentsMargins(32, 28, 32, 28)
        general_v.setSpacing(16)
        general_scroll.setWidget(general_content)
        general_page_layout = QVBoxLayout(general_page)
        general_page_layout.setContentsMargins(0, 0, 0, 0)
        general_page_layout.addWidget(general_scroll)

        package_page = QWidget()
        package_scroll = QScrollArea()
        package_scroll.setWidgetResizable(True)
        package_scroll.setFrameShape(QFrame.NoFrame)
        package_content = QWidget()
        package_v = QVBoxLayout(package_content)
        package_v.setContentsMargins(32, 28, 32, 28)
        package_v.setSpacing(16)
        package_scroll.setWidget(package_content)
        package_page_layout = QVBoxLayout(package_page)
        package_page_layout.setContentsMargins(0, 0, 0, 0)
        package_page_layout.addWidget(package_scroll)


        v = general_v

        # Language
        v.addWidget(_section_label(tr("settings_language")))

        lang_row = QHBoxLayout()
        lang_row.setSpacing(12)
        self._lang_combo = QComboBox()
        self._lang_combo.setObjectName("settingsCombo")
        self._lang_combo.setFixedWidth(200)

        lang_names = {
            "auto": tr("settings_language_auto"),
            "en": "English",
            "es": "Español",
            "ca": "Català",
            "pt": "Português",
            "ja": "日本語",
            "ko": "한국어",
            "tr": "Türkçe",
            "fr": "Français",
            "it": "Italiano",
            "pl": "Polski",
            "ru": "Русский",
            "gl": "Galego",
            "de": "Deutsch",
        }

        self._lang_combo.addItem(lang_names["auto"], "auto")
        for code in SUPPORTED:
            if code in lang_names:
                self._lang_combo.addItem(lang_names[code], code)

        current_lang = app_settings.get("language", "auto")
        idx = self._lang_combo.findData(current_lang)
        if idx >= 0:
            self._lang_combo.setCurrentIndex(idx)

        lang_row.addWidget(self._lang_combo)
        lang_row.addStretch()
        v.addLayout(lang_row)


        # Package Sources
        v = package_v
        v.addWidget(_section_label(tr("settings_store")))

        # FPM ofrece búsqueda, inventario instalado y consulta de actualizaciones
        # mediante PLUTO v2. Las transacciones siguen bajo la autorización polkit
        # de Yelena; una versión antigua deja disponible solo el motor nativo.
        v.addWidget(_section_label(tr("settings_package_engine")))
        self._package_engine_combo = QComboBox()
        self._package_engine_combo.setObjectName("settingsCombo")
        self._package_engine_combo.setFixedWidth(300)
        self._package_engine_combo.addItem(
            tr("settings_package_engine_native"), "yelena-buddies"
        )
        self._package_engine_combo.addItem(
            tr("settings_package_engine_fpm"), "fpm"
        )
        from backend.fpm_backend import supports_pluto_v2
        fpm_installed = supports_pluto_v2()
        fpm_index = self._package_engine_combo.findData("fpm")
        if not fpm_installed:
            self._package_engine_combo.model().item(fpm_index).setEnabled(False)
        saved_engine = app_settings.get("package_engine", "yelena-buddies")
        selected_engine = saved_engine if saved_engine == "fpm" and fpm_installed else "yelena-buddies"
        engine_index = self._package_engine_combo.findData(selected_engine)
        self._package_engine_combo.setCurrentIndex(max(0, engine_index))
        v.addWidget(self._package_engine_combo)
        self._package_engine_hint = QLabel(
            tr("settings_package_engine_hint_fpm")
            if selected_engine == "fpm" else tr("settings_package_engine_hint_native")
        )
        self._package_engine_hint.setObjectName("sectionSub")
        self._package_engine_hint.setWordWrap(True)
        v.addWidget(self._package_engine_hint)
        if not fpm_installed:
            fpm_unavailable = QLabel(tr("settings_package_engine_fpm_missing"))
            fpm_unavailable.setObjectName("sectionSub")
            fpm_unavailable.setWordWrap(True)
            v.addWidget(fpm_unavailable)
        self._package_engine_combo.currentIndexChanged.connect(self._on_package_engine_changed)

        v.addWidget(_section_label(tr("settings_void_fallback_section")))
        self._mirror_status_lbl = QLabel(
            tr("settings_void_fallback_loading") if fpm_installed
            else tr("settings_void_fallback_unavailable")
        )
        self._mirror_status_lbl.setObjectName("sectionSub")
        self._mirror_status_lbl.setWordWrap(True)
        v.addWidget(self._mirror_status_lbl)
        if fpm_installed:
            self._mirror_status_worker = _MirrorStatusWorker(self)
            self._mirror_status_worker.finished_.connect(self._on_mirror_status_ready)
            self._mirror_status_worker.start()
        v.addWidget(_sep())

        # El botón usa la ruta segura de FPM: descarga AM-INSTALLER verificado,
        # instala AppMan solo si falta y activa/sincroniza la fuente am-FUSION.
        v.addWidget(_section_label(tr("settings_am_fusion_section")))
        am_fusion_description = QLabel(tr("settings_am_fusion_description"))
        am_fusion_description.setObjectName("sectionSub")
        am_fusion_description.setWordWrap(True)
        v.addWidget(am_fusion_description)
        self._am_fusion_status_lbl = QLabel(tr("settings_am_fusion_checking"))
        self._am_fusion_status_lbl.setObjectName("sectionSub")
        self._am_fusion_status_lbl.setWordWrap(True)
        v.addWidget(self._am_fusion_status_lbl)
        self._am_fusion_btn = InstallButton(tr("settings_am_fusion_install"))
        self._am_fusion_btn.setMinimumWidth(0)
        self._am_fusion_btn.setMaximumWidth(220)
        self._am_fusion_btn.clicked.connect(self._on_am_fusion_button)
        v.addWidget(self._am_fusion_btn)
        self._start_am_fusion_status_check()
        v.addWidget(_sep())

        self._chk_flatpak = QCheckBox(tr("settings_show_flatpak"))
        self._chk_flatpak.setChecked(app_settings.get_bool("show_flatpak"))
        self._chk_flatpak.setVisible(show_flatpak())

        for chk in (self._chk_flatpak,):
            v.addWidget(chk)

        self._chk_dev_pkgs = QCheckBox(tr("settings_show_dev_packages"))
        self._chk_dev_pkgs.setChecked(app_settings.get_bool("show_dev_packages"))
        v.addWidget(self._chk_dev_pkgs)

        self._chk_omit_multilib = QCheckBox(tr("settings_omit_multilib"))
        self._chk_omit_multilib.setChecked(app_settings.get_bool("omit_multilib"))
        v.addWidget(self._chk_omit_multilib)

        v.addWidget(_sep())

        # Flatpak remotes: instalar (registrar) cualquiera de los 3
        # repositorios más comunes. Antes esto era solo una preferencia
        # sin efecto real; ahora cada botón ejecuta `flatpak remote-add`.
        self._flatpak_remote_lbl = _section_label(tr("settings_flatpak_remote"))
        self._flatpak_remote_lbl.setVisible(show_flatpak())
        v.addWidget(self._flatpak_remote_lbl)

        self._remote_rows: dict[str, dict] = {}
        self._remote_widgets_container = QWidget()
        remote_v = QVBoxLayout(self._remote_widgets_container)
        remote_v.setContentsMargins(0, 0, 0, 0)
        remote_v.setSpacing(10)

        from backend import flatpak_backend
        try:
            already_added = flatpak_backend.list_remotes()
            self._flatpak_default_remote = (
                flatpak_backend.get_default_remote()
                or app_settings.get("flatpak_default_remote", "")
                or ""
            )
        except Exception:
            already_added = set()
            self._flatpak_default_remote = app_settings.get("flatpak_default_remote", "") or ""

        self._remote_default_group = QButtonGroup(self)
        self._remote_default_group.setExclusive(True)
        self._remote_default_group.buttonClicked.connect(self._on_default_remote_clicked)

        for key, info in flatpak_backend.KNOWN_REMOTES.items():
            row = QHBoxLayout()
            row.setSpacing(10)

            icon_lbl = QLabel()
            icon_lbl.setFixedSize(36, 36)
            icon_path = (
                Path(__file__).resolve().parent.parent
                / "resources" / "icons" / info.get("icon", "")
            )
            if icon_path.exists():
                icon_lbl.setPixmap(QIcon(str(icon_path)).pixmap(32, 32))
            row.addWidget(icon_lbl)

            text_col = QVBoxLayout()
            text_col.setSpacing(2)
            remote_name = tr(info["name_key"])
            name_lbl = QLabel(remote_name)
            f = name_lbl.font()
            f.setBold(True)
            name_lbl.setFont(f)
            text_col.addWidget(name_lbl)
            desc_lbl = QLabel(tr(info["desc_key"]))
            desc_lbl.setObjectName("sectionSub")
            desc_lbl.setWordWrap(True)
            text_col.addWidget(desc_lbl)
            row.addLayout(text_col, stretch=1)

            status_lbl = QLabel()
            status_lbl.setObjectName("sectionSub")
            row.addWidget(status_lbl)

            default_btn = QRadioButton(tr("settings_flatpak_remote_default"))
            default_btn.setEnabled(key in already_added)
            default_btn.setChecked(key in already_added and key == self._flatpak_default_remote)
            default_btn.setProperty("remote_key", key)
            default_btn.setVisible(len(already_added & set(flatpak_backend.KNOWN_REMOTES)) > 1)
            self._remote_default_group.addButton(default_btn)
            row.addWidget(default_btn)

            action_btn = InstallButton(tr("settings_flatpak_remote_add"))
            action_btn.setMinimumWidth(0)
            action_btn.clicked.connect(lambda _checked, k=key: self._on_toggle_remote(k))
            row.addWidget(action_btn)

            remote_v.addLayout(row)

            self._remote_rows[key] = {
                "status_lbl": status_lbl, "btn": action_btn,
                "default_btn": default_btn,
                "label": remote_name,
            }
            self._set_remote_row_state(key, key in already_added)

        self._remote_widgets_container.setVisible(show_flatpak())
        v.addWidget(self._remote_widgets_container)

        self._flatpak_sep = _sep()
        self._flatpak_sep.setVisible(show_flatpak())
        v.addWidget(self._flatpak_sep)

        # Ancla el contenido de la pestaña "Paquetes" arriba: sin este
        # stretch, QVBoxLayout reparte el espacio sobrante entre los
        # widgets y las opciones terminan estiradas verticalmente en vez
        # de quedar compactas en la parte superior (igual que general_v).
        v.addStretch()

        # Estado de actualizaciones (punto de color en la barra lateral + aviso en la página)
        v = general_v
        v.addWidget(_section_label(tr("settings_update_status_section")))

        self._chk_update_status = QCheckBox(tr("settings_show_update_status"))
        self._chk_update_status.setChecked(app_settings.get_bool("show_update_status"))
        v.addWidget(self._chk_update_status)

        v.addWidget(_sep())

        # Personalización de la tienda: pestaña propia (disposición, barra
        # de navegación, etiquetas y categorías).
        store_page = QWidget()
        store_scroll = QScrollArea()
        store_scroll.setWidgetResizable(True)
        store_scroll.setFrameShape(QFrame.NoFrame)
        store_content = QWidget()
        store_v = QVBoxLayout(store_content)
        store_v.setContentsMargins(32, 28, 32, 28)
        store_v.setSpacing(16)
        store_scroll.setWidget(store_content)
        store_page_layout = QVBoxLayout(store_page)
        store_page_layout.setContentsMargins(0, 0, 0, 0)
        store_page_layout.addWidget(store_scroll)
        v = store_v
        v.addWidget(_section_label(tr("settings_layout_section")))
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel(tr("settings_layout_preset")))
        self._preset_combo = QComboBox()
        self._preset_combo.setObjectName("settingsCombo")
        for name in nav_layout.PRESET_ORDER:
            self._preset_combo.addItem(tr(f"layout_preset_{name}"), name)
        self._preset_combo.addItem(tr("layout_preset_custom"), "custom")
        preset_row.addWidget(self._preset_combo)
        preset_row.addStretch()
        v.addLayout(preset_row)

        pos_row = QHBoxLayout()
        pos_row.addWidget(QLabel(tr("settings_nav_position")))
        self._nav_pos_combo = QComboBox()
        self._nav_pos_combo.setObjectName("settingsCombo")
        for key in ("top", "left", "right", "bottom"):
            self._nav_pos_combo.addItem(tr(f"settings_nav_pos_{key}"), key)
        idx = self._nav_pos_combo.findData(app_settings.get("nav_position", "top"))
        self._nav_pos_combo.setCurrentIndex(max(idx, 0))
        pos_row.addWidget(self._nav_pos_combo)
        pos_row.addStretch()
        v.addLayout(pos_row)

        self._chk_nav_labels = QCheckBox(tr("settings_nav_show_labels"))
        self._chk_nav_labels.setChecked(app_settings.get_bool("nav_labels"))
        v.addWidget(self._chk_nav_labels)

        align_row = QHBoxLayout()
        align_row.addWidget(QLabel(tr("settings_nav_align")))
        self._nav_align_combo = QComboBox()
        self._nav_align_combo.setObjectName("settingsCombo")
        for key in ("center", "left"):
            self._nav_align_combo.addItem(tr(f"settings_nav_align_{key}"), key)
        align_row.addWidget(self._nav_align_combo)
        align_row.addStretch()
        v.addLayout(align_row)

        cat_row = QHBoxLayout()
        cat_row.addWidget(QLabel(tr("settings_cat_mode")))
        self._cat_mode_combo = QComboBox()
        self._cat_mode_combo.setObjectName("settingsCombo")
        for key in ("home", "nav", "bottom", "side"):
            self._cat_mode_combo.addItem(tr(f"settings_cat_mode_{key}"), key)
        cidx = self._cat_mode_combo.findData(app_settings.get("cat_nav_mode", "home"))
        self._cat_mode_combo.setCurrentIndex(max(cidx, 0))
        cat_row.addWidget(self._cat_mode_combo)
        cat_row.addStretch()
        v.addLayout(cat_row)

        catbar_row = QHBoxLayout()
        catbar_row.addWidget(QLabel(tr("settings_cat_bar_icons")))
        self._cat_bar_icons_combo = QComboBox()
        self._cat_bar_icons_combo.setObjectName("settingsCombo")
        for key in ("off", "on", "auto"):
            self._cat_bar_icons_combo.addItem(tr(f"settings_cat_bar_icons_{key}"), key)
        catbar_row.addWidget(self._cat_bar_icons_combo)
        catbar_row.addStretch()
        v.addLayout(catbar_row)

        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel(tr("settings_nav_scale")))
        self._nav_scale_combo = QComboBox()
        self._nav_scale_combo.setObjectName("settingsCombo")
        for sc in ("1", "1.25", "1.5", "1.75", "2"):
            self._nav_scale_combo.addItem(f"{sc}x", sc)
        sidx = self._nav_scale_combo.findData(app_settings.get("nav_scale", "1"))
        self._nav_scale_combo.setCurrentIndex(max(sidx, 0))
        # Solo disponible sin etiquetas; con etiquetas la barra es 1x.
        self._nav_scale_combo.setEnabled(not self._chk_nav_labels.isChecked())
        scale_row.addWidget(self._nav_scale_combo)
        scale_row.addStretch()
        v.addLayout(scale_row)

        self._sync_layout_widgets()

        layout_hint = QLabel(tr("settings_layout_hint"))
        layout_hint.setObjectName("sectionSub")
        layout_hint.setWordWrap(True)
        v.addWidget(layout_hint)
        v.addStretch()
        v = general_v

        # Comportamiento general
        v.addWidget(_section_label(tr("settings_behavior_section")))

        self._chk_confirm_remove = QCheckBox(tr("settings_confirm_remove"))
        self._chk_confirm_remove.setChecked(app_settings.get_bool("confirm_before_remove"))
        v.addWidget(self._chk_confirm_remove)

        self._chk_confirm_install = QCheckBox(tr("settings_confirm_install"))
        self._chk_confirm_install.setChecked(app_settings.get_bool("confirm_before_install"))
        v.addWidget(self._chk_confirm_install)

        self._chk_check_startup = QCheckBox(tr("settings_check_updates_startup"))
        self._chk_check_startup.setChecked(app_settings.get_bool("check_updates_on_startup"))
        v.addWidget(self._chk_check_startup)

        v.addWidget(_sep())

        # La sección "Vista de paquetes instalados" se quitó: Instaladas
        # ya no ofrece cuadrícula, solo la lista (ver ui/installed_page.py).

        v.addStretch()

        for page in (general_page, store_page, package_page):
            self._tab_pages.addWidget(page)

        # Guardado automático: no hay botón ni línea divisora inferior.
        self._lang_combo.currentIndexChanged.connect(self._on_auto_save)
        self._nav_pos_combo.currentIndexChanged.connect(self._on_auto_save)
        self._chk_nav_labels.toggled.connect(self._on_nav_labels_toggled)
        self._nav_scale_combo.currentIndexChanged.connect(self._on_auto_save)
        self._cat_mode_combo.currentIndexChanged.connect(self._on_auto_save)
        self._nav_align_combo.currentIndexChanged.connect(self._on_auto_save)
        self._cat_bar_icons_combo.currentIndexChanged.connect(self._on_auto_save)
        self._preset_combo.activated.connect(self._on_preset_changed)
        for checkbox in (
            self._chk_flatpak,
            self._chk_dev_pkgs,
            self._chk_omit_multilib,
            self._chk_update_status,
            self._chk_confirm_remove,
            self._chk_confirm_install,
            self._chk_check_startup,
        ):
            checkbox.stateChanged.connect(self._on_auto_save)

    def _select_settings_tab(self, key: str) -> None:
        index = self._tab_keys.get(key)
        if index is not None:
            self._tab_pages.setCurrentIndex(index)

    # Repositorios Flatpak

    def _set_remote_row_state(self, key: str, added: bool, busy: bool = False) -> None:
        row = self._remote_rows.get(key)
        if row is None:
            return
        status_lbl = row["status_lbl"]
        btn = row["btn"]
        default_btn = row["default_btn"]
        if busy:
            status_lbl.setText(tr("settings_flatpak_remote_adding"))
            btn.setEnabled(False)
            default_btn.setEnabled(False)
        elif added:
            # Un solo estado visible: no repetir "Añadido" en la etiqueta y
            # en el botón, ni añadir checks o iconos de confirmación.
            status_lbl.setText("")
            btn.setEnabled(True)
            btn.setText(tr("settings_flatpak_remote_remove"))
            default_btn.setEnabled(True)
        else:
            status_lbl.setText("")
            btn.setEnabled(True)
            btn.setText(tr("settings_flatpak_remote_add"))
            default_btn.setEnabled(False)
            default_btn.setChecked(False)

    def _on_default_remote_clicked(self, button) -> None:
        key = str(button.property("remote_key") or "")
        if not key:
            return
        # Algunas versiones de Flatpak no soportan remote-modify --default.
        # El predeterminado se aplica al construir el comando de instalación.
        self._flatpak_default_remote = key
        app_settings.set_value("flatpak_default_remote", key)
        app_settings.save()

    def _on_toggle_remote(self, key: str) -> None:
        row = self._remote_rows.get(key)
        if row is None:
            return
        from backend import flatpak_backend
        if key in flatpak_backend.list_remotes():
            self._on_remove_remote(key)
        else:
            self._on_add_remote(key)

    def _on_remove_remote(self, key: str) -> None:
        row = self._remote_rows.get(key)
        if row is None or (key, "remove") in self._remote_action_workers:
            return
        answer = QMessageBox.question(
            self,
            tr("settings_flatpak_remote_remove_title"),
            tr("settings_flatpak_remote_remove_body", name=row["label"]),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._set_remote_row_state(key, added=True, busy=True)
        worker = _RemoteActionWorker(key, "remove", parent=self)
        worker.finished_.connect(self._on_remote_action_finished)
        self._remote_action_workers[(key, "remove")] = worker
        worker.start()

    def _refresh_default_visibility(self) -> None:
        from backend import flatpak_backend
        available = len(flatpak_backend.list_remotes() & set(flatpak_backend.KNOWN_REMOTES))
        visible = available > 1
        for row in self._remote_rows.values():
            row["default_btn"].setVisible(visible)
            if not visible:
                row["default_btn"].setChecked(False)

    def _on_add_remote(self, key: str) -> None:
        if key in self._remote_workers:
            return  # ya en curso
        self._set_remote_row_state(key, added=False, busy=True)

        worker = _RemoteAddWorker(key, parent=self)
        worker.finished_.connect(self._on_remote_add_finished)
        self._remote_workers[key] = worker
        worker.start()

    def _on_remote_action_finished(self, key: str, action: str, ok: bool, message: str) -> None:
        self._remote_action_workers.pop((key, action), None)
        if ok and action == "remove":
            self._set_remote_row_state(key, added=False)
            self._refresh_default_visibility()
            if self._flatpak_default_remote == key:
                self._flatpak_default_remote = ""
                app_settings.set_value("flatpak_default_remote", "")
                app_settings.save()
            return
        if action == "remove":
            self._set_remote_row_state(key, added=True)
        for candidate in self._remote_default_group.buttons():
            candidate.setEnabled(True)
        QMessageBox.warning(
            self,
            tr("settings_flatpak_remote_error_title"),
            tr("settings_flatpak_remote_error_body", error=message),
        )

    def _on_remote_add_finished(self, key: str, ok: bool, message: str) -> None:
        self._remote_workers.pop(key, None)
        if ok:
            self._set_remote_row_state(key, added=True)
            self._refresh_default_visibility()
            if not self._flatpak_restart_notice_shown:
                self._flatpak_restart_notice_shown = True
                QMessageBox.information(
                    self,
                    tr("settings_flatpak_restart_title"),
                    tr("settings_flatpak_restart_body"),
                )
        else:
            self._set_remote_row_state(key, added=False)
            self._refresh_default_visibility()
            QMessageBox.warning(
                self,
                tr("settings_flatpak_remote_error_title"),
                tr("settings_flatpak_remote_error_body", error=message),
            )

    def _on_nav_labels_toggled(self, checked: bool) -> None:
        """Con etiquetas la barra se ve a 1x y el selector se desactiva (la escala elegida se conserva)."""
        self._nav_scale_combo.setEnabled(not checked)
        self._on_save()

    def _sync_layout_widgets(self) -> None:
        cur = nav_layout.current()
        pairs = ((self._nav_pos_combo, cur["nav_position"]),
                 (self._nav_align_combo, cur["nav_align"]),
                 (self._cat_mode_combo, cur["cat_nav_mode"]),
                 (self._cat_bar_icons_combo, cur["cat_bar_icons"]),
                 (self._preset_combo, nav_layout.detect()))
        for combo, value in pairs:
            combo.blockSignals(True)
            combo.setCurrentIndex(max(combo.findData(value), 0))
            combo.blockSignals(False)
        self._chk_nav_labels.blockSignals(True)
        self._chk_nav_labels.setChecked(cur["nav_labels"])
        self._chk_nav_labels.blockSignals(False)
        self._nav_align_combo.setEnabled(cur["nav_position"] in ("top", "bottom"))
        self._cat_bar_icons_combo.setEnabled(cur["cat_nav_mode"] == "bottom")
        self._nav_scale_combo.setEnabled(not cur["nav_labels"])

    def _on_preset_changed(self, *_args) -> None:
        name = self._preset_combo.currentData()
        if name in nav_layout.PRESETS:
            nav_layout.apply(nav_layout.PRESETS[name])
            self._sync_layout_widgets()
            self.layout_changed.emit()

    def _on_auto_save(self, *_args) -> None:
        self._on_save()

    def _on_package_engine_changed(self, *_args) -> None:
        if getattr(self, "_package_engine_hint", None) is not None:
            key = ("settings_package_engine_hint_fpm"
                   if self._package_engine_combo.currentData() == "fpm"
                   else "settings_package_engine_hint_native")
            self._package_engine_hint.setText(tr(key))
        self._on_save()

    def _on_mirror_status_ready(self, status) -> None:
        if not isinstance(status, dict):
            self._mirror_status_lbl.setText(tr("settings_void_fallback_unavailable"))
            return
        if status.get("fallback_enabled") is True:
            count = len(status.get("fallback_urls", []))
            self._mirror_status_lbl.setText(tr("settings_void_fallback_active", count=count))
        else:
            self._mirror_status_lbl.setText(tr("settings_void_fallback_inactive"))

    def _start_am_fusion_status_check(self) -> None:
        worker = _AMFusionStatusWorker(self)
        worker.finished_.connect(self._on_am_fusion_status_ready)
        self._am_fusion_status_worker = worker
        self._am_fusion_btn.setEnabled(False)
        worker.start()

    def _on_am_fusion_status_ready(self, status) -> None:
        if not isinstance(status, dict) or not status.get("available"):
            self._am_fusion_status_lbl.setText(tr("settings_am_fusion_unavailable"))
            self._am_fusion_btn.setEnabled(False)
            return
        enabled = bool(status.get("enabled"))
        self._am_fusion_enabled = enabled
        key = "settings_am_fusion_active" if enabled else "settings_am_fusion_disabled"
        self._am_fusion_status_lbl.setText(tr(key))
        # Solo "Instalar / Desinstalar am-pack": el origen ya lo explica la descripción.
        self._am_fusion_btn.setText(tr("settings_am_fusion_uninstall" if enabled
                                       else "settings_am_fusion_install"))
        self._am_fusion_btn.setEnabled(self._am_fusion_install_worker is None
                                       and self._am_fusion_uninstall_worker is None)

    def _on_am_fusion_button(self) -> None:
        if self._am_fusion_enabled:
            self._on_uninstall_am_fusion()
        else:
            self._on_install_am_fusion()

    def _on_uninstall_am_fusion(self) -> None:
        if self._am_fusion_uninstall_worker is not None:
            return
        answer = QMessageBox.question(
            self,
            tr("settings_am_fusion_section"),
            tr("settings_am_fusion_uninstall_confirm"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._am_fusion_status_lbl.setText(tr("settings_am_fusion_uninstalling"))
        self._am_fusion_btn.setEnabled(False)
        worker = _AMFusionUninstallWorker(self)
        worker.finished_.connect(self._on_am_fusion_uninstall_finished)
        self._am_fusion_uninstall_worker = worker
        worker.start()

    def _on_am_fusion_uninstall_finished(self, ok: bool, message: str) -> None:
        self._am_fusion_uninstall_worker = None
        if ok:
            try:
                from core import search_cache
                search_cache.invalidate("appimage:am-FUSION")
                search_cache.invalidate("xbps:fpm")
            except Exception:
                pass
            self.sources_changed.emit()
        self._start_am_fusion_status_check()
        if not ok:
            QMessageBox.warning(
                self,
                tr("settings_am_fusion_uninstall_error_title"),
                f"{tr('settings_am_fusion_uninstall_failed')}\n\n{message}",
            )

    def _on_install_am_fusion(self) -> None:
        worker = self._am_fusion_install_worker
        if worker is not None and worker.isRunning():
            return
        answer = QMessageBox.question(
            self,
            tr("settings_am_fusion_section"),
            tr("settings_am_fusion_confirm"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._am_fusion_log_lines.clear()
        self._am_fusion_status_lbl.setText(tr("settings_am_fusion_installing"))
        self._am_fusion_btn.setEnabled(False)
        worker = _AMFusionInstallWorker(self)
        worker.progress_.connect(self._on_am_fusion_install_progress)
        worker.finished_.connect(self._on_am_fusion_install_finished)
        self._am_fusion_install_worker = worker
        worker.start()

    def _on_am_fusion_install_progress(self, message: str) -> None:
        clean = _ANSI_ESCAPE_RE.sub("", message).strip()
        if clean:
            self._am_fusion_log_lines.append(clean)
            self._am_fusion_log_lines = self._am_fusion_log_lines[-12:]
            self._am_fusion_status_lbl.setText("\n".join(self._am_fusion_log_lines))

    def _on_am_fusion_install_finished(self, ok: bool, message: str) -> None:
        self._am_fusion_install_worker = None
        if ok:
            try:
                from core import search_cache
                search_cache.invalidate("appimage:am-FUSION")
                search_cache.invalidate("xbps:fpm")
            except Exception:
                pass
            self.sources_changed.emit()
        self._start_am_fusion_status_check()
        if not ok:
            QMessageBox.warning(
                self,
                tr("settings_am_fusion_error_title"),
                f"{tr('settings_am_fusion_failed')}\n\n{message}",
            )

    def _on_save(self):
        new_lang = self._lang_combo.currentData()
        lang_changed = (new_lang != self._original_lang)

        # Guardar todo
        app_settings.set_value("language", new_lang)
        app_settings.set_bool("show_flatpak", self._chk_flatpak.isChecked())
        app_settings.set_bool("show_dev_packages", self._chk_dev_pkgs.isChecked())
        app_settings.set_bool("omit_multilib", self._chk_omit_multilib.isChecked())
        app_settings.set_bool("show_update_status", self._chk_update_status.isChecked())
        nav_layout.apply({
            "nav_position": self._nav_pos_combo.currentData() or "top",
            "nav_labels": self._chk_nav_labels.isChecked(),
            "nav_align": self._nav_align_combo.currentData() or "center",
            "cat_nav_mode": self._cat_mode_combo.currentData() or "home",
            "cat_bar_icons": self._cat_bar_icons_combo.currentData() or "off",
        })
        self._sync_layout_widgets()
        app_settings.set_value("nav_scale", self._nav_scale_combo.currentData() or "1")
        app_settings.set_bool("confirm_before_remove", self._chk_confirm_remove.isChecked())
        app_settings.set_bool("confirm_before_install", self._chk_confirm_install.isChecked())
        app_settings.set_bool("check_updates_on_startup", self._chk_check_startup.isChecked())
        app_settings.set_value(
            "package_engine", self._package_engine_combo.currentData() or "yelena-buddies"
        )
        # InstalledPage persiste la vista; XBPS se muestra si está disponible.
        app_settings.set_bool("show_xbps", show_xbps())
        app_settings.save()

        try:
            from core import search_cache
            search_cache.invalidate("xbps:fpm")
            search_cache.invalidate("xbps:yelena-buddies")
        except Exception:
            pass

        # Emitir señal de fuentes aunque no haya reinicio
        self.sources_changed.emit()
        self.layout_changed.emit()

        if lang_changed:
            self._ask_restart(new_lang)
        else:
            # Sin cambio de idioma: aplicar y guardar inmediatamente.
            set_language(new_lang)
            self.language_changed.emit(new_lang)

    def _ask_restart(self, new_lang: str) -> None:
        """
        Muestra un diálogo preguntando si reiniciar ahora (idioma y/o tema
        cambiaron). Si acepta: reinicia app + applet. Si cancela: aplica lo
        que se pueda en caliente (idioma siempre; tema solo si no requiere
        recargar QStyle) y muestra "Guardado".
        """
        dlg = QMessageBox(self)
        dlg.setWindowTitle(tr("settings_restart_title"))
        dlg.setText(tr("settings_restart_body"))
        dlg.setIcon(QMessageBox.Question)

        btn_now = dlg.addButton(tr("settings_restart_btn"), QMessageBox.AcceptRole)
        dlg.addButton(tr("settings_later_btn"), QMessageBox.RejectRole)
        dlg.setDefaultButton(btn_now)

        dlg.exec()
        clicked = dlg.clickedButton()

        if clicked is btn_now:
            # Reiniciar app completa (y applet)
            _restart_app()
        else:
            # Aplicar en caliente lo mejor posible y notificar
            set_language(new_lang)
            self._original_lang = new_lang
            self.language_changed.emit(new_lang)
            # Reiniciar el applet de todas formas para que recoja el nuevo idioma
            _restart_applet()
