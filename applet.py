#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Yelena Software tray applet.

The applet is deliberately a thin client: it owns one timer, one tray menu and
at most one isolated update-check process. It never performs package-manager
work in the Qt event loop and never marks an update check as a system update.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))

from PySide6.QtCore import QLocale, QObject, QSize, QTimer, QTime, Signal, Slot
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel,
    QMenu, QMessageBox, QPushButton, QSystemTrayIcon, QTimeEdit, QVBoxLayout,
    QWidget,
)

try:
    from core.i18n import tr, set_language, detect_system_language
    from core.settings import load_config, save_config
except Exception:
    def tr(key: str, *args, **kwargs) -> str:
        text = {
            "applet_open": "Abrir Yelena Software",
            "applet_check_now": "Buscar actualizaciones",
            "applet_quick_update": "Actualizar…",
            "applet_settings": "Configurar comprobaciones…",
            "applet_quit": "Salir del applet",
            "applet_updating_title": "Actualización en curso",
            "applet_updating_body": "Ya hay una actualización en ejecución.",
            "updates_available": "{0} actualizaciones disponibles",
            "status_system_updated": "El sistema está al día",
            "updates_found_notif_title": "Actualizaciones disponibles",
            "updates_found_notif_body": "{0} paquetes pueden actualizarse",
            "no_updates_notif_title": "El sistema está al día",
            "error_applet_notif_title": "Error del applet",
            "error_applet_notif_body": "No se pudieron comprobar las actualizaciones.",
            "config_dialog_title": "Intervalo de comprobación",
            "config_dialog_description": "Buscar actualizaciones cada:",
            "config_dialog_save": "Guardar",
            "config_dialog_cancel": "Cancelar",
            "interval_1h": "Cada hora",
            "interval_2h": "Cada 2 horas",
            "interval_4h": "Cada 4 horas",
            "interval_6h": "Cada 6 horas",
            "interval_12h": "Cada 12 horas",
            "interval_24h": "Cada 24 horas",
            "interval_manual": "Días y hora determinados",
            "config_schedule_days": "Días:",
            "config_schedule_time": "Hora:",
            "config_schedule_need_day": "Selecciona al menos un día.",
            "applet_tooltip_checking": "Buscando actualizaciones…",
            "settings_update_status_section": "Actualizaciones",
            "status_error_title": "No se pudo comprobar",
            "config_dialog_saved_title": "Guardado",
            "config_schedule_saved_body": "Próxima comprobación: {when}",
            "config_dialog_saved_body": "Se comprobará cada {0} segundos.",
        }.get(key, key)
        try:
            return text.format(*args, **kwargs)
        except Exception:
            return text

    def set_language(_language: str) -> None:
        pass

    def detect_system_language() -> str:
        return "es"

    def load_config() -> dict:
        return {}

    def save_config(_config: dict) -> None:
        pass

from backend.applet_protocol import decode_worker_result
from backend.update_activity import consume_update_result, is_system_update_active

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("yl-soft-applet")

_CONFIG_DIR = Path.home() / ".config" / "yl-soft"
_APPLET_CONFIG = _CONFIG_DIR / "applet_config.json"
_INSTANCE_LOCK = _CONFIG_DIR / "applet.lock"
_PID_FILE = _CONFIG_DIR / "applet.pid"
_ICON_ROOT = _ROOT / "resources" / "icons" / "applet"
_WORKER_SCRIPT = _ROOT / "backend" / "applet_check_worker.py"
_IPC_SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "yl-soft.sock"
_STORE_SCRIPT = _ROOT / "main.py"
_CHECK_TIMEOUT_SECONDS = 120
_DEFAULT_SCHEDULE_TIME = "09:00"
_INTERVALS = (
    (3600, "interval_1h"),
    (7200, "interval_2h"),
    (14400, "interval_4h"),
    (21600, "interval_6h"),
    (43200, "interval_12h"),
    (86400, "interval_24h"),
)
_STATES = ("idle", "checking", "pending", "error", "updating")


def _desktop_tokens() -> set[str]:
    tokens: set[str] = set()
    for key in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "XDG_SESSION_DESKTOP"):
        for part in os.environ.get(key, "").lower().replace(";", ":").split(":"):
            part = part.strip()
            if part:
                tokens.add(part)
    return tokens


