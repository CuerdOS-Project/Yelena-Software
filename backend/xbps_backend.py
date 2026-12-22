# Vera_Shop — XBPS backend (Void Linux)

from __future__ import annotations

import glob
import plistlib
import re
import shutil
import subprocess
from typing import Iterator, List, Optional

from .models import Package, PackageSource, PackageStatus, Task, TaskType, TaskState

_XBPS_QUERY   = shutil.which("xbps-query")
_XBPS_INSTALL = shutil.which("xbps-install")
_XBPS_REMOVE  = shutil.which("xbps-remove")
_ICON_TOKEN_RE = re.compile(r"[a-z0-9]+")


def xbps_available() -> bool:
    return bool(_XBPS_QUERY)


# Icon hints

_ICON_MAP: dict[str, str] = {
    "firefox":      "firefox",
    "chromium":     "chromium",
    "vlc":          "vlc",
    "gimp":         "gimp",
    "inkscape":     "inkscape",
    "libreoffice":  "libreoffice-writer",
    "code":         "com.visualstudio.code",
    "vim":          "vim",
    "neovim":       "nvim",
    "git":          "git",
    "python3":      "python3",
    "nodejs":       "nodejs",
    "obs":          "com.obsproject.Studio",
    "blender":      "blender",
    "krita":        "krita",
    "htop":         "utilities-system-monitor",
    "bash":         "utilities-terminal",
    "zsh":          "utilities-terminal",
    "curl":         "network-workgroup",
    "wget":         "network-workgroup",
    "mpv":          "mpv",
    "thunderbird":  "thunderbird",
    "telegram":     "telegram",
    "steam":        "steam",
    "wine":         "wine",
}
_ICON_KEYS_BY_LENGTH = tuple(sorted(_ICON_MAP, key=len, reverse=True))


def _guess_icon(name: str) -> str:
    """Elige el alias de icono más cercano conocido, o prueba el nombre real.

    Se reconocen tokens exactos y prefijos/sufijos comunes del nombre del
    paquete (p. ej. ``vlc-plugins``, ``libvlc`` o ``vlc-devel``). La UI
    intenta primero este nombre en el tema; si no existe, usa el fallback
    genérico de paquete para XBPS.
    """
    lower = name.lower()
    tokens = _ICON_TOKEN_RE.findall(lower)
    # Los alias más largos tienen prioridad para evitar coincidencias
    # parciales menos específicas.
    for key in _ICON_KEYS_BY_LENGTH:
        if any(token == key or (token.startswith("lib") and token.endswith(key)) for token in tokens):
            return _ICON_MAP[key]
    return name


# Íconos de respaldo por categoría (se guardan como tag "_category_icon:"
# y AppIconWidget los usa si ni el alias ni el nombre real del paquete
# están en el tema de íconos instalado — mismo mecanismo que ya usa
# flatpak_backend.py).
_CATEGORY_ICONS: dict[str, str] = {
    "Internet":      "network-workgroup",
    "Multimedia":    "multimedia-player",
    "Graphics":      "applications-graphics",
    "Games":         "applications-games",
    "Development":   "utilities-terminal",
    "Utilities":     "utilities-file-archiver",
    "System":        "applications-system",
    "Science":       "applications-science",
    "Education":     "applications-science",
    "Libraries":     "application-x-executable",
    "Other":         "application-x-executable",
}


def _category_icon_tag(category: str) -> str:
    icon = _CATEGORY_ICONS.get(category, "application-x-executable")
    return f"_category_icon:{icon}"


# Category mapping

_SECTION_MAP: dict[str, str] = {
    "www":           "Internet",
    "network":       "Internet",
    "mail":          "Internet",
    "multimedia":    "Multimedia",
    "audio":         "Multimedia",
    "video":         "Multimedia",
    "graphics":      "Graphics",
    "games":         "Games",
    "game":          "Games",
    "devel":         "Development",
    "development":   "Development",
    "editors":       "Development",
    "utils":         "Utilities",
    "utilities":     "Utilities",
    "system":        "System",
    "base-system":   "System",
    "science":       "Science",
    "education":     "Education",
    "fonts":         "Other",
    "libs":          "Libraries",
}


def _map_section(section: str) -> str:
    key = section.lower().strip()
    return _SECTION_MAP.get(key, "Other")


