# yl-soft — Asistente (wizard) para instalar AppImages

from __future__ import annotations

import html
import os
import re
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QThread, Signal
from PySide6.QtGui import (
    QPixmap, QIcon,
)
from PySide6.QtWidgets import (
    QWidget, QWizard, QWizardPage, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QComboBox, QPushButton, QFileDialog, QCheckBox,
    QListWidget, QListWidgetItem,
    QDialog, QGridLayout, QScrollArea, QToolButton, QFrame, QMessageBox,
)

from core.i18n import tr
from backend import appimage_desktop, appimage_profiles


CATEGORIES = [
    "AudioVideo", "Audio", "Video", "Development", "Education", "Game",
    "Graphics", "Network", "Office", "Science", "Settings", "System", "Utility",
]

# Contextos de íconos (según el spec de temas freedesktop.org) que
# interesan para elegir un ícono de app: "apps" trae los íconos reales de
# los programas instalados (firefox, gimp, blender, etc.), "categories"
# trae los genéricos por rubro.
_ICON_CONTEXTS = ("apps", "categories")
_ICON_EXTS = (".png", ".svg", ".xpm")


def _icon_theme_search_dirs() -> list[Path]:
    """Directorios donde viven los packs de íconos (temas), en el orden
    en que los busca el propio Qt/freedesktop."""
    dirs: list[Path] = []
    try:
        for p in QIcon.themeSearchPaths():
            path = Path(p)
            if path not in dirs:
                dirs.append(path)
    except Exception:
        pass
    for p in ("/usr/share/icons", "/usr/local/share/icons",
              str(Path.home() / ".local/share/icons"), str(Path.home() / ".icons")):
        path = Path(p)
        if path not in dirs:
            dirs.append(path)
    return [d for d in dirs if d.is_dir()]


def _theme_inherit_chain(theme_name: str, search_dirs: list[Path],
                          seen: set | None = None) -> list[str]:
    """Sigue "Inherits=" en index.theme para incluir los temas padre
    (casi todos los temas heredan de "hicolor")."""
    if seen is None:
        seen = set()
    if not theme_name or theme_name in seen:
        return []
    seen.add(theme_name)
    chain = [theme_name]
    for d in search_dirs:
        idx = d / theme_name / "index.theme"
        if not idx.is_file():
            continue
        try:
            text = idx.read_text(errors="ignore")
        except OSError:
            continue
        m = re.search(r"^Inherits=(.+)$", text, re.MULTILINE)
        if m:
            for parent in m.group(1).split(","):
                parent = parent.strip()
                if parent:
                    chain += _theme_inherit_chain(parent, search_dirs, seen)
        break
    return chain


@lru_cache(maxsize=1)
def _scan_system_icon_names() -> tuple[str, ...]:
    """Escanea el pack de íconos que usa el sistema (tema activo + los
    temas de los que hereda, p.ej. hicolor) y devuelve TODOS los nombres
    de ícono disponibles en los contextos "apps"/"categories". Es lo que
    alimenta la galería, no una lista fija a mano."""
    dirs = _icon_theme_search_dirs()
    theme_name = QIcon.themeName() or ""
    chain = _theme_inherit_chain(theme_name, dirs) if theme_name else []
    if "hicolor" not in chain:
        chain.append("hicolor")

    names: set[str] = set()
    for theme in chain:
        for base in dirs:
            theme_dir = base / theme
            if not theme_dir.is_dir():
                continue
            for context in _ICON_CONTEXTS:
                for entry in theme_dir.glob(f"*/{context}"):
                    try:
                        for f in entry.iterdir():
                            if f.suffix.lower() in _ICON_EXTS:
                                names.add(f.stem)
                    except OSError:
                        continue
                # variante "scalable/apps" sin subcarpeta de tamaño intermedia
                for entry in theme_dir.glob(f"{context}"):
                    try:
                        for f in entry.iterdir():
                            if f.suffix.lower() in _ICON_EXTS:
                                names.add(f.stem)
                    except OSError:
                        continue

    # /usr/share/pixmaps: íconos sueltos que muchos paquetes instalan ahí
    # además (o en vez) del tema de íconos.
    pixmaps = Path("/usr/share/pixmaps")
    if pixmaps.is_dir():
        try:
            for f in pixmaps.iterdir():
                if f.suffix.lower() in _ICON_EXTS:
                    names.add(f.stem)
        except OSError:
            pass

    return tuple(sorted(names, key=str.lower))


