# Limpieza común de descripciones de paquetes (cualquier fuente).

from __future__ import annotations

import html
import re

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
_BR_RE = re.compile(r"<\s*(br\s*/?|/p|/li|/div)\s*>", re.IGNORECASE)
_LI_RE = re.compile(r"<\s*li[^>]*>", re.IGNORECASE)
_SEPARATOR_RE = re.compile(r"^[\s\-=_*~#]{3,}$")
_META_RE = re.compile(
    r"^\s*(PACKAGE|PAQUETE|ESTADO|STATUS|STATE|INSTALLED|VERSION|REPO(SITORY)?)\s*:",
    re.IGNORECASE)
_SITES_RE = re.compile(r"^\s*(SITES?|SITIOS?|SOURCES?)\s*:\s*$", re.IGNORECASE)
_URL_ONLY_RE = re.compile(r"^\s*https?://\S+\s*$")
_TRIGGERS = ("\x1b", "<", "&", "---", "===", "___", "PACKAGE", "ESTADO",
             "STATUS", "SITES", "SITE:", "\n\n\n", "\r")


def clean_description(text: str) -> str:
    """Quita de una descripción el ruido típico de las fuentes: secuencias
    ANSI, etiquetas HTML, líneas separadoras, campos de metadatos
    (PACKAGE/ESTADO/…) y el bloque «SITES:» con sus URLs sueltas. Conserva
    los párrafos."""
    if not text:
        return text or ""
    if not any(t in text for t in _TRIGGERS) and not re.search(
            r"(?im)^\s*(PACKAGE|PAQUETE|ESTADO|STATUS|SITES?)\s*:", text):
        return text
    text = _ANSI_RE.sub("", text).replace("\r", "")
    if "<" in text:
        text = _BR_RE.sub("\n", text)
        text = _LI_RE.sub("• ", text)
        text = _TAG_RE.sub("", text)
    text = html.unescape(text)

    out: list[str] = []
    in_sites = False
    for line in text.splitlines():
        s = line.strip()
        if _SITES_RE.match(s):
            in_sites = True
            continue
        if in_sites:
            if not s or _URL_ONLY_RE.match(s):
                continue
            in_sites = False
        if _SEPARATOR_RE.match(s) or _META_RE.match(s):
            continue
        out.append(s)
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return cleaned
