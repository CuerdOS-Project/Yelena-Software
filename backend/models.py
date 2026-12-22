# Vera_Shop — Shared data models

from __future__ import annotations
import re
import threading
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable, List, Optional


# ── Registro de salida de una tarea ──────────────────────────────────────────
# Una instalación grande (AppImages de cientos de MB, descargas con wget en
# modo «puntos») puede emitir decenas de miles de líneas. El registro está
# acotado, se recorta por bloques (coste amortizado O(1) por línea) y las
# líneas de progreso se colapsan en una sola «línea viva» en vez de crecer.
LOG_MAX_LINES = 10_000
LOG_TRIM_SLACK = 1_000
LOG_MAX_LINE_CHARS = 4_096

# «  50K .......... .......... 12% 3.88M 19s», «[#####   ] 45%», «#### 45.3%»…
_PROGRESS_LINE_RE = re.compile(
    r"^\s*(?:\d+[KMGT]?\s+)?\[?[.#=>\-_\s]{8,}.*\d{1,3}(?:[.,]\d+)?\s*%")


class PackageSource(Enum):
    FLATPAK  = "flatpak"
    XBPS     = "xbps"
    LOCAL    = "local"     # paquete local (.xbps)
    APPIMAGE = "appimage"  # AppImage gestionado con el subcomando aimg de FPM


class PackageStatus(Enum):
    NOT_INSTALLED = auto()
    INSTALLED = auto()
    UPDATE_AVAILABLE = auto()
    INSTALLING = auto()
    REMOVING = auto()
    UPDATING = auto()
    ERROR = auto()


class TaskType(Enum):
    INSTALL         = "Install"
    REMOVE          = "Remove"
    UPDATE          = "Update"
    REFRESH         = "Refresh"
    LOCAL_INSTALL   = "Local Install"    # instalación de paquete .xbps local
    LOCAL_REMOVE    = "Local Remove"     # desinstalación de paquete local
    LOCAL_REINSTALL = "Local Reinstall"  # reinstalación de paquete local


class TaskState(Enum):
    PENDING = auto()
    RUNNING = auto()
    DONE = auto()
    FAILED = auto()
    CANCELLED = auto()


def _unknown_text() -> str:
    try:
        from core.i18n import tr
        return tr("unknown")
    except Exception:
        return "Unknown"