def _format_size(n: int) -> str:
    if n <= 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} GB"


def _guess_name(path: str) -> str:
    base = os.path.splitext(os.path.basename(path))[0]
    return base.replace("_", " ").replace("-", " ").strip().title()


def _is_appimage_path(path: str) -> bool:
    return path.lower().endswith(".appimage")


def _urls_to_appimages(mime) -> list[str]:
    if mime is None or not mime.hasUrls():
        return []
    return [u.toLocalFile() for u in mime.urls()
            if u.isLocalFile() and _is_appimage_path(u.toLocalFile())]



# Página 1 — elegir el archivo .AppImage

class _FilePage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(tr("wiz_file_title"))
        self.setSubTitle(tr("wiz_file_subtitle"))

        self.path = ""

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        row = QHBoxLayout()
        self._path_lbl = QLabel(tr("wiz_no_file"))
        self._path_lbl.setWordWrap(True)
        self._path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self._path_lbl, 1)

        browse_btn = QPushButton(tr("wiz_browse"))
        browse_btn.clicked.connect(self._browse)
        row.addWidget(browse_btn)
        lay.addLayout(row)

        self._size_lbl = QLabel("")
        self._size_lbl.setObjectName("sectionSub")
        lay.addWidget(self._size_lbl)

        hint = QLabel(tr("wiz_drop_hint"))
        hint.setObjectName("sectionSub")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch()

    def set_edit_mode(self) -> None:
        self.setSubTitle(tr("wiz_file_subtitle_edit"))

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("wiz_browse"), "", "AppImage (*.AppImage *.appimage)"
        )
        if not path:
            return
        self.set_path(path)

    def set_path(self, path: str):
        """Fija el archivo .AppImage seleccionado (usado tanto por el
        botón Examinar como al arrastrar-y-soltar un archivo)."""
        self.path = path
        self._path_lbl.setText(path)
        try:
            size = os.path.getsize(path)
            self._size_lbl.setText(tr("wiz_detected_size", size=_format_size(size)))
        except OSError:
            self._size_lbl.setText("")
        self.completeChanged.emit()

    def isComplete(self) -> bool:
        return bool(self.path) and os.path.isfile(self.path)

    def validatePage(self) -> bool:
        wiz = self.wizard()
        if isinstance(wiz, AppImageInstallWizard):
            wiz.data["path"] = self.path
            if not wiz.data.get("name"):
                wiz.data["name"] = _guess_name(self.path)
        return True


# Página 2 — nombre y descripción

class _DetailsPage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(tr("wiz_details_title"))
        self.setSubTitle(tr("wiz_details_subtitle"))

        form = QFormLayout(self)

        self._name = QLineEdit()
        self._name.textChanged.connect(self.completeChanged)
        form.addRow(tr("add_appimage_name"), self._name)

        self._desc = QLineEdit()
        form.addRow(tr("wiz_description"), self._desc)

    def initializePage(self):
        wiz = self.wizard()
        if isinstance(wiz, AppImageInstallWizard) and not self._name.text():
            self._name.setText(wiz.data.get("name", ""))
        if isinstance(wiz, AppImageInstallWizard) and not self._desc.text():
            self._desc.setText(wiz.data.get("description", ""))
        if isinstance(wiz, AppImageInstallWizard) and wiz.data.get("edit"):
            # El nombre identifica al AppImage en FPM: no se renombra al editar.
            self._name.setEnabled(False)
            self._name.setToolTip(tr("wiz_name_locked"))

    def isComplete(self) -> bool:
        return bool(self._name.text().strip())

    def validatePage(self) -> bool:
        wiz = self.wizard()
        if isinstance(wiz, AppImageInstallWizard):
            wiz.data["name"] = self._name.text().strip()
            wiz.data["description"] = self._desc.text().strip()
        return True


