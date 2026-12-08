# Vera_Shop — Detección del sistema de paquetes

from __future__ import annotations
import shutil

def _has(cmd: str) -> bool:
    return bool(shutil.which(cmd))

def has_xbps() -> bool:
    return _has("xbps-query")

def has_flatpak() -> bool:
    return _has("flatpak")

def has_fpm() -> bool:
    return _has("fpm")

def show_xbps() -> bool:
    return has_xbps()

def show_flatpak() -> bool:
    return has_flatpak()

def show_appimage() -> bool:
    return has_fpm()

def active_sources() -> list[str]:
    """Lista de fuentes activas: subset de ['flatpak','xbps','appimage']."""
    srcs = []
    if show_flatpak():  srcs.append("flatpak")
    if show_xbps():     srcs.append("xbps")
    if show_appimage(): srcs.append("appimage")
    return srcs


def detect_package_manager() -> str:
    """Devuelve el gestor de paquetes primario del sistema ('xbps' o 'unknown')."""
    if has_xbps():
        return "xbps"
    return "unknown"


def is_live_session() -> bool:
    """True si el sistema corre desde un medio live (ISO/USB), no instalado."""
    try:
        with open("/proc/cmdline", encoding="utf-8", errors="replace") as f:
            cmdline = f.read()
    except OSError:
        cmdline = ""
    tokens = cmdline.split()
    live_flags = ("rd.live.image", "boot=live", "casper", "archisobasedir",
                  "live-media", "rd.live.overlay")
    if any(t == k or t.startswith(k + "=") for t in tokens for k in live_flags):
        return True
    if any(t.startswith("root=live:") for t in tokens):
        return True
    import os
    return os.path.isdir("/run/initramfs/live") or os.path.isdir("/run/archiso")