@dataclass
class Package:
    id: str                          # unique id (e.g. "xbps:firefox" or "flatpak:org.mozilla.firefox")
    name: str
    summary: str
    description: str = ""
    version: str = ""
    installed_version: str = ""
    source: PackageSource = PackageSource.XBPS
    status: PackageStatus = PackageStatus.NOT_INSTALLED
    icon_name: str = "application-x-executable"
    icon_url: str = ""
    category: str = "Other"
    size_bytes: int = 0
    disk_size_bytes: int = 0
    developer: str = ""
    website: str = ""
    license: str = ""
    tags: List[str] = field(default_factory=list)
    screenshots: List[str] = field(default_factory=list)
    rating: float = 0.0
    appstream_id: str = ""
    architecture: str = ""
    featured: bool = False
    top_app: bool = False
    # (case-sensitive, p.ej. "Thunar" o "Signal-Desktop"). Si está vacío,
    pkgname: str = ""
    # Ruta a un archivo local usado como origen de instalación/actualización
    # (ej. un .AppImage elegido por el usuario). Vacío si no aplica.
    source_path: str = ""
    # AppImage local: ruta del .desktop que creó FPM y metadatos extra
    # (formatos/MimeType, palabras clave…) a aplicar tras instalar/actualizar.
    desktop_path: str = ""
    desktop_meta: dict = field(default_factory=dict)
    # Repositorio XBPS de procedencia (current, nonfree, multilib, CuerDOS...).
    repository: str = ""
    # Información opcional para la ficha detallada del paquete.
    dependencies: List[str] = field(default_factory=list)
    changelog: str = ""

    def __post_init__(self) -> None:
        # Descripciones limpias sea cual sea la fuente (ANSI, HTML, cabeceras).
        from .text_clean import clean_description
        self.summary = clean_description(self.summary)
        self.description = clean_description(self.description)

    @property
    def size_str(self) -> str:
        if self.size_bytes <= 0:
            return _unknown_text()
        if self.size_bytes < 1024:
            return f"{self.size_bytes} B"
        elif self.size_bytes < 1024 ** 2:
            return f"{self.size_bytes / 1024:.1f} KB"
        elif self.size_bytes < 1024 ** 3:
            return f"{self.size_bytes / 1024**2:.1f} MB"
        else:
            return f"{self.size_bytes / 1024**3:.2f} GB"

    @property
    def disk_size_str(self) -> str:
        value = self.disk_size_bytes or self.size_bytes
        if value <= 0:
            return _unknown_text()
        if value < 1024:
            return f"{value} B"
        if value < 1024 ** 2:
            return f"{value / 1024:.1f} KB"
        if value < 1024 ** 3:
            return f"{value / 1024**2:.1f} MB"
        return f"{value / 1024**3:.2f} GB"

    @property
    def source_label(self) -> str:
        if self.source == PackageSource.APPIMAGE:
            if self.repository == "am-FUSION":
                return "am-FUSION"
            if self.repository == "FPM-local":
                return "AppImage (Local)"
        labels = {
            PackageSource.FLATPAK:  "Flatpak",
            PackageSource.XBPS:     "CuerdOS",
            PackageSource.LOCAL:    "Local",
            PackageSource.APPIMAGE: "AppImage",
        }
        return labels.get(self.source, self.source.value.upper())

    @property
    def source_short_label(self) -> str:
        """Código corto para la insignia (el nombre completo va en el
        tooltip, ver source_label)."""
        labels = {
            PackageSource.FLATPAK:  "FPK",
            PackageSource.XBPS:     "XB",
            PackageSource.LOCAL:    "Local",
            PackageSource.APPIMAGE: "AppImg",
        }
        return labels.get(self.source, self.source.value.upper()[:3])

    @property
    def badge_type(self) -> str:
        """Clave usada por BadgeLabel para el color de acento de la
        insignia de origen (ver _BADGE_ACCENTS en ui/native_widgets.py)."""
        return {
            PackageSource.FLATPAK:  "flatpak",
            PackageSource.XBPS:     "xbps",
            PackageSource.LOCAL:    "local",
            PackageSource.APPIMAGE: "appimage",
        }.get(self.source, "xbps")

    @property
    def is_installed(self) -> bool:
        return self.status in (
            PackageStatus.INSTALLED,
            PackageStatus.UPDATE_AVAILABLE,
        )

    @property
    def icon_fallback_name(self) -> str:
        """Icono de respaldo común cuando no existe el icono específico.

        En XBPS se prefiere el icono neutro de paquete sobre un símbolo de
        categoría; las demás fuentes conservan el fallback de categoría.
        """
        if self.source == PackageSource.XBPS:
            return "package-x-generic"
        for tag in self.tags:
            if tag.startswith("_category_icon:"):
                return tag[len("_category_icon:"):]
        return ""

    @property
    def is_32bit(self) -> bool:
        """True solo con metadatos explícitos o un sufijo inequívoco."""
        repository = (self.repository or "").strip().lower()
        if repository == "multilib":
            return True
        arch = (self.architecture or "").strip().lower().replace("-", "_")
        if arch in {"i386", "i486", "i586", "i686", "x86_32", "x86_32bit", "32", "32bit", "32_bit"}:
            return True
        if any(tag.strip().lower() in {"32bit", "32-bit", "arch:32", "arch:i686", "architecture:i686"} for tag in self.tags):
            return True
        # Convención explícita usada por algunos repositorios para variantes
        # de 32 bits; no inferir arquitectura de subcadenas como "lib".
        name = (self.pkgname or self.name).strip().lower()
        return name.endswith(("-32bit", "-i686", "-i386"))


