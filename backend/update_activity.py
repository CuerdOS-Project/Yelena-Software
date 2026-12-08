"""Cross-process marker for system package update activity."""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

UPDATE_ACTIVITY_FLAG = Path.home() / ".config" / "yl-soft" / "applet_updating.flag"
# Resultado de la última actualización del sistema ({"ok": bool, "ts": float}).
# Lo escribe quien termina la actualización y lo consume el applet para decidir
# si tiene sentido volver a comprobar: tras un error o una cancelación NO.
UPDATE_RESULT_FILE = Path.home() / ".config" / "yl-soft" / "applet_update_result.json"
_RESULT_MAX_AGE_SECONDS = 120.0
_MARKER_WRITE_GRACE_SECONDS = 5.0
_PROCESS_START_TOLERANCE_SECONDS = 0.1


def _process_started_after(pid: int, marker_mtime: float) -> bool | None:
    """Return whether PID belongs to a process created after the marker.

    Comparing the process start time with the marker's modification time lets
    us distinguish a live owner from a reused PID, including for marker files
    written by older releases that contain only the PID. ``None`` means the
    platform does not expose enough information, so callers should fall back
    to the normal PID liveness check.
    """
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        close_paren = stat_text.rfind(")")
        if close_paren < 0:
            return None
        fields = stat_text[close_paren + 1 :].split()
        # /proc/PID/stat field 22 (starttime); tail begins at field 3.
        start_ticks = int(fields[19])
        uptime = float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])
        process_started = time.time() - uptime + start_ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, ZeroDivisionError):
        return None
    return process_started > marker_mtime + _PROCESS_START_TOLERANCE_SECONDS


def _remove_if_unchanged(snapshot) -> None:
    """Remove a stale marker without deleting a concurrently replaced one."""
    try:
        current = UPDATE_ACTIVITY_FLAG.stat()
        if (current.st_dev, current.st_ino, current.st_mtime_ns) != (
            snapshot.st_dev, snapshot.st_ino, snapshot.st_mtime_ns
        ):
            return
        UPDATE_ACTIVITY_FLAG.unlink(missing_ok=True)
    except OSError:
        pass


def is_system_update_active() -> bool:
    """Return whether the recorded update process is still alive.

    Empty or unreadable markers are briefly treated as active to avoid racing
    the exclusive marker creation. A malformed marker older than that grace
    period, dead PID, or marker whose PID was reused is removed automatically.
    """
    try:
        snapshot = UPDATE_ACTIVITY_FLAG.stat()
        raw_pid = UPDATE_ACTIVITY_FLAG.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return False
    except OSError:
        return UPDATE_ACTIVITY_FLAG.exists()

    if not raw_pid:
        if time.time() - snapshot.st_mtime > _MARKER_WRITE_GRACE_SECONDS:
            _remove_if_unchanged(snapshot)
            return False
        return True
    try:
        pid = int(raw_pid)
    except ValueError:
        if time.time() - snapshot.st_mtime > _MARKER_WRITE_GRACE_SECONDS:
            _remove_if_unchanged(snapshot)
            return False
        return True
    if pid <= 0:
        _remove_if_unchanged(snapshot)
        return False

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        _remove_if_unchanged(snapshot)
        return False
    except PermissionError:
        return True
    except OSError:
        return UPDATE_ACTIVITY_FLAG.exists()

    if _process_started_after(pid, snapshot.st_mtime):
        _remove_if_unchanged(snapshot)
        return False
    return True


def begin_system_update() -> int | None:
    """Create the marker exclusively and return its owner PID.

    Returns ``None`` if another live update already owns the marker or if the
    marker cannot safely be created.
    """
    try:
        UPDATE_ACTIVITY_FLAG.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None

    for attempt in range(2):
        try:
            fd = os.open(
                UPDATE_ACTIVITY_FLAG,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                stream.write(str(os.getpid()))
                stream.flush()
                os.fsync(stream.fileno())
            try:
                UPDATE_RESULT_FILE.unlink(missing_ok=True)   # resultado de una ronda anterior
            except OSError:
                pass
            return os.getpid()
        except FileExistsError:
            if is_system_update_active():
                return None
            if attempt == 0:
                continue
            return None
        except OSError:
            return None
    return None


def _write_update_result(ok: bool) -> None:
    try:
        tmp = UPDATE_RESULT_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"ok": bool(ok), "ts": time.time()}),
                       encoding="utf-8")
        os.replace(tmp, UPDATE_RESULT_FILE)
    except OSError:
        pass


def consume_update_result() -> bool | None:
    """Return and clear the outcome of the last finished system update.

    ``True`` only when it finished successfully. ``False`` for an error or a
    cancellation, and ``None`` when there is no (recent) record, e.g. the
    owner crashed. Callers should re-check for updates only on ``True``.
    """
    try:
        data = json.loads(UPDATE_RESULT_FILE.read_text(encoding="utf-8"))
        UPDATE_RESULT_FILE.unlink(missing_ok=True)
        if time.time() - float(data.get("ts", 0)) > _RESULT_MAX_AGE_SECONDS:
            return None
        return bool(data.get("ok"))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def end_system_update(owner_pid: int | None = None,
                      success: bool | None = None) -> bool:
    """Remove the marker only when this process owns it.

    ``success`` records how the update ended (see :func:`consume_update_result`)
    *before* the marker disappears, so a watcher that sees the marker vanish
    always finds the result already written.
    """
    owner_pid = os.getpid() if owner_pid is None else owner_pid
    try:
        current = UPDATE_ACTIVITY_FLAG.read_text(encoding="ascii").strip()
        if current != str(owner_pid):
            return False
        if success is not None:
            _write_update_result(success)
        UPDATE_ACTIVITY_FLAG.unlink(missing_ok=True)
        return True
    except OSError:
        return False


_XBPS_WRITERS = frozenset({
    "xbps-install", "xbps-remove", "xbps-reconfigure", "xbps-pkgdb",
})


def _is_dry_run(args: list[str]) -> bool:
    if "--dry-run" in args:
        return True
    return any(
        a.startswith("-") and not a.startswith("--") and "n" in a[1:]
        for a in args
    )


def is_external_xbps_active() -> bool:
    """Return whether XBPS is modifying the system outside applet and GUI.

    Transactions started by the applet or the GUI own the activity marker and
    are not external. Dry runs are ignored. Any detection failure returns
    ``False`` so a broken probe can never suppress checks permanently.
    """
    if is_system_update_active():
        return False
    try:
        result = subprocess.run(
            ["pgrep", "-a", "-f", r"xbps-(install|remove|reconfigure|pkgdb)"],
            capture_output=True, text=True, timeout=2,
        )
    except Exception:
        return False
    own_pid = str(os.getpid())
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0] == own_pid:
            continue
        if os.path.basename(parts[1]) in _XBPS_WRITERS and not _is_dry_run(parts[2:]):
            return True
    return False
