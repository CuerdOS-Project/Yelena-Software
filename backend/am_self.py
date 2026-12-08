# yl-soft — Actualización del propio AM/AppMan

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

from . import appimage_meta

AM_UPDATE_NAME = "AM"
AM_REPOSITORY = "am-FUSION"

_VERSION_URL = "https://raw.githubusercontent.com/ivan-hc/AM/main/APP-MANAGER"
_ONLINE_VERSION_RE = re.compile(r'^AMVERSION="(\d[^"]*)"', re.MULTILINE)
_LOCAL_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*(?:-\d+)?$")
_CLI_NAMES = ("appman", "am")
_CHECK_TTL = 6 * 3600

_latest_cache: tuple[float, str] = (0.0, "")


def cli_path() -> Optional[str]:
    """Ejecutable de AM/AppMan (appman es el backend que instala FPM)."""
    for name in _CLI_NAMES:
        found = shutil.which(name)
        if found:
            return found
    local_bin = Path.home() / ".local" / "bin"
    for name in _CLI_NAMES:
        candidate = local_bin / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def installed_version(binary: str) -> str:
    try:
        result = subprocess.run(
            [binary, "-v"], capture_output=True, text=True, timeout=10,
            check=False, close_fds=True, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    lines = result.stdout.strip().splitlines()
    version = lines[-1].strip() if lines else ""
    return version if _LOCAL_VERSION_RE.match(version) else ""


def latest_version() -> str:
    global _latest_cache
    stamp, version = _latest_cache
    if version and time.time() - stamp < _CHECK_TTL:
        return version
    data = appimage_meta._get(_VERSION_URL)
    if not data:
        return ""
    match = _ONLINE_VERSION_RE.search(data.decode("utf-8", errors="ignore"))
    if not match:
        return ""
    _latest_cache = (time.time(), match.group(1))
    return match.group(1)


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version))


def is_up_to_date() -> bool:
    """True si el AM instalado ya tiene la versión en línea (sin usar la caché)."""
    global _latest_cache
    binary = cli_path()
    if not binary:
        return False
    _latest_cache = (0.0, "")
    current, latest = installed_version(binary), latest_version()
    return bool(current and latest and _version_key(current) >= _version_key(latest))


def pending_update() -> Optional[dict]:
    """Entrada de actualización para AM si su versión en línea es mayor."""
    binary = cli_path()
    if not binary:
        return None
    current = installed_version(binary)
    if not current:
        return None
    latest = latest_version()
    if not latest or _version_key(latest) <= _version_key(current):
        return None
    return {
        "name": AM_UPDATE_NAME,
        "current_version": current,
        "new_version": latest,
        "type": "appimage",
        "manager": "appimage",
        "arch": "",
        "download_size": 0,
        "install_size": 0,
        "repo": AM_REPOSITORY,
        "icon_name": "application-x-executable",
    }


def update_command() -> Optional[list[str]]:
    """argv de `appman -s`: sincroniza módulos y reemplaza el propio ejecutable."""
    binary = cli_path()
    return [binary, "-s"] if binary else None


def is_command(cmd: list) -> bool:
    return (len(cmd) == 2 and cmd[1] == "-s"
            and os.path.basename(cmd[0]) in _CLI_NAMES)