def _desktop_matches(*names: str) -> bool:
    return any(tok.startswith(name) for tok in _desktop_tokens() for name in names)


def _is_gnome() -> bool:
    return _desktop_matches("gnome")


# Escritorios cuya bandeja solo existe vía StatusNotifierItem (extensión/applet):
# GNOME (AppIndicator), Budgie, Pantheon, Unity, COSMIC.
_SNI_ONLY_DESKTOPS = ("gnome", "budgie", "pantheon", "unity", "cosmic")


def _needs_status_notifier() -> bool:
    return _desktop_matches(*_SNI_ONLY_DESKTOPS)


def _has_status_notifier_watcher() -> bool:
    """¿Hay alguien con el nombre org.kde.StatusNotifierWatcher en el bus de sesión?

    En GNOME lo registra la extensión AppIndicator (no lo hace GNOME Shell).
    Se consulta por QtDBus (instantáneo); dbus-send queda como respaldo."""
    try:
        from PySide6.QtDBus import QDBusConnection
        bus = QDBusConnection.sessionBus()
        if bus.isConnected():
            reply = bus.interface().isServiceRegistered("org.kde.StatusNotifierWatcher")
            return bool(reply.value())
    except Exception:
        pass
    try:
        result = subprocess.run(
            ["dbus-send", "--session", "--dest=org.freedesktop.DBus",
             "--type=method_call", "--print-reply", "/org/freedesktop/DBus",
             "org.freedesktop.DBus.NameHasOwner",
             "string:org.kde.StatusNotifierWatcher"],
            capture_output=True, text=True, timeout=1.5,
        )
        return "boolean true" in result.stdout.lower()
    except Exception:
        return False


# UUIDs de extensiones de GNOME Shell que aportan el watcher StatusNotifier.
_GNOME_TRAY_EXTENSIONS = (
    "appindicatorsupport@rgcjonas.gmail.com",   # ubuntu/gnome-shell-extension-appindicator
    "status-tray@keithvassallo.com",
)


def _gnome_tray_extension_state() -> str:
    """'enabled' | 'disabled' | 'missing' | 'unknown' para las extensiones de bandeja.

    OJO: gnome-shell-extensions (las extensiones oficiales: Workspace Indicator,
    Apps Menu…) NO incluye soporte de bandeja; viene de AppIndicator."""
    dirs = [Path.home() / ".local/share/gnome-shell/extensions"]
    for base in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":"):
        if base:
            dirs.append(Path(base) / "gnome-shell" / "extensions")
    installed = [u for u in _GNOME_TRAY_EXTENSIONS
                 if any((d / u / "metadata.json").is_file() for d in dirs)]
    if not installed:
        return "missing"
    try:
        out = subprocess.run(["gnome-extensions", "list", "--enabled"],
                             capture_output=True, text=True, timeout=3).stdout.split()
    except Exception:
        return "unknown"
    return "enabled" if any(u in out for u in installed) else "disabled"


def _gnome_tray_hint() -> str:
    state = _gnome_tray_extension_state() if _is_gnome() else "unknown"
    if state == "missing":
        return ("GNOME no trae bandeja: instala la extensión AppIndicator "
                "(gnome-shell-extension-appindicator) y actívala.")
    if state == "disabled":
        return ("La extensión AppIndicator está instalada pero desactivada: "
                "actívala con «gnome-extensions enable "
                "appindicatorsupport@rgcjonas.gmail.com».")
    return "El applet funciona sin icono de bandeja."


def _tray_actually_usable() -> bool:
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return False
    return not _needs_status_notifier() or _has_status_notifier_watcher()


def _palette_is_dark() -> Optional[bool]:
    """True si el tema Qt/GTK activo es oscuro; None si no se puede saber."""
    gtk_theme = os.environ.get("GTK_THEME", "").lower()
    if gtk_theme.endswith(":dark") or "-dark" in gtk_theme:
        return True
    try:
        app = QApplication.instance()
        if app is not None:
            scheme = app.styleHints().colorScheme()
            from PySide6.QtCore import Qt
            if scheme == Qt.ColorScheme.Dark:
                return True
            if scheme == Qt.ColorScheme.Light:
                return False
            palette = app.palette()
            return palette.window().color().lightness() < 128
    except Exception:
        pass
    return None


