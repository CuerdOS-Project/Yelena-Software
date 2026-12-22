# yl-soft — Lectura/edición del .desktop de un AppImage local
"""FPM (`aimg install`) crea el .desktop con nombre, descripción, categoría
e ícono. Aquí se añade lo que FPM no conoce —formatos (MimeType), palabras
clave, Terminal y el código de campo ``%U`` en Exec— y se permite editar un
AppImage ya instalado reescribiendo ese .desktop.

Solo se toca el grupo ``[Desktop Entry]``; el resto del archivo (acciones,
claves localizadas, comentarios) se conserva tal cual.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from . import appimage_profiles as profiles

_GROUP_RE = re.compile(r"^\[(.+)\]\s*$")
_KEY_RE = re.compile(r"^([A-Za-z0-9-]+)\s*=(.*)$")
_FIELD_CODE_RE = re.compile(r"%[fFuU]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_MAIN_GROUP = "Desktop Entry"


def _escape(value: str) -> str:
    value = _CTRL_RE.sub("", value or "")
    return (value.replace("\\", "\\\\").replace("\n", "\\n")
            .replace("\r", "").replace("\t", "\\t"))


def _unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append({"n": "\n", "t": "\t", "s": " ", "\\": "\\", ";": ";"}.get(nxt, nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_list(value: str) -> list[str]:
    """Lista de .desktop separada por ';' (respeta '\\;')."""
    items = [p.replace("\\;", ";").strip() for p in re.split(r"(?<!\\);", value)]
    return [i for i in items if i]


def _join_list(items: list[str]) -> str:
    clean = [i.replace(";", "").strip() for i in items if i and i.strip()]
    return (";".join(clean) + ";") if clean else ""


def read_entry(text: str) -> dict[str, str]:
    """Claves sin localizar del grupo [Desktop Entry] (valores crudos)."""
    entry: dict[str, str] = {}
    in_main = False
    for line in text.splitlines():
        g = _GROUP_RE.match(line.strip())
        if g:
            in_main = g.group(1) == _MAIN_GROUP
            continue
        if not in_main or line.lstrip().startswith("#"):
            continue
        m = _KEY_RE.match(line)
        if m and m.group(1) not in entry:
            entry[m.group(1)] = m.group(2).strip()
    return entry


def read_meta(desktop_path: str) -> dict:
    """Metadatos editables de un .desktop. {} si no se puede leer."""
    if not desktop_path:
        return {}
    try:
        text = Path(desktop_path).read_text(errors="ignore")
    except OSError:
        return {}
    e = read_entry(text)
    return {
        "name": _unescape(e.get("Name", "")),
        "comment": _unescape(e.get("Comment", "")),
        "icon": _unescape(e.get("Icon", "")),
        "categories": _split_list(e.get("Categories", "")),
        "mimes": _split_list(e.get("MimeType", "")),
        "keywords": [_unescape(k) for k in _split_list(e.get("Keywords", ""))],
        "terminal": e.get("Terminal", "").strip().lower() == "true",
        "exec": e.get("Exec", ""),
    }


def patch_text(text: str, updates: dict[str, Optional[str]]) -> str:
    """Aplica `updates` al grupo [Desktop Entry]. Valor None borra la clave;
    las claves ausentes se añaden al final del grupo."""
    lines = text.splitlines()
    out: list[str] = []
    pending = dict(updates)
    in_main = False
    main_seen = False
    last_main_idx = -1  # posición en `out` tras la última línea del grupo

    def flush_pending():
        nonlocal last_main_idx
        insert = [f"{k}={v}" for k, v in pending.items() if v is not None]
        pending.clear()
        for offset, line in enumerate(insert):
            out.insert(last_main_idx + offset, line)

    for line in lines:
        g = _GROUP_RE.match(line.strip())
        if g:
            if in_main:
                flush_pending()
            in_main = g.group(1) == _MAIN_GROUP
            main_seen = main_seen or in_main
            out.append(line)
            if in_main:
                last_main_idx = len(out)
            continue
        if in_main:
            m = _KEY_RE.match(line)
            if m and m.group(1) in pending:
                value = pending.pop(m.group(1))
                if value is not None:
                    out.append(f"{m.group(1)}={value}")
                    last_main_idx = len(out)
                continue
            out.append(line)
            if line.strip() and not line.lstrip().startswith("#"):
                last_main_idx = len(out)
            continue
        out.append(line)
    if in_main:
        flush_pending()
    if not main_seen:
        out = [f"[{_MAIN_GROUP}]"] + [f"{k}={v}" for k, v in pending.items() if v is not None] + out
    return "\n".join(out) + "\n"


def build_updates(meta: dict, current_exec: str = "") -> dict[str, Optional[str]]:
    """Convierte los datos del asistente en claves de .desktop.

    `meta`: comment, icon, category, mimes, keywords (lista o texto),
    terminal. Las claves ausentes no se tocan; el nombre nunca se cambia
    (es la identidad del AppImage en FPM)."""
    updates: dict[str, Optional[str]] = {}
    if "comment" in meta:
        updates["Comment"] = _escape(meta["comment"])
    if meta.get("icon"):
        updates["Icon"] = _escape(meta["icon"])
    if meta.get("category"):
        updates["Categories"] = _join_list(profiles.desktop_categories(meta["category"]))
    if "mimes" in meta:
        mimes = [m for m in meta["mimes"] if profiles.is_valid_mime(m)]
        updates["MimeType"] = _join_list(mimes) if mimes else None
        if mimes and current_exec and not _FIELD_CODE_RE.search(current_exec):
            updates["Exec"] = f"{current_exec.rstrip()} %U"
    if "keywords" in meta:
        kw = meta["keywords"]
        if isinstance(kw, str):
            kw = [k for k in re.split(r"[,;]", kw)]
        kw = [_escape(k) for k in kw if k and k.strip()]
        updates["Keywords"] = _join_list(kw) if kw else None
    if "terminal" in meta:
        updates["Terminal"] = "true" if meta["terminal"] else "false"
    return updates


def apply_meta(desktop_path: str, meta: dict) -> tuple[bool, str]:
    """Reescribe el .desktop de forma atómica. Devuelve (ok, mensaje)."""
    path = Path(desktop_path)
    try:
        text = path.read_text(errors="ignore")
    except OSError as err:
        return False, str(err)
    current_exec = read_entry(text).get("Exec", "")
    new_text = patch_text(text, build_updates(meta, current_exec))
    if new_text == text:
        return True, ""
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".yl-", suffix=".desktop")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(new_text)
            try:
                os.chmod(tmp, path.stat().st_mode & 0o777)
            except OSError:
                pass
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as err:
        return False, str(err)
    refresh_desktop_database(str(path.parent))
    return True, ""


def refresh_desktop_database(directory: str) -> None:
    """Regenera mimeinfo.cache para que "Abrir con…" vea los cambios."""
    tool = shutil.which("update-desktop-database")
    if not tool:
        return
    try:
        subprocess.run([tool, directory], capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        pass