# Hilo: extrae en segundo plano el ícono embebido del AppImage, sin
# congelar la UI (la extracción invoca el propio binario con
# --appimage-extract y puede tardar según el tamaño del archivo).

class _IconExtractThread(QThread):
    done = Signal(str)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self._path = path

    def run(self):
        try:
            from backend.appimage_icon import extract_icon
            icon = extract_icon(self._path) or ""
        except Exception:
            icon = ""
        self.done.emit(icon)


class _IconScanThread(QThread):
    done = Signal(tuple)

    def run(self):
        try:
            names = _scan_system_icon_names()
        except Exception:
            names = ()
        self.done.emit(names)


# Galería de íconos: TODOS los íconos disponibles en el pack (tema) que
# usa el sistema (apps + categorías, siguiendo la herencia del tema
# hasta hicolor), con un mínimo curado como respaldo si el escaneo no
# encuentra nada (p.ej. sistema sin tema de íconos instalado).

_FALLBACK_ICONS = [
    "application-x-executable", "package-x-generic",
    "applications-games", "applications-graphics", "applications-internet",
    "applications-multimedia", "applications-office", "applications-development",
    "applications-science", "applications-system", "applications-utilities",
    "applications-education", "applications-accessories",
    "audio-x-generic", "video-x-generic", "image-x-generic", "text-x-generic",
    "preferences-system", "system-software-install", "utilities-terminal",
    "web-browser", "accessories-text-editor", "multimedia-player",
    "input-gaming", "folder", "drive-harddisk",
]

# Cuántos botones de ícono se dibujan como máximo a la vez. El pack de
# íconos del sistema puede tener miles de nombres; renderizarlos todos
# de una sentaría la UI, así que se cargan de a tandas y el buscador de
# arriba filtra sobre la lista COMPLETA (no solo sobre lo ya dibujado).
_GALLERY_RENDER_LIMIT = 240