def _detect_icon_variant() -> str:
    """'dark' = trazos claros (panel oscuro); 'light' = trazos oscuros (panel claro)."""
    forced = os.environ.get("YL_SOFT_TRAY_ICON", "").strip().lower()
    if forced in ("light", "dark"):
        return forced
    # La barra superior de GNOME/Budgie/Pantheon/COSMIC es siempre oscura.
    if _desktop_matches("gnome", "budgie", "pantheon", "cosmic"):
        return "dark"
    dark = _palette_is_dark()
    if dark is None:
        return "light"
    return "dark" if dark else "light"


def _icon_path(name: str) -> Optional[Path]:
    for variant in (_detect_icon_variant(), "light", "dark"):
        path = _ICON_ROOT / variant / f"{name}.svg"
        if path.is_file():
            return path
    return None


_FALLBACK_THEME_ICONS = {
    "idle": ("yl-soft", "software-update-available", "system-software-install"),
    "checking": ("view-refresh", "system-search"),
    "pending": ("software-update-available", "system-software-update"),
    "error": ("dialog-error", "dialog-warning"),
    "updating": ("system-software-update", "view-refresh"),
}


_TRAY_SIZES = (16, 22, 24, 32, 48, 64)


def _rasterized(path: Path) -> QIcon:
    """QIcon con píxeles ya dibujados en varios tamaños.

    Los paneles StatusNotifier personalizados leen IconPixmap y no siempre
    saben rasterizar un SVG por su cuenta; así nunca llegan iconos vacíos."""
    source = QIcon(str(path))
    icon = QIcon()
    for size in _TRAY_SIZES:
        for scale in (1, 2):
            pixmap = source.pixmap(QSize(size * scale, size * scale))
            if pixmap.isNull():
                continue
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap)
    return icon


def _icon(name: str) -> QIcon:
    path = _icon_path(name)
    if path:
        icon = _rasterized(path)
        if not icon.isNull() and not icon.pixmap(22, 22).isNull():
            return icon
        logger.warning("Qt no pudo dibujar %s (¿falta el plugin SVG de Qt6?)", path)
    else:
        logger.warning("No se encontró el icono '%s' en %s", name, _ICON_ROOT)
    for theme_name in _FALLBACK_THEME_ICONS.get(name, ()) + ("software-update-available",):
        themed = QIcon.fromTheme(theme_name)
        if not themed.isNull():
            return themed
    # Último recurso: un cuadrado sólido visible, nunca un icono vacío.
    pixmap = QPixmap(32, 32)
    from PySide6.QtGui import QColor
    pixmap.fill(QColor("#9b59d0"))
    return QIcon(pixmap)


def _menu_icon(svg_name: str, theme_names: tuple[str, ...]) -> QIcon:
    """Icono de menú: del tema del escritorio si existe; si no, el SVG propio.

    El menú sigue la paleta de la aplicación, no la del panel, así que la
    variante del SVG se elige por la paleta Qt y no por el escritorio."""
    for theme_name in theme_names:
        icon = QIcon.fromTheme(theme_name)
        if not icon.isNull():
            return icon
    variant = "dark" if _palette_is_dark() else "light"
    for candidate in (variant, "light", "dark"):
        path = _ICON_ROOT / candidate / f"{svg_name}.svg"
        if path.is_file():
            return QIcon(str(path))
    return QIcon()


def _set_tray_icon_state(tray: QSystemTrayIcon, state: str, tooltip: str) -> None:
    tray.setIcon(_icon(state if state in _STATES else "idle"))
    tray.setToolTip(tooltip[:127])


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour_text, minute_text = str(value).split(":")[:2]
        hour, minute = int(hour_text), int(minute_text)
        if 0 <= hour < 24 and 0 <= minute < 60:
            return hour, minute
    except (ValueError, TypeError):
        pass
    hour_text, minute_text = _DEFAULT_SCHEDULE_TIME.split(":")
    return int(hour_text), int(minute_text)


def _normalize_days(days) -> list[int]:
    try:
        valid = sorted({int(day) for day in days if 0 <= int(day) <= 6})
    except (TypeError, ValueError):
        valid = []
    return valid or list(range(7))