def _parse_size_bytes(value: str) -> int:
    """Convierte tamaños de `xbps-query` ("1234", "12MB", "3.5 KiB", "7M")
    a bytes. xbps humaniza con base 1024 aunque escriba KB/MB/GB."""
    match = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(B|KB|KiB|K|MB|MiB|M|GB|GiB|G)?\b", value or "", re.I)
    if not match:
        return 0
    number = float(match.group(1))
    unit = (match.group(2) or "B").lower()
    factor = {
        "b": 1,
        "k": 1024, "kb": 1024, "kib": 1024,
        "m": 1024 ** 2, "mb": 1024 ** 2, "mib": 1024 ** 2,
        "g": 1024 ** 3, "gb": 1024 ** 3, "gib": 1024 ** 3,
    }.get(unit, 1)
    return int(number * factor)


# Parsing

def _parse_fields(output: str) -> dict[str, str]:
    """Parsea la salida `clave: valor` de `xbps-query -S`. Las líneas con
    sangría (run_depends, long_desc…) continúan el valor de la clave previa."""
    fields: dict[str, str] = {}
    key = ""
    for line in (output or "").splitlines():
        if not line.strip():
            continue
        if line[0] in " \t" and key:
            fields[key] = f"{fields[key]} {line.strip()}".strip()
        elif ":" in line:
            k, _, v = line.partition(":")
            key = k.strip().lower()
            fields[key] = v.strip()
    return fields


def _parse_xbps_show(output: str, pkg_name: str) -> Optional[Package]:
    """Parse `xbps-query -S <pkg>` output into a Package."""
    return _package_from_fields(_parse_fields(output), pkg_name)


def _package_from_fields(fields: dict[str, str], pkg_name: str) -> Optional[Package]:
    if not fields:
        return None

    name = fields.get("pkgname", pkg_name)
    version = fields.get("pkgver", "").split("-")[-1] if fields.get("pkgver") else ""
    summary = fields.get("short_desc", f"{name} package")
    desc = fields.get("long_desc", summary) or summary
    section = fields.get("categories", "")
    category = _map_section(section)
    repository = fields.get("repository", "")
    homepage = fields.get("homepage", "")
    license_ = fields.get("license", "")
    maintainer = fields.get("maintainer", "")
    architecture = fields.get("architecture", fields.get("arch", ""))

    # `filename-size` es el tamaño del .xbps en el repositorio (= descarga).
    size_str = (fields.get("filename-size") or fields.get("download_size")
                or fields.get("size") or "0")
    disk_size_str = fields.get("installed_size", "0")
    size_bytes = _parse_size_bytes(size_str)
    disk_size_bytes = _parse_size_bytes(disk_size_str)

    raw_deps = fields.get("run_depends", fields.get("dependencies", ""))
    dependencies = [item for item in re.split(r"[\s,]+", raw_deps) if item]

    return Package(
        id=f"xbps:{name}",
        name=name,
        summary=summary,
        description=desc,
        version=version,
        source=PackageSource.XBPS,
        status=PackageStatus.NOT_INSTALLED,
        icon_name=_guess_icon(name),
        category=category,
        size_bytes=size_bytes,
        disk_size_bytes=disk_size_bytes,
        developer=maintainer,
        website=homepage,
        license=license_,
        architecture=architecture,
        repository=repository,
        dependencies=dependencies,
        tags=[_category_icon_tag(category)],
    )


# `xbps-query -l` (installed pkgs) and `xbps-query -Rs` (repo search) do NOT

def _parse_prop_line(line: str, props: List[str]) -> Optional[List[str]]:
    """Divide una línea de salida de `xbps-query -p a,b,c -l` en sus
    columnas. xbps-query separa las propiedades con tabulador; si el
    tabulador no está presente (versiones/locales distintas) probamos con
    2+ espacios como separador de respaldo."""
    if not line.strip():
        return None
    parts = line.split("\t")
    if len(parts) < len(props):
        parts = re.split(r"\s{2,}", line.strip())
    if len(parts) < len(props):
        return None
    return [p.strip() for p in parts[:len(props)]]


def _installed_props_map(props: List[str]) -> dict[str, dict[str, str]]:
    """Devuelve {pkgname: {prop: value}} para TODOS los paquetes instalados,
    con una sola llamada a xbps-query (sin importar cuántos paquetes haya
    instalados). `props` debe incluir "pkgname"."""
    if not _XBPS_QUERY:
        return {}
    if "pkgname" not in props:
        props = ["pkgname"] + list(props)
    try:
        # Repetir "-p" una vez por propiedad NO acumula: cada "-p" pisa al
        cmd = [_XBPS_QUERY, "-p", ",".join(props), "-l"]
        r = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=15,
        )
    except Exception:
        return {}

    result: dict[str, dict[str, str]] = {}
    for line in r.stdout.splitlines():
        cols = _parse_prop_line(line, props)
        if not cols:
            continue
        values = dict(zip(props, cols))
        name = values.get("pkgname")
        if name:
            result[name] = values
    return result


