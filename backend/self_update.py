# yl-soft — La actualización de Yelena Software va antes que el resto

from __future__ import annotations

import re
import shutil
from typing import List, Optional

SELF_PACKAGES = ("yelena-software", "yel-soft")


def _version_key(version: str) -> tuple:
    """'1.3.2.6_2' -> ((1, 3, 2, 6), 2): versión y revisión XBPS."""
    base, _, revision = (version or "").partition("_")
    numbers = [int(n) for n in re.findall(r"\d+", base)]
    while numbers and numbers[-1] == 0:   # 1.4 == 1.4.0
        numbers.pop()
    return tuple(numbers), int(revision) if revision.isdigit() else 0


def find_self_update(updates: List[dict]) -> Optional[dict]:
    """La actualización XBPS de la propia tienda, solo si la versión es mayor."""
    for update in updates:
        if update.get("type") != "xbps" or update.get("name") not in SELF_PACKAGES:
            continue
        new, old = update.get("new_version", ""), update.get("current_version", "")
        if _version_key(new) > _version_key(old):
            return update
    return None


def build_self_update_cmds(updates: List[dict], target: dict) -> List[List[str]]:
    """XBPS exige actualizarse a sí mismo antes que cualquier otro paquete."""
    xbps_install = shutil.which("xbps-install") or "xbps-install"
    names = [target["name"]]
    if any(u.get("type") == "xbps" and u.get("name") == "xbps" for u in updates):
        names.insert(0, "xbps")
    return [[xbps_install, "-yu", name] for name in names]