def next_scheduled_run(now: datetime, days, hhmm: str) -> datetime:
    chosen_days = _normalize_days(days)
    hour, minute = _parse_hhmm(hhmm)
    for offset in range(8):
        candidate = (now + timedelta(days=offset)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if candidate > now and candidate.weekday() in chosen_days:
            return candidate
    return now + timedelta(days=1)


def _read_applet_config() -> dict:
    try:
        value = json.loads(_APPLET_CONFIG.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_applet_config(config: dict) -> None:
    try:
        _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        temporary = _APPLET_CONFIG.with_suffix(".tmp")
        temporary.write_text(json.dumps(config, indent=2), encoding="utf-8")
        temporary.replace(_APPLET_CONFIG)
    except OSError as exc:
        logger.warning("Could not save applet config: %s", exc)


class _ConfigDialog(QDialog):
    """Small interval/schedule dialog; no background work runs inside it."""

    def __init__(self, interval: int, mode: str, days, schedule_time: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("config_dialog_title"))
        self.setMinimumWidth(340)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(tr("config_dialog_description")))
        self._mode = QComboBox()
        for seconds, key in _INTERVALS:
            self._mode.addItem(tr(key), seconds)
        self._mode.addItem(tr("interval_manual"), 0)
        selected = next((idx for idx, (seconds, _) in enumerate(_INTERVALS)
                         if seconds == interval), 2)
        self._mode.setCurrentIndex(len(_INTERVALS) if mode == "schedule" else selected)
        root.addWidget(self._mode)

        self._schedule = QWidget()
        schedule_layout = QVBoxLayout(self._schedule)
        schedule_layout.setContentsMargins(0, 0, 0, 0)
        schedule_layout.addWidget(QLabel(tr("config_schedule_days")))
        days_layout = QHBoxLayout()
        selected_days = set(_normalize_days(days))
        locale = QLocale()
        self._day_checks: list[QCheckBox] = []
        for index in range(7):
            check = QCheckBox(locale.dayName(index + 1, QLocale.FormatType.ShortFormat))
            check.setChecked(index in selected_days)
            self._day_checks.append(check)
            days_layout.addWidget(check)
        schedule_layout.addLayout(days_layout)
        time_layout = QHBoxLayout()
        time_layout.addWidget(QLabel(tr("config_schedule_time")))
        self._time = QTimeEdit()
        self._time.setDisplayFormat("HH:mm")
        hour, minute = _parse_hhmm(schedule_time)
        self._time.setTime(QTime(hour, minute))
        time_layout.addWidget(self._time)
        schedule_layout.addLayout(time_layout)
        self._day_error = QLabel(tr("config_schedule_need_day"))
        self._day_error.hide()
        schedule_layout.addWidget(self._day_error)
        root.addWidget(self._schedule)
        self._mode.currentIndexChanged.connect(self._sync_schedule_visibility)
        self._sync_schedule_visibility()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("config_dialog_cancel"))
        save = QPushButton(tr("config_dialog_save"))
        save.setDefault(True)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._accept_if_valid)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        root.addLayout(buttons)

    def _sync_schedule_visibility(self, *_args) -> None:
        self._schedule.setVisible(self._mode.currentData() == 0)

    def _accept_if_valid(self) -> None:
        if self._mode.currentData() == 0 and not any(box.isChecked() for box in self._day_checks):
            self._day_error.show()
            return
        self.accept()

    def values(self) -> dict:
        schedule = self._mode.currentData() == 0
        return {
            "update_interval_seconds": self._mode.currentData() or 14400,
            "update_mode": "schedule" if schedule else "interval",
            "schedule_days": [i for i, box in enumerate(self._day_checks) if box.isChecked()],
            "schedule_time": self._time.time().toString("HH:mm"),
        }


class _Signals(QObject):
    check_finished = Signal(int, bool, object, str)