def _repo_props_map(props: List[str]) -> dict[str, dict[str, str]]:
    """Igual que `_installed_props_map` pero consultando los repositorios
    remotos (paquetes disponibles, instalados o no), también con una sola
    llamada a xbps-query."""
    if not _XBPS_QUERY:
        return {}
    if "pkgname" not in props:
        props = ["pkgname"] + list(props)
    try:
        # Ver nota en _installed_props_map: una sola "-p" con las
        # propiedades separadas por comas.
        cmd = [_XBPS_QUERY, "-R", "-p", ",".join(props), "-l"]
        r = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=25,
        )
    except Exception:
        return {}

    result: dict[str, dict[str, str]] = {}
    for line in r.stdout.splitlines():
        cols = _parse_prop_line(line, props)
        if not cols:
            continue
        values = dict(zip(props, cols))
        name = values.get("pkgname")
        if name:
            result[name] = values
    return result


def _size_from(values: Optional[dict[str, str]], *keys: str) -> int:
    """Extrae un tamaño en bytes de las primeras claves disponibles."""
    if not values:
        return 0
    for key in keys:
        raw = values.get(key, "")
        digits = re.sub(r"[^0-9]", "", raw)
        if digits:
            return int(digits)
    return 0


# Status check

def _check_installed(pkg_name: str) -> PackageStatus:
    if not _XBPS_QUERY:
        return PackageStatus.NOT_INSTALLED
    try:
        r = subprocess.run(
            [_XBPS_QUERY, pkg_name],
            capture_output=True, text=True, timeout=3,
        )
        if r.returncode == 0 and "state: installed" in r.stdout.lower():
            return PackageStatus.INSTALLED
    except Exception:
        pass
    return PackageStatus.NOT_INSTALLED


# Public API

def _parse_search_line(line: str) -> Optional[Package]:
    """Convierte una línea de `xbps-query -Rs` en Package (None si no es válida)."""
    # e.g. "[-] vim-9.0.0472_1  Vi IMproved, a highly configurable text editor"
    m = re.match(r"^\[([^\]]*)\]\s+(\S+?)-(\d\S*)\s+(.*)", line)
    if not m:
        # fallback for simpler format
        parts = line.split(None, 2)
        if len(parts) < 2:
            return None
        installed_flag = parts[0]
        name_ver = parts[1]
        summary = parts[2] if len(parts) > 2 else ""
        name_parts = name_ver.rsplit("-", 1)
        name = name_parts[0]
        version = name_parts[1] if len(name_parts) > 1 else ""
        is_installed = installed_flag == "[*]"
    else:
        installed_flag, name, version, summary = m.group(1), m.group(2), m.group(3), m.group(4)
        is_installed = installed_flag == "*"

    status = PackageStatus.INSTALLED if is_installed else PackageStatus.NOT_INSTALLED
    category = "Other"
    return Package(
        id=f"xbps:{name}",
        name=name,
        summary=summary.strip(),
        description=summary.strip(),
        version=version,
        source=PackageSource.XBPS,
        status=status,
        icon_name=_guess_icon(name),
        category=category,
        tags=[_category_icon_tag(category)],
    )