@dataclass
class Task:
    id: str
    package: Package
    task_type: TaskType
    state: TaskState = TaskState.PENDING
    progress: int = 0          # 0-100
    # True cuando el backend solo conoce que la operación sigue activa, no
    # un porcentaje verificable (por ejemplo durante una descarga AM).
    progress_indeterminate: bool = False
    status_text: str = ""
    error_message: str = ""
    # Paquetes que se instalan/actualizan en la misma transacción (resolver
    # conflictos de librerías compartidas).
    extra_packages: List[str] = field(default_factory=list)
    log_lines: List[str] = field(default_factory=list)
    # Líneas recortadas por el frente (para índices absolutos estables en la GUI)
    log_dropped: int = 0
    # Última línea de progreso «en vivo» (barra de descarga); aún no está en log_lines
    live_line: str = field(default="", repr=False)
    _log_lock: object = field(default_factory=threading.Lock, repr=False, compare=False)
    # Metadatos de transferencia reportados por FPM; el tamaño total puede
    # ser desconocido cuando AM solo expone el tamaño parcial del archivo.
    downloaded_bytes: int = 0
    download_total_bytes: int = 0
    detected_version: str = ""
    # Marcas de tiempo (epoch, segundos). 0.0 = todavía no ocurrió.
    started_at: float = 0.0
    finished_at: float = 0.0
    created_at: float = field(default_factory=time.time)
    # La GUI nunca debe terminar a la fuerza el QThread mientras el proceso
    # externo sigue vivo. El backend supervisa esta señal y cancela el grupo.
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)
    # Referencia transitoria al proceso externo activo (pkexec/xbps-*). La usa
    # TaskManager.cancel() para matar el grupo inmediatamente; no se persiste.
    active_process: object = field(default=None, repr=False, compare=False)
    # Lo asigna el TaskWorker: pregunta al usuario cuando el instalador pide elegir una variante.
    ask_choice: Optional[Callable[[str, list], Optional[str]]] = field(default=None, repr=False, compare=False)

    # ── registro acotado y seguro entre hilos ────────────────────────────────
    def add_log(self, line: str) -> None:
        """Añade una línea de salida (hilo del worker).

        Las líneas de barra de progreso sustituyen a la anterior en vez de
        acumularse; al llegar una línea normal la última se conserva en el log.
        """
        if len(line) > LOG_MAX_LINE_CHARS:
            line = line[:LOG_MAX_LINE_CHARS] + "…"
        with self._log_lock:
            if _PROGRESS_LINE_RE.match(line):
                self.live_line = line
                return
            if self.live_line:
                self.log_lines.append(self.live_line)
                self.live_line = ""
            self.log_lines.append(line)
            if len(self.log_lines) > LOG_MAX_LINES + LOG_TRIM_SLACK:
                cut = len(self.log_lines) - LOG_MAX_LINES
                del self.log_lines[:cut]
                self.log_dropped += cut

    def flush_log(self) -> None:
        """Vuelca la línea viva al registro (al terminar la tarea)."""
        with self._log_lock:
            if self.live_line:
                self.log_lines.append(self.live_line)
                self.live_line = ""

    def log_total(self) -> int:
        with self._log_lock:
            return self.log_dropped + len(self.log_lines)

    def read_log(self, since: int) -> tuple[list[str], int, str]:
        """Líneas nuevas desde el índice absoluto `since`.

        Devuelve (líneas, total_absoluto, línea_viva). Si `since` queda fuera
        de rango (log reiniciado) devuelve todo lo disponible.
        """
        with self._log_lock:
            total = self.log_dropped + len(self.log_lines)
            start = since - self.log_dropped
            if start < 0 or since > total:
                start = 0
            return self.log_lines[start:], total, self.live_line