class YelenaApplet:
    """Single-state tray controller with an isolated, bounded check worker."""

    def __init__(self, app: QApplication, background_mode: bool = False):
        self.app = app
        self.background_mode = background_mode
        self._shutting_down = False
        self._check_running = False
        self._generation = 0
        self._worker_thread: Optional[threading.Thread] = None
        self._worker_process: Optional[subprocess.Popen] = None
        self._worker_lock = threading.Lock()
        self._tray: Optional[QSystemTrayIcon] = None
        self._menu: Optional[QMenu] = None
        self._status_action: Optional[QAction] = None
        self._state = "idle"
        self._was_system_updating = is_system_update_active()
        self._updates: list[dict] = []
        self._count = 0
        self._last_notified_count = -1

        try:
            cfg = load_config()
            language = cfg.get("language", "auto") or "auto"
            set_language(detect_system_language() if language in ("auto", "") else language)
        except Exception as exc:
            logger.debug("Language setup skipped: %s", exc)

        self._config = _read_applet_config()
        try:
            configured_interval = int(self._config.get("update_interval_seconds", 14400) or 14400)
        except (TypeError, ValueError):
            configured_interval = 14400
        self._interval = max(3600, configured_interval)
        self._mode = self._config.get("update_mode", "interval")
        if self._mode not in ("interval", "schedule"):
            self._mode = "interval"
        self._days = _normalize_days(self._config.get("schedule_days"))
        self._schedule_time = self._config.get("schedule_time", _DEFAULT_SCHEDULE_TIME)
        if background_mode:
            self._mode = "interval"
            self._interval = 12 * 60 * 60

        self._recheck_requested = False
        signal.signal(signal.SIGUSR2, self._on_sigusr2)
        self._signals = _Signals()
        self._signals.check_finished.connect(self._on_check_finished)
        self._load_cached_updates()
        self._setup_tray()

        self._check_timer = QTimer()
        self._check_timer.timeout.connect(self._on_timer)
        self._apply_timer_mode()
        self._check_timer.start()

        self._activity_timer = QTimer()
        self._activity_timer.setInterval(1000)
        self._activity_timer.timeout.connect(self._poll_system_update)
        self._activity_timer.start()

        QTimer.singleShot(1200, lambda: self._start_check(manual=False))

    def _on_sigusr2(self, *_args) -> None:
        self._recheck_requested = True

    def _load_cached_updates(self) -> None:
        try:
            from backend.updates_db import updates_db
            self._updates, self._count = updates_db.load_pending()
        except Exception as exc:
            logger.warning("Could not load cached updates: %s", exc)
            self._updates, self._count = [], 0

    def _tray_retry_tick(self) -> None:
        """La bandeja puede aparecer después del applet (autostart antes que el
        panel/watcher SNI) o desaparecer si el panel se reinicia."""
        if self._shutting_down or self.background_mode:
            return
        if self._tray is None:
            if _tray_actually_usable():
                logger.info("Bandeja disponible; creando icono")
                self._setup_tray(first_try=False)
            return
        if not self._tray.isVisible() and _tray_actually_usable():
            self._tray.setIcon(_icon(self._state if self._state in _STATES else "idle"))
            self._tray.show()

    def _setup_tray(self, first_try: bool = True) -> None:
        if self.background_mode or not _tray_actually_usable():
            if not self.background_mode and first_try:
                logger.warning(
                    "No usable system tray; notifications will use notify-send%s",
                    " (instala la extensión AppIndicator/KStatusNotifierItem)"
                    if _needs_status_notifier() else "")
                self._notify("Yelena Software", _gnome_tray_hint())
                self._tray_retry_timer = QTimer()
                self._tray_retry_timer.setInterval(5000)
                self._tray_retry_timer.timeout.connect(self._tray_retry_tick)
                self._tray_retry_timer.start()
            return
        self._tray = QSystemTrayIcon(_icon("idle"), self.app)
        self._menu = QMenu()
        self._build_menu_actions()
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()
        self._refresh_status()
        logger.info("Bandeja creada: visible=%s, variante=%s, escritorio=%s",
                    self._tray.isVisible(), _detect_icon_variant(),
                    ",".join(sorted(_desktop_tokens())) or "desconocido")
        if getattr(self, "_tray_retry_timer", None) is None:
            self._tray_retry_timer = QTimer()
            self._tray_retry_timer.setInterval(5000)
            self._tray_retry_timer.timeout.connect(self._tray_retry_tick)
            self._tray_retry_timer.start()
        try:
            self.app.styleHints().colorSchemeChanged.connect(self._on_theme_changed)
        except Exception:
            pass

    def _build_menu_actions(self) -> None:
        self._status_action = QAction("", self._menu)
        self._status_action.setEnabled(False)
        self._menu.addAction(self._status_action)
        self._menu.addSeparator()
        self._add_action(tr("applet_open"), self._open_store,
                         _menu_icon("idle", ("yl-soft", "system-software-install", "applications-system")))
        self._add_action(tr("applet_check_now"), lambda: self._start_check(manual=True),
                         _menu_icon("checking", ("view-refresh", "system-search")))
        self._add_action(tr("applet_quick_update"), self._open_store,
                         _menu_icon("pending", ("software-update-available", "system-software-update")))
        self._menu.addSeparator()
        self._add_action(tr("applet_settings"), self._open_settings,
                         _menu_icon("settings", ("preferences-system", "configure", "settings-configure")))
        self._menu.addSeparator()
        self._add_action(tr("applet_quit"), self._quit,
                         _menu_icon("exit", ("application-exit", "exit", "system-shutdown")))
        self._refresh_status()

    def _on_theme_changed(self, *_args) -> None:
        """El usuario cambió entre tema claro y oscuro: recarga iconos."""
        if self._shutting_down or self._tray is None:
            return
        self._refresh_status()
        if self._menu is not None:
            self._menu.clear()
            self._build_menu_actions()

    def _add_action(self, label: str, callback, icon: Optional[QIcon] = None) -> None:
        action = QAction(label, self._menu)
        if icon is not None and not icon.isNull():
            action.setIcon(icon)
        action.triggered.connect(callback)
        self._menu.addAction(action)

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._open_store()

    def _status_text(self) -> str:
        if is_system_update_active():
            state = tr("applet_updating_title")
        elif self._check_running:
            state = tr("applet_tooltip_checking")
        elif self._state == "error":
            state = tr("status_error_title")
        elif self._count:
            state = tr("updates_available").format(self._count)
        else:
            state = tr("status_system_updated")
        return f"{tr('settings_update_status_section')}: {state}"

    def _refresh_status(self) -> None:
        if is_system_update_active():
            self._state = "updating"
        elif self._check_running:
            self._state = "checking"
        elif self._state not in ("error",):
            self._state = "pending" if self._count else "idle"
        text = self._status_text()
        if self._status_action:
            self._status_action.setText(text)
        if self._tray:
            _set_tray_icon_state(self._tray, self._state, text)

    def _poll_system_update(self) -> None:
        if self._shutting_down:
            return
        if self._recheck_requested:
            self._recheck_requested = False
            QTimer.singleShot(1000, lambda: self._start_check(manual=False))
        active = is_system_update_active()
        if self._was_system_updating and not active:
            # Solo se vuelve a comprobar si la actualización terminó bien.
            # Tras un error o una cancelación (p. ej. el usuario cerró el
            # diálogo de contraseña) no hay nada nuevo que buscar: el
            # temporizador normal se encarga de la siguiente comprobación.
            if consume_update_result() is True:
                QTimer.singleShot(1000, lambda: self._start_check(manual=False))
        self._was_system_updating = active
        self._refresh_status()

    def _start_check(self, manual: bool = False) -> None:
        if self._shutting_down or self._check_running:
            return
        if is_system_update_active():
            self._state = "updating"
            self._refresh_status()
            if manual:
                self._notify(tr("applet_updating_title"), tr("applet_updating_body"))
            return

        self._generation += 1
        generation = self._generation
        self._check_running = True
        self._state = "checking"
        self._refresh_status()
        thread = threading.Thread(
            target=self._run_check_process,
            args=(generation,),
            name="yl-soft-applet-check",
            daemon=True,
        )
        self._worker_thread = thread
        thread.start()
        # Si la tienda está abierta, que muestre la búsqueda en Actualizaciones
        # igual que si se hubiera lanzado desde allí.
        self._send_gui_command(b"check-started")

    def _run_check_process(self, generation: int) -> None:
        command = [sys.executable, str(_WORKER_SCRIPT)]
        try:
            with self._worker_lock:
                if self._shutting_down:
                    return
                proc = subprocess.Popen(
                    command,
                    cwd=str(_ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    close_fds=True,
                    start_new_session=True,
                )
                self._worker_process = proc
            try:
                stdout, stderr = proc.communicate(timeout=_CHECK_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                self._terminate_process_group(proc)
                stdout, stderr = proc.communicate()
                self._signals.check_finished.emit(
                    generation, False, [],
                    f"La comprobación excedió {_CHECK_TIMEOUT_SECONDS} segundos.",
                )
                return
            payload = decode_worker_result(stdout)
            if payload is None:
                detail = (stderr or stdout or "El trabajador no devolvió un resultado.").strip()
                self._signals.check_finished.emit(generation, False, [], detail[-2000:])
                return
            self._signals.check_finished.emit(
                generation,
                bool(payload.get("ok")),
                payload.get("updates") if isinstance(payload.get("updates"), list) else [],
                str(payload.get("error") or ""),
            )
        except Exception as exc:
            self._signals.check_finished.emit(generation, False, [], str(exc))
        finally:
            with self._worker_lock:
                self._worker_process = None

    @staticmethod
    def _terminate_process_group(proc: subprocess.Popen) -> None:
        """Termina SOLO el worker propio (y sus hijos) que lanzó este applet.

        Nunca envía señales por nombre (sin pkill/killall) ni a un grupo ajeno:
        solo se señala el grupo si el proceso sigue sin recoger (su PID no
        puede haberse reutilizado) y es líder de su propia sesión, distinto
        del grupo del applet.
        """
        def _own_group() -> Optional[int]:
            if proc.poll() is not None:
                return None  # ya recogido: el PID podría ser de otro proceso
            try:
                pgid = os.getpgid(proc.pid)
            except OSError:
                return None
            if pgid != proc.pid or pgid == os.getpgrp():
                return None
            return pgid

        def _signal(sig: int) -> None:
            pgid = _own_group()
            try:
                if pgid is not None:
                    os.killpg(pgid, sig)
                elif proc.poll() is None:
                    proc.send_signal(sig)
            except OSError:
                pass

        _signal(signal.SIGTERM)
        try:
            proc.wait(timeout=3)
            return
        except subprocess.TimeoutExpired:
            pass
        _signal(signal.SIGKILL)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            logger.error("Timed-out update worker did not exit after SIGKILL")

    @Slot(int, bool, object, str)
    def _on_check_finished(self, generation: int, ok: bool, updates, error: str) -> None:
        if self._shutting_down or generation != self._generation:
            return
        self._check_running = False
        if ok:
            self._updates = list(updates or [])
            self._count = len(self._updates)
            self._state = "pending" if self._count else "idle"
            self._refresh_status()
            if self._count and self._count != self._last_notified_count:
                self._notify(
                    tr("updates_found_notif_title"),
                    tr("updates_found_notif_body").format(self._count),
                )
            elif not self._count and self._last_notified_count > 0:
                self._notify(tr("no_updates_notif_title"), tr("status_system_updated"))
            self._last_notified_count = self._count
            self._send_gui_reload()
        else:
            self._state = "error"
            self._refresh_status()
            logger.error("Update check failed: %s", error)
            if error:
                self._notify(tr("error_applet_notif_title"), error[:300])
            else:
                self._notify(tr("error_applet_notif_title"), tr("error_applet_notif_body"))
            # La tienda abierta debe salir de la pantalla de búsqueda también
            # cuando la comprobación falla.
            self._send_gui_reload()
        self._apply_timer_mode()

    def _send_gui_command(self, command: bytes) -> None:
        """Avisa a la tienda si está abierta; si no lo está, no pasa nada."""
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            sock.connect(str(_IPC_SOCKET))
            sock.sendall(command + b"\n")
            sock.close()
        except OSError:
            pass

    def _send_gui_reload(self) -> None:
        self._send_gui_command(b"reload")

    def _notify(self, title: str, body: str) -> None:
        if self._tray and self._tray.isVisible():
            self._tray.showMessage(
                title, body, QSystemTrayIcon.MessageIcon.Information, 6000
            )
            return
        icon_path = _ROOT / "resources" / "icons" / "yl-soft.svg"
        try:
            subprocess.run(
                ["notify-send", "-i", str(icon_path), "-a", "Yelena Software",
                 "-t", "6000", title, body],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=3, check=False,
            )
        except Exception:
            logger.info("%s: %s", title, body)

    def _open_store(self) -> None:
        if self.background_mode:
            return
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.6)
            sock.connect(str(_IPC_SOCKET))
            sock.sendall(b"show-updates\n")
            sock.close()
            return
        except OSError:
            pass

        # Misma versión que el applet: primero el main.py de esta carpeta; el
        # `yl-soft` del PATH (posible copia instalada distinta) solo como respaldo.
        if _STORE_SCRIPT.is_file():
            command = [sys.executable, str(_STORE_SCRIPT), "--updates"]
        else:
            executable = shutil_which("yl-soft")
            command = [executable, "--updates"] if executable else [sys.executable, str(_STORE_SCRIPT), "--updates"]
        try:
            subprocess.Popen(
                command, cwd=str(_ROOT), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True, start_new_session=True,
            )
        except OSError as exc:
            logger.error("Could not open Yelena Software: %s", exc)
            self._notify(tr("error_applet_notif_title"), tr("main_app_not_found"))

    def _open_settings(self) -> None:
        if self.background_mode:
            return
        dialog = _ConfigDialog(
            self._interval, self._mode, self._days, self._schedule_time
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._config.update(dialog.values())
        _write_applet_config(self._config)
        self._interval = int(self._config.get("update_interval_seconds", 14400))
        self._mode = self._config.get("update_mode", "interval")
        self._days = _normalize_days(self._config.get("schedule_days"))
        self._schedule_time = self._config.get("schedule_time", _DEFAULT_SCHEDULE_TIME)
        self._apply_timer_mode()

    def _apply_timer_mode(self) -> None:
        if self._mode == "schedule":
            self._check_timer.setInterval(30_000)
            self._next_run = next_scheduled_run(
                datetime.now(), self._days, self._schedule_time
            )
        else:
            self._next_run = None
            self._check_timer.setInterval(max(3600, self._interval) * 1000)

    def _on_timer(self) -> None:
        if self._mode == "schedule":
            now = datetime.now()
            due = getattr(self, "_next_run", None)
            if due is None:
                self._next_run = next_scheduled_run(now, self._days, self._schedule_time)
                return
            if now < due:
                return
            self._next_run = next_scheduled_run(now, self._days, self._schedule_time)
        self._start_check(manual=False)

    def _quit(self) -> None:
        self.cleanup()
        self.app.quit()

    def cleanup(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        for timer_name in ("_check_timer", "_activity_timer", "_tray_retry_timer"):
            timer = getattr(self, timer_name, None)
            if timer is not None:
                timer.stop()
        with self._worker_lock:
            proc = self._worker_process
        if proc is not None and proc.poll() is None:
            self._terminate_process_group(proc)
        if self._tray:
            self._tray.hide()
        try:
            if _PID_FILE.read_text().strip() == str(os.getpid()):
                _PID_FILE.unlink()
        except OSError:
            pass


def shutil_which(command: str) -> Optional[str]:
    import shutil
    return shutil.which(command)


def _acquire_instance_lock():
    try:
        _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(_INSTANCE_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return fd
    except OSError as exc:
        logger.error("Could not acquire applet instance lock: %s", exc)
        return None


def main() -> int:
    background_mode = "--background-only" in sys.argv[1:]
    lock_fd = _acquire_instance_lock()
    if lock_fd is None:
        logger.info("Applet already running; exiting")
        return 0

    try:
        _PID_FILE.write_text(str(os.getpid()))
    except OSError as exc:
        logger.warning("Could not write applet pid file: %s", exc)

    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
    # Lanzado desde un terminal/systemd en GNOME el app ID ya viene asignado y Qt
    # registra otro en el portal: el aviso es inofensivo.
    os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.services=false")
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        os.environ.setdefault("QT_QPA_PLATFORM", "wayland;xcb")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("yl-soft-applet")
    app.setDesktopFileName("yl-soft")
    app.setQuitOnLastWindowClosed(False)
    applet = None
    try:
        applet = YelenaApplet(app, background_mode=background_mode)
        app.aboutToQuit.connect(applet.cleanup)
        logger.info("Applet started (%s mode)", "background" if background_mode else "tray")
        return app.exec()
    except KeyboardInterrupt:
        return 0
    except Exception:
        logger.exception("Applet startup failed")
        return 1
    finally:
        if applet is not None:
            applet.cleanup()
        try:
            os.close(lock_fd)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
