# yl-soft — Candado entre procesos para consultas de actualizaciones

from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

LOCK_PATH = Path.home() / ".config" / "yl-soft" / "check.lock"
_POLL_SECONDS = 0.25


@contextmanager
def check_lock(wait: float = 0.0) -> Iterator[bool]:
    """Serializa la consulta de actualizaciones entre la ventana y el applet.

    Entrega True si obtuvo el candado dentro de ``wait`` segundos y False si no;
    en ese caso el llamador decide si omite el trabajo o sigue sin candado.
    El sistema operativo lo libera aunque el proceso muera.
    """
    fd = None
    try:
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        yield True
        return
    acquired = False
    deadline = time.monotonic() + max(0.0, wait)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(_POLL_SECONDS)
        yield acquired
    finally:
        if acquired:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def is_busy() -> bool:
    with check_lock(0.0) as acquired:
        return not acquired
