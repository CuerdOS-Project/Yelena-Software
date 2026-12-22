# yl-soft — Extracción automática del ícono embebido de un AppImage.
#
# La mayoría de los AppImage traen su .desktop y su ícono empaquetados
# adentro (imagen SquashFS). El propio binario sabe descomprimirse con
# el flag estándar "--appimage-extract", así que no dependemos de
# herramientas externas (unsquashfs, etc.) para esto.

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

_CACHE_DIR = Path.home() / ".cache" / "yelena-software" / "appimage-icons"

_ICON_LINE_RE = re.compile(r"^Icon=(.+)$", re.MULTILINE)


def _find_desktop_icon_name(root: Path) -> Optional[str]:
    """Busca la clave Icon= dentro del primer .desktop encontrado."""
    for desktop in root.rglob("*.desktop"):
        try:
            text = desktop.read_text(errors="ignore")
        except OSError:
            continue
        m = _ICON_LINE_RE.search(text)
        if m:
            return m.group(1).strip()
    return None


def _find_icon_file(root: Path, icon_name: Optional[str]) -> Optional[Path]:
    """Busca el archivo de ícono real, probando primero por el nombre
    declarado en el .desktop, luego por ".DirIcon" (symlink estándar de
    AppImage al ícono principal) y, en último caso, cualquier imagen
    suelta cerca de la raíz."""
    candidates: list[Path] = []

    diricon = root / ".DirIcon"
    if diricon.exists():
        candidates.append(diricon)

    if icon_name:
        for ext in (".png", ".svg", ".xpm"):
            candidates += sorted(root.rglob(f"{icon_name}{ext}"))

    if not candidates:
        for ext in ("png", "svg"):
            candidates += sorted(root.glob(f"*.{ext}"))

    for c in candidates:
        try:
            if c.exists() and c.stat().st_size > 0:
                return c
        except OSError:
            continue
    return None


def _extract(appimage_path: str, tmp: str, patterns: tuple[str, ...],
             deadline: float) -> None:
    """Extrae solo los archivos que coinciden con `patterns` (best-effort).

    `--appimage-extract <patrón>` evita descomprimir todo el squashfs: en un
    AppImage grande (p. ej. ONLYOFFICE) son KB en vez de GB y no llena /tmp.
    """
    for pattern in patterns:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        try:
            subprocess.run(
                [appimage_path, "--appimage-extract", pattern],
                cwd=tmp, capture_output=True, timeout=remaining, check=False,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return
        except Exception:
            return


def _inside(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root.resolve())
        return True
    except ValueError:
        return False


def extract_icon(appimage_path: str, timeout: int = 20) -> Optional[str]:
    """Extrae (best-effort) el ícono embebido de un AppImage y lo deja
    cacheado en disco. Devuelve la ruta al ícono cacheado o None si no
    se pudo detectar/extraer nada (nunca lanza excepciones).

    Extrae en dos pasadas con patrón (metadatos y luego solo el ícono
    declarado) en lugar de descomprimir el AppImage completo.
    """
    if not appimage_path or not os.path.isfile(appimage_path):
        return None

    try:
        st = os.stat(appimage_path)
        os.chmod(appimage_path, st.st_mode | 0o111)
    except OSError:
        pass

    deadline = time.monotonic() + timeout
    try:
        with tempfile.TemporaryDirectory(prefix="yl-appimage-icon-") as tmp:
            root = Path(tmp) / "squashfs-root"

            # Pasada 1: .desktop e ícono por defecto.
            _extract(appimage_path, tmp, (".DirIcon", "*.desktop"), deadline)
            if not root.is_dir():
                return None
            icon_name = _find_desktop_icon_name(root)

            # Pasada 2: solo el ícono que declara el .desktop.
            if icon_name and not Path(icon_name).is_absolute():
                stem = Path(icon_name).stem if Path(icon_name).suffix in (
                    ".png", ".svg", ".xpm") else icon_name
                _extract(appimage_path, tmp, (
                    f"{stem}.png", f"{stem}.svg", f"{stem}.xpm",
                    f"usr/share/icons/*/{stem}.png",
                    f"usr/share/icons/*/{stem}.svg",
                ), deadline)
                icon_name = stem

            icon_file = _find_icon_file(root, icon_name)
            if not icon_file:
                return None

            try:
                real = icon_file.resolve()
            except OSError:
                real = icon_file
            if not _inside(root, real):  # symlink que apunta fuera del AppImage
                return None

            _CACHE_DIR.mkdir(parents=True, exist_ok=True)
            dest = _CACHE_DIR / f"{Path(appimage_path).stem}{real.suffix or '.png'}"
            shutil.copyfile(real, dest)
            return str(dest)
    except Exception:
        return None