def search(query: str, limit: int = 5000) -> List[Package]:
    """Search XBPS repository for packages matching *query*."""
    if not _XBPS_QUERY:
        return []
    try:
        result = subprocess.run(
            [_XBPS_QUERY, "-Rs", query],
            capture_output=True, text=True, timeout=15,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []

    packages: List[Package] = []
    for line in result.stdout.strip().splitlines()[:limit]:
        pkg = _parse_search_line(line)
        if pkg is not None:
            packages.append(pkg)

    # No hacer aquí _repo_props_map(): esa llamada con `xbps-query -R -l`
    # recorre todos los paquetes del repositorio remoto y puede tardar mucho.
    # La búsqueda debe emitir los resultados en cuanto termina `-Rs`; el tamaño
    # es un dato secundario y queda en 0 para que la UI simplemente lo omita.
    # Si se necesita, debe consultarse bajo demanda en la pantalla de detalle.
    return packages


def iter_search(query: str, limit: int = 5000, should_stop=None):
    """Como `search`, pero genera cada Package en cuanto xbps-query lo imprime
    y deja de consumir (matando el proceso) si `should_stop()` es True."""
    if not _XBPS_QUERY:
        return
    from .line_stream import iter_lines, StreamTimeout
    count = 0
    try:
        for line in iter_lines([_XBPS_QUERY, "-Rs", query],
                               should_stop=should_stop, timeout=15, yield_idle=True):
            if line is None:          # latido: el proceso sigue callado
                yield None
                continue
            pkg = _parse_search_line(line)
            if pkg is None:
                continue
            yield pkg
            count += 1
            if count >= limit:
                return
    except StreamTimeout:
        return


def _query_fields(args: List[str]) -> dict[str, str]:
    try:
        r = subprocess.run(
            [_XBPS_QUERY, *args],
            capture_output=True, text=True, timeout=10,
            stdin=subprocess.DEVNULL,
        )
    except Exception:
        return {}
    return _parse_fields(r.stdout) if r.returncode == 0 else {}


def _query_dependencies(pkg_name: str, repo: bool) -> List[str]:
    """Dependencias directas (`xbps-query [-R] -x`), una por línea."""
    cmd = [_XBPS_QUERY] + (["-R"] if repo else []) + ["-x", pkg_name]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10,
                           stdin=subprocess.DEVNULL)
    except Exception:
        return []
    if r.returncode != 0:
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


_PKGVER_SUFFIX = re.compile(r"-[^-]*_\d+$")
_DEP_OPERATOR = re.compile(r"[<>=]")


def _base_name(token: str) -> str:
    """Normaliza `foo-1.0_1` o `foo>=1.0_1` a `foo`."""
    token = token.strip()
    if _DEP_OPERATOR.search(token):
        return _DEP_OPERATOR.split(token, 1)[0]
    return _PKGVER_SUFFIX.sub("", token)


def _load_pkgdb() -> dict:
    """Paquetes instalados leídos de la base de xbps en una sola pasada:
    {nombre: (instalado_automáticamente, dependencias, provee)}."""
    files = sorted(glob.glob("/var/db/xbps/pkgdb-*.plist"))
    if not files:
        return {}
    try:
        with open(files[-1], "rb") as fh:
            raw = plistlib.load(fh)
    except Exception:
        return {}
    return {
        name: (
            bool(info.get("automatic-install")),
            [_base_name(d) for d in info.get("run_depends") or []],
            [_base_name(d) for d in info.get("provides") or []],
        )
        for name, info in raw.items()
        if isinstance(info, dict) and "pkgver" in info
    }


def removal_plan(pkg_name: str) -> dict:
    """Qué más se quitaría junto con `pkg_name`.

    dependents: paquetes instalados que dependen de él (xbps los quita
    también). orphans: dependencias automáticas que, tras la eliminación,
    ningún otro paquete necesita.
    """
    db = _load_pkgdb()
    plan = {"dependents": [], "orphans": []}
    if pkg_name not in db:
        return plan

    providers: dict[str, list[str]] = {}
    for name, (_, _, provides) in db.items():
        for virtual in provides:
            providers.setdefault(virtual, []).append(name)

    deps: dict[str, set] = {}
    revdeps: dict[str, set] = {n: set() for n in db}
    for name, (_, run_deps, _) in db.items():
        deps[name] = {t for d in run_deps
                      for t in ([d] if d in db else providers.get(d, ()))
                      if t != name}
        for t in deps[name]:
            revdeps[t].add(name)

    removal, pending = {pkg_name}, [pkg_name]
    while pending:
        for r in revdeps[pending.pop()] - removal:
            removal.add(r)
            pending.append(r)
    plan["dependents"] = sorted(removal - {pkg_name})

    orphans: set = set()
    changed = True
    while changed:
        changed = False
        for dep in {d for n in removal for d in deps[n]} - removal:
            if db[dep][0] and revdeps[dep] <= removal:
                removal.add(dep)
                orphans.add(dep)
                changed = True
    plan["orphans"] = sorted(orphans)
    return plan


