"""Progreso real de una transacción de xbps a partir de su salida.

``xbps-install`` imprime, por fases, líneas como::

    foo-1.2_1.x86_64.xbps: 1234KB [avg rate: 5MB/s]     (descarga)
    foo-1.2_1: verifying RSA signature...                (verificación)
    foo-1.2_1: unpacking ...                             (instalación)
    foo-1.2_1: configuring ...                           (configuración)
    foo-1.2_1: updated successfully.

:class:`UpdateProgress` consume esas líneas una a una y devuelve, solo cuando
algo cambia, la fase, el paquete en curso y un contador ``n/total``. Es
tolerante: cualquier línea que no encaje se ignora sin romper nada.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# Orden de las fases: una fase posterior implica que las anteriores ya
# terminaron (así la barra no se queda corta si, por ejemplo, todo estaba
# ya en caché y no hubo descarga).
PHASE_DOWNLOAD = "download"
PHASE_VERIFY = "verify"
PHASE_INSTALL = "install"
PHASE_CONFIGURE = "configure"
# La verificación de firmas ocurre intercalada con las descargas (paquete a
# paquete), así que no es una fase propia: se ignora para no mostrar
# «Verificando» mientras aún se está descargando.
_ORDER = (PHASE_DOWNLOAD, PHASE_INSTALL, PHASE_CONFIGURE)

# ``nombre-1.2.3_1`` (con sufijo opcional ``.arch.xbps``) seguido de ``: mensaje``.
_LINE = re.compile(
    r"^(?P<pkgver>[A-Za-z0-9][A-Za-z0-9+._-]*-[0-9][^\s:]*?)"
    r"(?:\.(?:noarch|x86_64(?:-musl)?|i686|armv\d+l?(?:-musl)?|aarch64(?:-musl)?)\.xbps)?"
    r":\s*(?P<msg>.*)$"
)
_VERSION_SPLIT = re.compile(r"^(?P<name>.+)-(?P<ver>[0-9][^-]*)$")


@dataclass(frozen=True)
class ProgressInfo:
    phase: str
    package: str
    done: int
    total: int          # 0 = desconocido
    fraction: float     # 0.0 - 1.0 global (todas las fases)

    @property
    def counter(self) -> str:
        return f"{self.done}/{self.total}" if self.total else str(self.done)


def _name_of(pkgver: str) -> str:
    m = _VERSION_SPLIT.match(pkgver)
    return m.group("name") if m else pkgver


class UpdateProgress:
    def __init__(self, total: int = 0):
        self._total = max(0, int(total))
        self._seen: dict[str, set[str]] = {p: set() for p in _ORDER}
        self._phase_idx = -1
        self._last: Optional[tuple] = None

    @property
    def total(self) -> int:
        return self._total

    def _phase_for(self, line: str, msg: str) -> Optional[str]:
        low = msg.lower()
        head = line.split(":", 1)[0]
        if ".sig" in head:
            return None            # firma del paquete, no el paquete
        if head.endswith(".xbps"):
            return PHASE_DOWNLOAD
        if "unpacking" in low:
            return PHASE_INSTALL
        if "configuring" in low or "configured" in low:
            return PHASE_CONFIGURE
        return None

    def feed(self, line: str) -> Optional[ProgressInfo]:
        """Procesa una línea; devuelve información solo si cambió algo."""
        line = (line or "").strip()
        if not line:
            return None
        m = _LINE.match(line)
        if not m:
            return None
        phase = self._phase_for(line, m.group("msg"))
        if phase is None:
            return None
        pkgver = m.group("pkgver")
        idx = _ORDER.index(phase)
        if idx < self._phase_idx:
            return None            # línea rezagada de una fase ya superada
        self._phase_idx = idx
        self._seen[phase].add(pkgver)

        done = len(self._seen[phase])
        # Si xbps arrastra dependencias que no estaban en la lista, el total
        # conocido se queda corto: se ajusta en vez de mostrar "13/12".
        total = max(self._total, done) if self._total else 0
        info = ProgressInfo(phase, _name_of(pkgver), done, total,
                            self._fraction(idx, done, total))
        key = (info.phase, info.package, info.done)
        if key == self._last:
            return None
        self._last = key
        return info

    @staticmethod
    def _fraction(idx: int, done: int, total: int) -> float:
        if total <= 0:
            return 0.0
        per_phase = 1.0 / len(_ORDER)
        current = min(1.0, done / total)
        return min(1.0, idx * per_phase + current * per_phase)
