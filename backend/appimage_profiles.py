# yl-soft — Perfiles por categoría para AppImages
"""Para cada categoría del asistente define:

* qué categorías freedesktop lleva el .desktop (``Audio`` exige también
  ``AudioVideo``, etc.),
* qué formatos de archivo (tipos MIME) tiene sentido asociar a la app,
* cuáles vienen marcados de entrada y qué palabras clave sugerir.

Asociar un MIME en ``MimeType=`` solo hace que la app aparezca en
"Abrir con…"; no la convierte en la predeterminada del sistema.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FormatOption:
    mime: str
    label: str
    default: bool = False


@dataclass(frozen=True)
class CategoryProfile:
    categories: tuple[str, ...]
    formats: tuple[FormatOption, ...] = ()
    keywords: tuple[str, ...] = ()


def _f(mime: str, label: str, default: bool = False) -> FormatOption:
    return FormatOption(mime, label, default)


_AUDIO = (
    _f("audio/mpeg", "MP3", True),
    _f("audio/flac", "FLAC", True),
    _f("audio/ogg", "Ogg Vorbis / Opus", True),
    _f("audio/x-wav", "WAV", True),
    _f("audio/mp4", "M4A / AAC", True),
    _f("audio/x-opus+ogg", "Opus", False),
    _f("audio/x-ms-wma", "WMA", False),
    _f("audio/x-mpegurl", "Lista M3U", False),
)
_VIDEO = (
    _f("video/mp4", "MP4", True),
    _f("video/x-matroska", "MKV", True),
    _f("video/webm", "WebM", True),
    _f("video/x-msvideo", "AVI", True),
    _f("video/quicktime", "MOV", True),
    _f("video/mpeg", "MPEG", False),
    _f("video/x-flv", "FLV", False),
    _f("video/ogg", "Ogg Theora", False),
)

PROFILES: dict[str, CategoryProfile] = {
    "AudioVideo": CategoryProfile(
        ("AudioVideo", "Player"), _AUDIO + _VIDEO,
        ("media", "audio", "video", "player")),
    "Audio": CategoryProfile(
        ("AudioVideo", "Audio"), _AUDIO,
        ("audio", "music", "sound")),
    "Video": CategoryProfile(
        ("AudioVideo", "Video"), _VIDEO,
        ("video", "movie", "player")),
    "Development": CategoryProfile(
        ("Development",),
        (
            _f("text/plain", "Texto plano", False),
            _f("text/markdown", "Markdown", False),
            _f("text/x-python", "Python", False),
            _f("text/x-csrc", "C", False),
            _f("text/x-c++src", "C++", False),
            _f("text/x-chdr", "Cabecera C/C++", False),
            _f("text/x-java", "Java", False),
            _f("application/json", "JSON", False),
            _f("application/xml", "XML", False),
            _f("text/html", "HTML", False),
            _f("text/css", "CSS", False),
            _f("application/x-shellscript", "Script de shell", False),
        ),
        ("code", "editor", "ide", "programming")),
    "Education": CategoryProfile(
        ("Education",), (), ("education", "learning", "study")),
    "Game": CategoryProfile(
        ("Game",),
        (
            _f("application/x-nes-rom", "ROM NES", False),
            _f("application/x-snes-rom", "ROM SNES", False),
            _f("application/x-gba-rom", "ROM Game Boy Advance", False),
            _f("application/x-gameboy-rom", "ROM Game Boy", False),
            _f("application/x-n64-rom", "ROM Nintendo 64", False),
            _f("application/x-sega-genesis-rom", "ROM Mega Drive", False),
        ),
        ("game", "play", "emulator")),
    "Graphics": CategoryProfile(
        ("Graphics",),
        (
            _f("image/png", "PNG", True),
            _f("image/jpeg", "JPEG", True),
            _f("image/gif", "GIF", True),
            _f("image/webp", "WebP", True),
            _f("image/svg+xml", "SVG", True),
            _f("image/bmp", "BMP", True),
            _f("image/tiff", "TIFF", True),
            _f("image/x-xcf", "GIMP XCF", False),
            _f("image/vnd.adobe.photoshop", "Photoshop PSD", False),
            _f("image/x-exr", "OpenEXR", False),
            _f("application/x-blender", "Blender .blend", False),
        ),
        ("graphics", "image", "design", "draw")),
    "Network": CategoryProfile(
        ("Network",),
        (
            _f("x-scheme-handler/http", "Enlaces http", False),
            _f("x-scheme-handler/https", "Enlaces https", False),
            _f("text/html", "HTML", False),
            _f("x-scheme-handler/mailto", "Enlaces mailto", False),
            _f("x-scheme-handler/magnet", "Enlaces magnet", False),
            _f("application/x-bittorrent", "Torrent", False),
        ),
        ("network", "internet", "chat", "web")),
    "Office": CategoryProfile(
        ("Office",),
        (
            _f("application/pdf", "PDF", True),
            _f("application/vnd.oasis.opendocument.text", "ODT", True),
            _f("application/vnd.oasis.opendocument.spreadsheet", "ODS", True),
            _f("application/vnd.oasis.opendocument.presentation", "ODP", True),
            _f("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "DOCX", True),
            _f("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "XLSX", True),
            _f("application/vnd.openxmlformats-officedocument.presentationml.presentation", "PPTX", True),
            _f("application/msword", "DOC", False),
            _f("application/rtf", "RTF", False),
            _f("text/csv", "CSV", False),
            _f("application/epub+zip", "EPUB", False),
        ),
        ("office", "document", "pdf")),
    "Science": CategoryProfile(
        ("Science",),
        (
            _f("text/csv", "CSV", False),
            _f("application/json", "JSON", False),
            _f("application/x-netcdf", "NetCDF", False),
            _f("application/x-hdf", "HDF5", False),
            _f("text/x-tex", "LaTeX", False),
            _f("application/x-ipynb+json", "Jupyter Notebook", False),
        ),
        ("science", "research", "data")),
    "Settings": CategoryProfile(
        ("Settings",), (), ("settings", "preferences", "config")),
    "System": CategoryProfile(
        ("System",),
        (
            _f("application/x-iso9660-image", "Imagen ISO", False),
            _f("application/x-raw-disk-image", "Imagen de disco (.img)", False),
        ),
        ("system", "monitor", "admin")),
    "Utility": CategoryProfile(
        ("Utility",),
        (
            _f("application/zip", "ZIP", False),
            _f("application/x-tar", "TAR", False),
            _f("application/x-compressed-tar", "TAR.GZ", False),
            _f("application/x-7z-compressed", "7z", False),
            _f("application/vnd.rar", "RAR", False),
            _f("text/plain", "Texto plano", False),
        ),
        ("utility", "tool")),
}

_DEFAULT_PROFILE = CategoryProfile(("Utility",))

_MIME_RE = re.compile(
    r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+*-]*$", re.IGNORECASE)


def profile_for(category: str) -> CategoryProfile:
    return PROFILES.get(category, _DEFAULT_PROFILE)


def desktop_categories(category: str) -> list[str]:
    """Categorías freedesktop completas para el .desktop."""
    return list(profile_for(category).categories)


def default_mimes(category: str) -> list[str]:
    return [f.mime for f in profile_for(category).formats if f.default]


def suggested_keywords(category: str) -> list[str]:
    return list(profile_for(category).keywords)


def is_valid_mime(value: str) -> bool:
    return bool(_MIME_RE.match(value.strip()))


def split_mimes(text: str) -> list[str]:
    """Separa por comas, punto y coma o espacios (sin duplicar, en orden)."""
    seen: list[str] = []
    for part in re.split(r"[,;\s]+", text or ""):
        part = part.strip()
        if part and part not in seen:
            seen.append(part)
    return seen


def main_category(categories: list[str], allowed: list[str], fallback: str = "Utility") -> str:
    """Devuelve la categoría principal del asistente presente en una lista
    de Categories= leída de un .desktop. Prefiere la más específica
    (Audio/Video antes que AudioVideo)."""
    for preferred in ("Audio", "Video"):
        if preferred in categories and preferred in allowed:
            return preferred
    for c in categories:
        if c in allowed:
            return c
    return fallback