def get_details(pkg_name: str) -> Optional[Package]:
    """Fetch full details for a single XBPS package.

    Combina la ficha del repositorio (`-R -S`: tamaño de descarga, licencia,
    mantenedor, web) con la del paquete instalado (`-S`: tamaño en disco real)
    para que funcione igual con paquetes instalados y sin instalar."""
    if not _XBPS_QUERY:
        return None
    try:
        repo_fields = _query_fields(["-R", "-S", pkg_name])
        local_fields = _query_fields(["-S", pkg_name])
        fields = dict(repo_fields)
        for key, value in local_fields.items():
            if value and (key not in fields or not fields[key]):
                fields[key] = value
        if local_fields.get("installed_size"):
            fields["installed_size"] = local_fields["installed_size"]
        pkg = _package_from_fields(fields, pkg_name)
        if pkg:
            if not pkg.dependencies:
                pkg.dependencies = (_query_dependencies(pkg_name, repo=bool(repo_fields))
                                    or _query_dependencies(pkg_name, repo=not repo_fields))
            pkg.status = _check_installed(pkg_name)
        return pkg
    except Exception:
        return None


def list_installed() -> List[Package]:
    """Return all installed XBPS packages."""
    if not _XBPS_QUERY:
        return []
    try:
        r = subprocess.run(
            [_XBPS_QUERY, "-l"],
            capture_output=True, text=True, timeout=30,
        )
    except Exception:
        return []

    packages = []
    for line in r.stdout.splitlines():
        # ii name-version  description
        m = re.match(r"^ii\s+(\S+?)-(\d\S*)\s+(.*)", line)
        if not m:
            continue
        name, version, desc = m.group(1), m.group(2), m.group(3)
        category = "Other"
        packages.append(Package(
            id=f"xbps:{name}",
            name=name,
            summary=desc.strip(),
            version=version,
            source=PackageSource.XBPS,
            status=PackageStatus.INSTALLED,
            icon_name=_guess_icon(name),
            category=category,
            tags=[_category_icon_tag(category)],
        ))

    # Una única consulta extra (no una por paquete) para rellenar el tamaño
    # de TODOS los paquetes instalados de golpe.
    if packages:
        size_map = _installed_props_map(["pkgname", "installed_size"])
        for pkg in packages:
            pkg.size_bytes = _size_from(size_map.get(pkg.name), "installed_size")
    return packages


def list_upgradable() -> List[Package]:
    """Check for available XBPS updates (dry-run)."""
    if not _XBPS_INSTALL:
        return []
    try:
        r = subprocess.run(
            [_XBPS_INSTALL, "-un"],
            capture_output=True, text=True, timeout=20,
        )
    except Exception:
        return []

    packages = []
    for line in r.stdout.splitlines():
        # e.g. "Name-1.2.3_1 update ..."
        parts = line.split()
        if len(parts) < 1:
            continue
        name_ver = parts[0]
        name_parts = name_ver.rsplit("-", 1)
        name = name_parts[0]
        category = "Other"
        packages.append(Package(
            id=f"xbps:{name}",
            name=name,
            summary="Update available",
            source=PackageSource.XBPS,
            status=PackageStatus.UPDATE_AVAILABLE,
            icon_name=_guess_icon(name),
            category=category,
            tags=[_category_icon_tag(category)],
        ))
    return packages


