# yl-soft — Sincronización de repos compartida
#
# Centraliza la sincronización de índices y el recálculo de actualizaciones
# pendientes, tanto para el usuario como para el chequeo automático.

from __future__ import annotations

import logging
from typing import Callable, List, Optional, Tuple

from .check_lock import check_lock, is_busy

logger = logging.getLogger(__name__)

_SYNC_LOCK_WAIT = 60.0
_LOCAL_LOCK_WAIT = 30.0


def detect_pkg_mgr() -> str:
    try:
        from .system_detect import detect_package_manager
        return detect_package_manager()
    except Exception:
        return "unknown"


def _selected_xbps_backend():
    from engine.package_engine import get_updates_backend
    return get_updates_backend()


_APPIMAGE_BUDGET = 25.0


def _appimage_updates() -> Optional[List[dict]]:
    """Actualizaciones de am-FUSION (None = no se pudo consultar; no tocar la BD).

    Se ejecuta en un hilo daemon con presupuesto total: una consulta lenta no
    debe mantener el candado y la pantalla "Proceso en curso" indefinidamente.
    """
    import threading
    box: dict = {}

    def _run() -> None:
        try:
            from . import appimage_backend
            box["v"] = appimage_backend.get_updates()
        except Exception as exc:
            logger.warning("repo_sync: am-FUSION no consultable: %s", exc)

    t = threading.Thread(target=_run, daemon=True, name="appimage-updates")
    t.start()
    t.join(_APPIMAGE_BUDGET)
    if t.is_alive():
        logger.warning("repo_sync: am-FUSION excedió %ss; se omite", _APPIMAGE_BUDGET)
        return None
    return box.get("v")


def _persist_snapshot(updates: List[dict], pkg_mgr: str, include_appimage: bool = False) -> List[dict]:
    """Replace both supported sources for a full XBPS-system snapshot.

    Flatpak can be independently enabled while XBPS is unavailable, in which
    case only its own rows are replaced. An empty source result is meaningful
    and clears stale update rows; query failures are handled before this helper.
    """
    from .updates_db import updates_db
    managers = ("xbps", "flatpak") if pkg_mgr == "xbps" else ("flatpak",)
    if include_appimage:
        managers += ("appimage",)
    updates_db.save_pending(updates, replace_managers=managers)
    result, _ = updates_db.load_pending()
    return result


def _refresh_pending_updates_local() -> Tuple[bool, List[dict], str]:
    """Recalculate pending XBPS + Flatpak updates without refreshing repos.

    This uses the already synchronized local repository metadata and does not
    prompt for administrator credentials. Returns ``(ok, updates, error)``.
    """
    pkg_mgr = detect_pkg_mgr()
    updates: List[dict] = []

    from .update_activity import is_external_xbps_active
    if is_external_xbps_active():
        from .updates_db import updates_db
        cached, _ = updates_db.load_pending()
        return True, cached, ""

    try:
        if pkg_mgr == "xbps":
            updates.extend(_selected_xbps_backend().get_updates())

        try:
            from .flatpak_backend import is_flatpak_available, get_flatpak_updates
            if is_flatpak_available():
                updates.extend(get_flatpak_updates())
        except Exception:
            pass

        appimage_updates = _appimage_updates()
        if appimage_updates is not None:
            updates.extend(appimage_updates)

        try:
            updates = _persist_snapshot(updates, pkg_mgr, include_appimage=appimage_updates is not None)
        except Exception as exc:
            logger.warning("repo_sync: no se pudo guardar en updates_db: %s", exc)

        return True, updates, ""
    except Exception as exc:
        logger.error("repo_sync.refresh_pending_updates_local: %s", exc)
        return False, [], str(exc)


def _sync_repos_and_refresh(
    is_cancelled: Optional[Callable[[], bool]] = None,
    on_line: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, List[dict], str]:
    """Refresh XBPS repository indexes, then save a full updates snapshot."""
    pkg_mgr = detect_pkg_mgr()
    updates: List[dict] = []

    try:
        if pkg_mgr == "xbps":
            from . import xbps_backend as xbps_be

            for kind, payload in xbps_be.refresh_repos_stream(is_cancelled=is_cancelled):
                if kind == "line":
                    if on_line:
                        on_line(payload)
                elif kind == "error":
                    msg = getattr(payload, "message", str(payload))
                    return False, [], msg
                elif kind == "done" and not payload:
                    return False, [], "xbps-install -S failed"

            if is_cancelled and is_cancelled():
                return False, [], "cancelled"

            updates.extend(_selected_xbps_backend().get_updates())

        try:
            from .flatpak_backend import is_flatpak_available, get_flatpak_updates
            if is_flatpak_available():
                updates.extend(get_flatpak_updates())
        except Exception:
            pass

        appimage_updates = _appimage_updates()
        if appimage_updates is not None:
            updates.extend(appimage_updates)

        try:
            updates = _persist_snapshot(updates, pkg_mgr, include_appimage=appimage_updates is not None)
        except Exception as exc:
            logger.warning("repo_sync: no se pudo guardar en updates_db: %s", exc)

        return True, updates, ""
    except Exception as exc:
        logger.error("repo_sync.sync_repos_and_refresh: %s", exc)
        return False, [], str(exc)


def refresh_pending_updates_local() -> Tuple[bool, List[dict], str]:
    """Igual que la versión interna, sin solaparse con el applet u otra consulta."""
    with check_lock(_LOCAL_LOCK_WAIT) as acquired:
        if not acquired:
            # El applet ya está consultando; conservar el último resultado
            # fiable en vez de ejecutar una segunda búsqueda en paralelo.
            try:
                from .updates_db import updates_db
                cached, _ = updates_db.load_pending()
                return True, cached, ""
            except Exception as exc:
                logger.warning("repo_sync: no se pudo leer caché durante otra consulta: %s", exc)
                return False, [], str(exc)
        return _refresh_pending_updates_local()


def sync_repos_and_refresh(
    is_cancelled: Optional[Callable[[], bool]] = None,
    on_line: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, List[dict], str]:
    """Sincroniza repos y guarda la instantánea, sin solaparse con el applet."""
    if on_line and is_busy():
        on_line("Esperando a que termine otra comprobación de actualizaciones...")
    with check_lock(_SYNC_LOCK_WAIT) as acquired:
        if not acquired:
            return False, [], "Se agotó el tiempo de espera de otra comprobación de actualizaciones."
        return _sync_repos_and_refresh(is_cancelled, on_line)