class IconGalleryDialog(QDialog):
    """Selector de íconos: navega TODO el pack de íconos del tema activo
    del sistema (no una lista fija), con búsqueda por nombre."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("wiz_icon_gallery"))
        self.resize(460, 420)
        self.selected_icon: str = ""
        self._all_names: list[str] = []
        self._scan_thread: _IconScanThread | None = None

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        self._filter = QLineEdit()
        self._filter.setPlaceholderText(tr("search_placeholder"))
        self._filter.setEnabled(False)
        self._filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self._filter)

        self._status_lbl = QLabel(tr("wiz_icon_gallery_loading"))
        self._status_lbl.setObjectName("sectionSub")
        lay.addWidget(self._status_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        self._container = QWidget()
        self._grid = QGridLayout(self._container)
        self._grid.setSpacing(10)
        scroll.setWidget(self._container)
        lay.addWidget(scroll, 1)

        # Escanea el pack de íconos en segundo plano (puede tardar la
        # primera vez; se cachea después) para no congelar el diálogo.
        self._scan_thread = _IconScanThread(self)
        self._scan_thread.done.connect(self._on_scanned)
        self._scan_thread.start()

    def _on_scanned(self, names: tuple):
        self._all_names = list(names) or list(_FALLBACK_ICONS)
        self._filter.setEnabled(True)
        self._render(self._all_names)

    def _apply_filter(self, text: str):
        text = text.strip().lower()
        if not text:
            self._render(self._all_names)
            return
        matches = [n for n in self._all_names if text in n.lower()]
        self._render(matches)

    def _render(self, names: list[str]):
        # Limpia la grilla actual
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        shown = names[:_GALLERY_RENDER_LIMIT]
        cols = 6
        row = col = 0
        drawn = 0
        for name in shown:
            icon = QIcon.fromTheme(name)
            if icon.isNull():
                continue
            btn = QToolButton()
            btn.setIcon(icon)
            btn.setIconSize(QSize(40, 40))
            btn.setToolTip(name)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, n=name: self._pick(n))
            self._grid.addWidget(btn, row, col)
            drawn += 1
            col += 1
            if col >= cols:
                col = 0
                row += 1

        total = len(names)
        if total == 0:
            self._status_lbl.setText(tr("wiz_icon_gallery_empty"))
        elif total > len(shown):
            self._status_lbl.setText(
                tr("wiz_icon_gallery_count_truncated", shown=drawn, total=total)
            )
        else:
            self._status_lbl.setText(tr("wiz_icon_gallery_count", total=total))

    def _pick(self, name: str):
        self.selected_icon = name
        self.accept()

    def closeEvent(self, event):
        if self._scan_thread is not None and self._scan_thread.isRunning():
            self._scan_thread.wait(50)
        super().closeEvent(event)


# Página 3 — categoría e ícono

class _CategoryIconPage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(tr("wiz_category_title"))
        self.setSubTitle(tr("wiz_category_subtitle"))

        self._auto_tried = False
        self._seeded = False
        self._icon_thread: _IconExtractThread | None = None

        form = QFormLayout(self)

        self._category = QComboBox()
        self._category.addItems(CATEGORIES)
        form.addRow(tr("add_appimage_category"), self._category)

        icon_row = QHBoxLayout()
        self._icon = QLineEdit("application-x-executable")
        self._icon.textChanged.connect(lambda t: self._update_preview(t.strip()))
        icon_row.addWidget(self._icon, 1)
        icon_browse = QPushButton(tr("wiz_browse"))
        icon_browse.clicked.connect(self._browse_icon)
        icon_row.addWidget(icon_browse)
        icon_gallery = QPushButton(tr("wiz_icon_gallery"))
        icon_gallery.clicked.connect(self._open_gallery)
        icon_row.addWidget(icon_gallery)
        form.addRow(tr("wiz_icon"), icon_row)

        self._auto_lbl = QLabel("")
        self._auto_lbl.setObjectName("sectionSub")
        self._auto_lbl.setVisible(False)
        form.addRow("", self._auto_lbl)

        self._preview = QLabel()
        self._preview.setFixedSize(48, 48)
        self._preview.setAlignment(Qt.AlignCenter)
        form.addRow("", self._preview)

    def initializePage(self):
        wiz = self.wizard()
        if not isinstance(wiz, AppImageInstallWizard):
            return
        path = wiz.data.get("path", "")
        if not self._seeded:
            # Valores previos (modo edición) o los del asistente.
            self._seeded = True
            self._category.setCurrentText(wiz.data.get("category", "Utility"))
            icon = wiz.data.get("icon", "")
            if icon and icon != "application-x-executable":
                self._icon.setText(icon)
        self._update_preview(self._icon.text().strip() or "application-x-executable")

        # Intento automático: solo una vez por asistente y solo si el
        # usuario no eligió ya un ícono manualmente.
        if (path and not self._auto_tried
                and self._icon.text().strip() in ("", "application-x-executable")):
            self._auto_tried = True
            self._auto_lbl.setText(tr("wiz_icon_detecting"))
            self._auto_lbl.setVisible(True)
            self._icon_thread = _IconExtractThread(path, self)
            self._icon_thread.done.connect(self._on_icon_detected)
            self._icon_thread.start()

    def _on_icon_detected(self, icon_path: str):
        self._auto_lbl.setVisible(False)
        if icon_path:
            self._icon.setText(icon_path)
        else:
            self._auto_lbl.setText(tr("wiz_icon_not_found"))
            self._auto_lbl.setVisible(True)

    def _browse_icon(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("wiz_icon"), "", "Images (*.png *.svg *.xpm *.ico)"
        )
        if path:
            self._icon.setText(path)

    def _open_gallery(self):
        dlg = IconGalleryDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.selected_icon:
            self._icon.setText(dlg.selected_icon)

    def _update_preview(self, value: str):
        pix = QPixmap(value) if value else QPixmap()
        if pix.isNull() and value:
            icon = QIcon.fromTheme(value)
            if not icon.isNull():
                pix = icon.pixmap(48, 48)
        if not pix.isNull():
            self._preview.setPixmap(
                pix.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
        else:
            self._preview.clear()

    def validatePage(self) -> bool:
        wiz = self.wizard()
        if isinstance(wiz, AppImageInstallWizard):
            wiz.data["category"] = self._category.currentText()
            wiz.data["icon"] = self._icon.text().strip() or "application-x-executable"
        return True


# Página 4 — formatos y compatibilidad (según la categoría)

class _FormatsPage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(tr("wiz_formats_title"))
        self.setSubTitle(tr("wiz_formats_subtitle"))

        self._seeded_for: str | None = None
        self._auto_keywords = ""

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        self._cats_lbl = QLabel()
        self._cats_lbl.setObjectName("sectionSub")
        self._cats_lbl.setWordWrap(True)
        lay.addWidget(self._cats_lbl)

        self._list = QListWidget()
        lay.addWidget(self._list, 1)

        self._none_lbl = QLabel(tr("wiz_formats_none"))
        self._none_lbl.setWordWrap(True)
        lay.addWidget(self._none_lbl)

        btns = QHBoxLayout()
        self._all_btn = QPushButton(tr("wiz_formats_select_all"))
        self._all_btn.clicked.connect(lambda: self._set_all(Qt.Checked))
        self._none_btn = QPushButton(tr("wiz_formats_select_none"))
        self._none_btn.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        btns.addWidget(self._all_btn)
        btns.addWidget(self._none_btn)
        btns.addStretch()
        lay.addLayout(btns)

        form = QFormLayout()
        self._custom = QLineEdit()
        self._custom.setPlaceholderText(tr("wiz_formats_custom_ph"))
        form.addRow(tr("wiz_formats_custom"), self._custom)
        self._keywords = QLineEdit()
        self._keywords.setPlaceholderText(tr("wiz_keywords_ph"))
        form.addRow(tr("wiz_keywords"), self._keywords)
        lay.addLayout(form)

        self._terminal = QCheckBox(tr("wiz_terminal"))
        lay.addWidget(self._terminal)

        hint = QLabel(tr("wiz_formats_hint"))
        hint.setObjectName("sectionSub")
        hint.setWordWrap(True)
        lay.addWidget(hint)

    def _set_all(self, state) -> None:
        for i in range(self._list.count()):
            self._list.item(i).setCheckState(state)

    def _checked(self) -> list[str]:
        return [self._list.item(i).data(Qt.UserRole)
                for i in range(self._list.count())
                if self._list.item(i).checkState() == Qt.Checked]

    def initializePage(self):
        wiz = self.wizard()
        if not isinstance(wiz, AppImageInstallWizard):
            return
        category = wiz.data.get("category", "Utility")
        if self._seeded_for == category:
            return
        first = self._seeded_for is None
        self._seeded_for = category

        profile = appimage_profiles.profile_for(category)
        listed = {f.mime for f in profile.formats}
        if first and wiz.data.get("edit"):
            checked = set(wiz.data.get("mimes", []))
            extras = [m for m in wiz.data.get("mimes", []) if m not in listed]
            self._custom.setText(", ".join(extras))
            self._keywords.setText(wiz.data.get("keywords", ""))
            self._terminal.setChecked(bool(wiz.data.get("terminal")))
        else:
            checked = set(appimage_profiles.default_mimes(category))

        self._list.clear()
        for fmt in profile.formats:
            item = QListWidgetItem(f"{fmt.label}  ({fmt.mime})")
            item.setData(Qt.UserRole, fmt.mime)
            item.setToolTip(fmt.mime)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if fmt.mime in checked else Qt.Unchecked)
            self._list.addItem(item)

        has_formats = bool(profile.formats)
        self._list.setVisible(has_formats)
        self._all_btn.setVisible(has_formats)
        self._none_btn.setVisible(has_formats)
        self._none_lbl.setVisible(not has_formats)
        self._cats_lbl.setText(tr("wiz_formats_categories",
                                   cats=", ".join(profile.categories)))

        # Palabras clave sugeridas: solo si el usuario no las tocó.
        suggested = ", ".join(appimage_profiles.suggested_keywords(category))
        current = self._keywords.text().strip()
        if not (first and wiz.data.get("edit")) and current in ("", self._auto_keywords):
            self._keywords.setText(suggested)
        self._auto_keywords = suggested

    def validatePage(self) -> bool:
        wiz = self.wizard()
        if not isinstance(wiz, AppImageInstallWizard):
            return True
        custom = appimage_profiles.split_mimes(self._custom.text())
        invalid = [m for m in custom if not appimage_profiles.is_valid_mime(m)]
        if invalid:
            QMessageBox.warning(self, tr("wiz_formats_title"),
                                tr("wiz_formats_invalid", items=", ".join(invalid)))
            return False
        mimes = self._checked()
        mimes += [m for m in custom if m not in mimes]
        wiz.data["mimes"] = mimes
        wiz.data["keywords"] = self._keywords.text().strip()
        wiz.data["terminal"] = self._terminal.isChecked()
        return True


# Página 5 — resumen y confirmación

class _SummaryPage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(tr("wiz_summary_title"))
        self.setSubTitle(tr("wiz_summary_subtitle"))

        self._lbl = QLabel()
        self._lbl.setWordWrap(True)
        self._lbl.setTextFormat(Qt.RichText)

        lay = QVBoxLayout(self)
        lay.addWidget(self._lbl)
        lay.addStretch()

    def initializePage(self):
        wiz = self.wizard()
        if not isinstance(wiz, AppImageInstallWizard):
            return
        d = wiz.data
        formats = html.escape(", ".join(d.get("mimes", []))) or "—"
        replace_note = ""
        if d.get("edit") and d.get("path") != d.get("original_path"):
            replace_note = "<br><br>" + html.escape(tr("wiz_summary_replace", path=d.get("path", "")))
        self._lbl.setText(
            f"<b>{tr('add_appimage_name')}:</b> {html.escape(d.get('name',''))}<br>"
            f"<b>{tr('wiz_description')}:</b> {html.escape(d.get('description','')) or '—'}<br>"
            f"<b>{tr('add_appimage_category')}:</b> {d.get('category','')}<br>"
            f"<b>{tr('wiz_summary_formats')}:</b> {formats}<br>"
            f"<b>{tr('wiz_keywords')}:</b> {html.escape(d.get('keywords','')) or '—'}<br>"
            f"<b>{tr('wiz_file_title')}:</b> {html.escape(d.get('path',''))}"
            f"{replace_note}"
        )


class AppImageInstallWizard(QWizard):
    """Asistente para instalar (o editar) un AppImage vía aimg: archivo,
    detalles, categoría/ícono, formatos y confirmación."""

    def __init__(self, parent=None, initial_path: str = "", edit_pkg=None):
        super().__init__(parent)
        edit = edit_pkg is not None
        self.setWindowTitle(tr("wiz_edit_title") if edit else tr("add_appimage_title"))
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage, True)
        self.setAcceptDrops(True)
        self.resize(560, 500)

        # Datos recolectados a través de las páginas
        self.data: dict = {"path": "", "original_path": "", "name": "",
                            "description": "", "category": "Utility",
                            "icon": "application-x-executable",
                            "mimes": [], "keywords": "", "terminal": False,
                            "edit": edit}
        if edit:
            self._load_existing(edit_pkg)

        self._file_page = _FilePage(self)
        self.addPage(self._file_page)
        self.addPage(_DetailsPage(self))
        self.addPage(_CategoryIconPage(self))
        self.addPage(_FormatsPage(self))
        self.addPage(_SummaryPage(self))

        self.setButtonText(QWizard.FinishButton,
                           tr("wiz_save_btn") if edit else tr("wiz_install_btn"))
        # Next/Back/Cancel venían en inglés (textos por defecto de Qt).
        from . import dialog_i18n
        dialog_i18n.localize_wizard(self)

        if edit:
            self._file_page.set_edit_mode()
            self._file_page.set_path(self.data["path"])
        elif initial_path:
            # Viene de arrastrar-y-soltar un .AppImage: precargamos el
            # archivo para que el usuario no tenga que buscarlo de nuevo.
            self._file_page.set_path(initial_path)

    # Soltar otro .AppImage sobre la ventana reemplaza el elegido.
    def dragEnterEvent(self, event):
        if _urls_to_appimages(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        paths = _urls_to_appimages(event.mimeData())
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.replace_file(paths[0])

    def replace_file(self, path: str) -> None:
        old = self._file_page.path
        self._file_page.set_path(path)
        self.data["path"] = path
        if not self.data.get("edit"):
            # Si el nombre seguía siendo el sugerido del archivo anterior,
            # se sugiere el del nuevo.
            details = self.page(1)
            if old and details._name.text() in ("", _guess_name(old)):
                details._name.setText(_guess_name(path))
                self.data["name"] = _guess_name(path)
        if self.currentId() > 0:
            self.restart()

    def _load_existing(self, pkg) -> None:
        """Precarga los datos de un AppImage local ya instalado."""
        meta = appimage_desktop.read_meta(pkg.desktop_path)
        category = appimage_profiles.main_category(
            meta.get("categories", []), CATEGORIES,
            pkg.category if pkg.category in CATEGORIES else "Utility")
        self.data.update(
            path=pkg.source_path,
            original_path=pkg.source_path,
            name=pkg.pkgname or pkg.name,
            description=meta.get("comment") or pkg.description or "",
            category=category,
            icon=meta.get("icon") or pkg.icon_name or "application-x-executable",
            mimes=meta.get("mimes", []),
            keywords=", ".join(meta.get("keywords", [])),
            terminal=bool(meta.get("terminal")),
        )


def run_appimage_install_wizard(parent, task_manager, initial_path: str = "",
                                edit_pkg=None, on_done=None) -> bool:
    """Abre el asistente de instalación de AppImage y, si el usuario lo
    confirma, encola la tarea de instalación en `task_manager`. Se usa
    desde el botón "Agregar AppImage", al soltar un .AppImage sobre la
    ventana (arrastrar-y-soltar) y, con `edit_pkg`, para editar un
    AppImage local ya instalado (`on_done` se llama tras guardar).

    Devuelve True si se encoló una tarea o se guardaron los cambios."""
    from backend import appimage_backend
    title = tr("wiz_edit_title") if edit_pkg is not None else tr("add_appimage_title")
    if not appimage_backend.is_available():
        QMessageBox.warning(parent, title, tr("add_appimage_error_no_fpm"))
        return False

    if edit_pkg is not None:
        edit_pkg.desktop_path = appimage_backend.local_desktop_path(edit_pkg)
        if not edit_pkg.desktop_path:
            QMessageBox.warning(parent, title, tr("wiz_edit_no_desktop"))
            return False

    wizard = AppImageInstallWizard(parent, initial_path=initial_path, edit_pkg=edit_pkg)
    if wizard.exec() != AppImageInstallWizard.Accepted:
        return False

    d = wizard.data
    if not d.get("path") or not d.get("name"):
        return False

    meta = {
        "comment": d.get("description", ""),
        "icon": d.get("icon", ""),
        "category": d.get("category", "Utility"),
        "mimes": list(d.get("mimes", [])),
        "keywords": d.get("keywords", ""),
        "terminal": bool(d.get("terminal")),
    }

    from backend.models import Package, PackageSource, PackageStatus, TaskType
    if edit_pkg is not None:
        edit_pkg.description = meta["comment"]
        edit_pkg.category = meta["category"]
        edit_pkg.summary = meta["category"]
        edit_pkg.icon_name = meta["icon"] or edit_pkg.icon_name
        replaced = (os.path.abspath(d["path"]) != os.path.abspath(d.get("original_path", "")))
        if replaced:
            # Archivo nuevo: se actualiza con aimg y los metadatos se
            # reaplican al terminar la tarea.
            edit_pkg.source_path = d["path"]
            edit_pkg.desktop_meta = meta
            task_manager.submit(edit_pkg, TaskType.UPDATE)
            return True
        ok, message = appimage_backend.apply_local_metadata(edit_pkg, meta)
        if not ok:
            QMessageBox.warning(parent, title, tr("wiz_edit_failed", error=message))
            return False
        if on_done is not None:
            on_done()
        return True

    pkg = Package(
        id=f"appimage:{d['name']}",
        name=d["name"],
        summary=d.get("category", "Utility"),
        description=d.get("description", ""),
        source=PackageSource.APPIMAGE,
        status=PackageStatus.NOT_INSTALLED,
        icon_name=d.get("icon", "application-x-executable"),
        category=d.get("category", "Utility"),
        appstream_id=d["name"],
        source_path=d["path"],
        desktop_meta=meta,
    )
    task_manager.submit(pkg, TaskType.INSTALL)
    return True