def run_task(task: Task) -> Iterator[tuple[int, str]]:
    """
    Execute an XBPS task (install/remove/update/refresh).
    Yields (progress_percent, status_text) tuples.
    """
    from .agent_yelena import AgentError, build_xbps_command, ensure_policy

    # `name` es el nombre "bonito" para la UI; el identificador real que
    pkg_name = task.package.pkgname or task.package.name

    if task.task_type == TaskType.INSTALL:
        cmd = build_xbps_command(
            "install", ["-y", pkg_name, *task.extra_packages])
    elif task.task_type == TaskType.REMOVE:
        cmd = build_xbps_command(
            "remove", ["-y", pkg_name, *task.extra_packages])
    elif task.task_type == TaskType.UPDATE:
        cmd = build_xbps_command("install", ["-yu", pkg_name])
    elif task.task_type == TaskType.REFRESH:
        cmd = build_xbps_command("install", ["-S"])
    else:
        return

    if task.task_type == TaskType.REMOVE:
        yield (0, f"Preparando desinstalación de «{pkg_name}»…")
    else:
        yield (0, f"Starting {task.task_type.value}…")

    from .xbps_error_handler import check_xbps_health
    health_issue = check_xbps_health()
    if health_issue is not None:
        task.state = TaskState.FAILED
        task.error_message = health_issue.message
        yield (100, f"Error: {health_issue.message}")
        return

    try:
        # No ejecutar pkcheck antes: pkexec es quien debe solicitar y validar
        # la autorización para esta operación. Hacer ambas cosas abría dos
        # diálogos consecutivos para el mismo proceso.
        ensure_policy()
    except (OSError, AgentError) as e:
        yield (100, f"Error: {e}")
        task.state = TaskState.FAILED
        task.error_message = str(e)
        return

    # La autorización puede tardar y el usuario puede cancelar durante ese
    # diálogo. No iniciar nunca el proceso privilegiado después de esa
    # cancelación, aunque la autorización haya terminado correctamente.
    if task.cancel_event.is_set():
        task.state = TaskState.CANCELLED
        task.error_message = "Operación cancelada."
        yield (100, task.error_message)
        return

    progress = 5
    is_remove = task.task_type == TaskType.REMOVE

    from .process_stream import stream_process
    cancelled = False
    exit_code = 1
    for kind, value in stream_process(
        cmd,
        cancel_event=task.cancel_event,
        process_callback=lambda proc: setattr(task, "active_process", proc),
    ):
        if kind == "status" and value == "cancel":
            cancelled = True
            yield (progress, "Cancelando operación…")
            continue
        if kind == "cancelled":
            cancelled = True
            continue
        if kind == "exit":
            exit_code = int(value)
            continue
        if kind != "output":
            continue
        line = str(value).rstrip()
        task.add_log(line)

        if is_remove:
            # Mensajes específicos de desinstalación XBPS
            line_lower = line.lower()
            if "removing" in line_lower or "uninstalling" in line_lower:
                progress = min(progress + 12, 55)
                # xbps imprime "Removing `pkg-x.y_1' ..."
                pkg_display = pkg_name
                if "`" in line:
                    try:
                        pkg_display = line.split("`")[1].split("'")[0]
                    except IndexError:
                        pass
                yield (progress, f"Desinstalando paquete «{pkg_display}»…")
                continue
            elif "purging" in line_lower:
                progress = min(progress + 8, 70)
                yield (progress, "Eliminando archivos de configuración…")
                continue
            elif "running" in line_lower and "post-remove" in line_lower:
                progress = min(progress + 6, 80)
                yield (progress, "Ejecutando scripts de post-desinstalación…")
                continue
            elif "obsolete" in line_lower or "removing obsolete" in line_lower:
                progress = min(progress + 4, 85)
                yield (progress, "Eliminando entradas obsoletas…")
                continue
        else:
            if "Downloading" in line:
                progress = min(progress + 4, 60)
            elif "Unpacking" in line:
                progress = min(progress + 5, 80)
            elif "Configuring" in line:
                progress = min(progress + 5, 90)
            elif "installed" in line.lower():
                progress = min(progress + 3, 95)

        yield (progress, line)

    if cancelled or task.cancel_event.is_set():
        task.state = TaskState.CANCELLED
        task.error_message = "Operación cancelada."
        yield (100, task.error_message)
        return

    if exit_code == 0:
        if is_remove:
            # Informar actualización de la base de datos XBPS
            yield (90, f"Paquete «{pkg_name}» desinstalado. Actualizando base de datos…")
            # Sincronizar índices XBPS para reflejar que el paquete ya no existe
            if _XBPS_INSTALL:
                try:
                    subprocess.run(
                        [_XBPS_INSTALL, "-S"],
                        capture_output=True, timeout=15,
                    )
                except Exception:
                    pass
            yield (97, "Lista de paquetes de CuerdOS actualizada.")
        yield (100, "Done.")
        task.state = TaskState.DONE
    else:
        from .xbps_error_handler import classify_error
        task.flush_log()
        tail = "\n".join(task.log_lines[-15:])
        xbps_err = classify_error(tail, exit_code)
        task.state = TaskState.FAILED
        task.error_message = xbps_err.message
        yield (100, f"Failed (exit {exit_code}): {xbps_err.message}")


# Compatibility helpers (previously in backend_xbps.py)

def _get_xbps_installed_version(pkg_name: str) -> str:
    """Devuelve la versión instalada de un paquete XBPS (sin el nombre)."""
    if not _XBPS_QUERY:
        return "—"
    try:
        r = subprocess.run(
            [_XBPS_QUERY, "-p", "pkgver", pkg_name],
            capture_output=True, text=True, timeout=3,
        )
        if r.returncode == 0:
            pkgver = r.stdout.strip()   # "firefox-120.0_1"
            if "-" in pkgver:
                return pkgver.rsplit("-", 1)[1]
            return pkgver or "—"
    except Exception:
        pass
    return "—"


def _get_xbps_arch(pkg_name: str) -> str:
    """Devuelve la arquitectura de un paquete XBPS instalado."""
    if _XBPS_QUERY:
        try:
            r = subprocess.run(
                [_XBPS_QUERY, "-p", "architecture", pkg_name],
                capture_output=True, text=True, timeout=3,
            )
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except Exception:
            pass
    # Fallback: arquitectura del sistema
    try:
        import platform
        return platform.machine()
    except Exception:
        return ""


def _installed_versions_bulk() -> dict:
    """{nombre: versión} de todos los paquetes instalados con UNA sola llamada."""
    if not _XBPS_QUERY:
        return {}
    try:
        r = subprocess.run([_XBPS_QUERY, "-l"], capture_output=True, text=True,
                           timeout=15, stdin=subprocess.DEVNULL)
    except Exception:
        return {}
    out = {}
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and "-" in parts[1]:
            name, ver = parts[1].rsplit("-", 1)
            out[name] = ver
    return out


_PER_PKG_BUDGET = 10.0


def get_updates() -> List[dict]:
    """
    Devuelve actualizaciones pendientes como lista de dicts.

    `xbps-install -un` lista los paquetes que SE INSTALARÁN (versión NUEVA).
    Formatos posibles:
      Columnar (xbps >= 0.59):  Name\\tVersion\\tArch\\t...
        firefox  121.0_1  x86_64  ...
      Pkgver antiguo:
        firefox-121.0_1  ...

    La versión ACTUALMENTE INSTALADA y la arquitectura se obtienen con una
    consulta por paquete (xbps-query -p pkgver / -p architecture). El
    intento anterior de resolverlas de golpe con "-p prop1,prop2,..." no
    devolvía resultados fiables en todas las versiones/formatos de salida
    de xbps-query, así que se usa aquí el método simple y ya verificado.
    """
    if not _XBPS_INSTALL:
        return []
    try:
        r = subprocess.run(
            [_XBPS_INSTALL, "-un"],
            capture_output=True, text=True, timeout=20,
            stdin=subprocess.DEVNULL,
        )
    except Exception:
        return []

    import time as _t
    _installed = _installed_versions_bulk()
    _t_end = _t.monotonic() + _PER_PKG_BUDGET

    # Patrón para detectar "nombre-version_rev" (formato pkgver antiguo)
    _pkgver_re = re.compile(r'^(.+?)-(\d\S+)$')

    updates = []
    for line in r.stdout.splitlines():
        parts = line.split()
        if not parts:
            continue

        first = parts[0]

        # Saltar líneas de cabecera o separadores
        if first in ("Name", "---", "=====") or first.startswith("-"):
            continue

        m = _pkgver_re.match(first)
        if m:
            # Formato pkgver: "firefox-121.0_1" → name="firefox", new="121.0_1"
            name    = m.group(1)
            new_ver = m.group(2)
        else:
            # Formato columnar: parts[0]=name, parts[1]=new_version
            name    = first
            new_ver = parts[1] if len(parts) > 1 else "Available"

        if not name:
            continue

        # Versión instalada actualmente (consulta individual, fiable)
        cur_ver = _installed.get(name)
        if cur_ver is None and _t.monotonic() < _t_end:
            cur_ver = _get_xbps_installed_version(name)
        cur_ver = cur_ver or "—"

        # Arquitectura del paquete instalado (con presupuesto de tiempo total)
        if _t.monotonic() < _t_end:
            arch = _get_xbps_arch(name)
        else:
            import platform as _pf
            arch = _pf.machine()

        # Columnas de `xbps-install -un`:
        #   pkgver acción arch repositorio tamaño-instalado tamaño-descarga
        # (bytes). Si la salida no las trae quedan en 0 (se muestra vacío).
        install_size = download_size = 0
        if len(parts) >= 6 and parts[-1].isdigit() and parts[-2].isdigit():
            install_size, download_size = int(parts[-2]), int(parts[-1])

        updates.append({
            "name":            name,
            "current_version": cur_ver,
            "new_version":     new_ver,
            "type":            "xbps",
            "arch":            arch,
            "download_size":   download_size,
            "install_size":    install_size,
            "repo":            "CuerdOS",
            "icon_name":       _guess_icon(name),
        })

    return updates


# Refresh de repos con manejo de errores y reintentos

def refresh_repos_stream(max_retries: int = 2, retry_delay: float = 2.5,
                          is_cancelled=None):
    """
    Ejecuta `xbps-install -S` (sincroniza el índice/base de datos de los
    repos, con privilegios) emitiendo cada línea de salida en vivo, igual
    que antes, pero con dos mejoras:

    1. Comprueba la salud de XBPS (binarios presentes, DB no bloqueada)
       ANTES de lanzar el proceso, para dar un mensaje claro en vez de un
       fallo genérico.
    2. Si el intento falla por un motivo TRANSITORIO (red caída,
       repositorio bloqueado por otro proceso), reintenta automáticamente
       hasta *max_retries* veces con una pequeña espera entre intentos,
       en vez de rendirse al primer fallo de red.

    Yields: ("line", text) por cada línea de salida, o
            ("done", True/False) al terminar, o
            ("error", XbpsError) si falla definitivamente.

    *is_cancelled* es un callable opcional que, si devuelve True, corta
    el bucle de reintentos (para respetar la cancelación del usuario).
    """
    import time as _time
    from .xbps_error_handler import check_xbps_health, classify_error, cancelled_error
    from .agent_yelena import build_xbps_command, ensure_policy

    health_issue = check_xbps_health()
    if health_issue is not None:
        yield ("error", health_issue)
        return

    if not _XBPS_INSTALL:
        from .xbps_error_handler import XbpsError, ERR_NOT_FOUND
        yield ("error", XbpsError(
            code=ERR_NOT_FOUND,
            message="No se encontró xbps-install en el sistema.",
        ))
        return

    # Sincronizar el índice de repos (`-S`) escribe en /var/db/xbps, que
    # normalmente pertenece a root. Sin elevar privilegios este comando
    # fallaba en silencio (permiso denegado) y por eso los repos nunca se
    # sincronizaban de verdad: solo se recalculaban updates sobre el
    # índice local ya desactualizado. Se usa el mismo mecanismo
    # (pkexec/doas/sudo…) que el resto de operaciones xbps de la app.
    #
    # Se usa `-S` a secas (no `-Sun`) porque lo único que debe hacer este
    # paso es refrescar la base de datos de paquetes de los repos
    # (`/var/db/xbps/*-repodata`). El cálculo de qué paquetes tienen
    # actualización pendiente se hace aparte, sin privilegios, con
    # `xbps-install -un` (ver get_updates), una vez el índice ya está
    # sincronizado.
    cmd = build_xbps_command("install", ["-S"])

    attempt = 0
    last_tail: list[str] = []
    ensure_policy()
    while True:
        attempt += 1
        last_tail = []
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, start_new_session=True,
            )
        except Exception as exc:
            yield ("error", classify_error(str(exc)))
            return

        for line in iter(proc.stdout.readline, ""):
            if is_cancelled and is_cancelled():
                try:
                    proc.terminate()
                except Exception:
                    pass
                yield ("error", cancelled_error())
                return
            clean = line.rstrip()
            yield ("line", clean)
            if clean:
                last_tail.append(clean)
                del last_tail[:-20]

        proc.wait()
        if proc.returncode == 0:
            yield ("done", True)
            return

        xbps_err = classify_error("\n".join(last_tail), proc.returncode)
        if xbps_err.retryable and attempt <= max_retries:
            yield ("line", f"[!] {xbps_err.message} — reintentando "
                            f"({attempt}/{max_retries})…")
            _time.sleep(retry_delay)
            continue

        yield ("error", xbps_err)
        return


def build_install_cmds(updates: List[dict]) -> List[List[str]]:
    """
    Construye el comando xbps-install (SIN pkexec/sudo) para instalar
    TODAS las actualizaciones pendientes como una única actualización
    completa del sistema (`-Syu`: sincroniza repos + actualiza todo lo
    instalado), en vez de enumerar paquete por paquete.

    Se devuelve un único comando para que una actualización completa
    corresponda a una única invocación de pkexec. El comando se devuelve
    "en crudo" (sin privilegio); la interfaz lo pasa directamente por el
    puente agent-yelena, sin envolverlo en una shell.
    """
    xbps_install = shutil.which("xbps-install") or "xbps-install"
    has_xbps_updates = any(u.get("type") == "xbps" for u in updates)
    if not has_xbps_updates:
        return []
    return [[xbps_install, "-y", "-Syu"]]


def build_install_selected_cmds(packages: List[str]) -> List[List[str]]:
    """
    Construye un solo comando xbps-install (SIN pkexec/sudo) con los
    paquetes indicados, para que una selección del usuario use una sola
    invocación de pkexec y un solo diálogo de autenticación. Se conserva
    primero el orden prioritario, sin dividirlo en procesos distintos.
    """
    from . import provides as _provides

    xbps_install = shutil.which("xbps-install") or "xbps-install"
    if not packages:
        return []

    priority, rest = _provides.split_priority_xbps(packages)
    ordered = priority + rest
    return [[xbps_install, "-y", *ordered]] if ordered else []
