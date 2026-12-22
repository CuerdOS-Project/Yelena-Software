# Vera_Shop — Task Manager

from __future__ import annotations

import os
import signal
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot

from core.i18n import tr

from .models import Package, Task, TaskType, TaskState, PackageSource
from .op_gate import op_gate
from . import appimage_backend as _appimage_backend
from . import flatpak_backend as _flatpak_backend
try:
    from . import xbps_backend as _xbps
except ImportError:
    _xbps = None  # type: ignore
try:
    from . import local_installer as _local
except ImportError:
    _local = None  # type: ignore

# Mismo PID file que escribe applet.py (ver applet.py: _APPLET_PID_FILE) y
# que ya lee ui/settings_page.py para reiniciar el applet.
_APPLET_PID_FILE = Path.home() / ".config" / "yl-soft" / "applet.pid"


def _is_applet_pid(pid: int) -> bool:
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return any(part.endswith(b"applet.py") or part.endswith(b"yl-soft-applet")
               for part in cmdline)


def _notify_applet_update_done() -> None:
    """Avisa al applet (si está corriendo) que una instalación/actualización/
    remoción terminó, vía SIGUSR2, para que reprograme su re-chequeo en
    vez de esperar al siguiente intervalo periódico (hasta 12h en modo
    background). El applet ya escucha SIGUSR2 (ver applet.py: _sig_usr2)
    pero nada se lo enviaba, así que esta notificación nunca llegaba."""
    try:
        pid = int(_APPLET_PID_FILE.read_text().strip())
        if _is_applet_pid(pid):
            os.kill(pid, signal.SIGUSR2)
    except (FileNotFoundError, ValueError, ProcessLookupError, PermissionError):
        pass
    except Exception:
        pass


_FINISHED_STATES = (TaskState.DONE, TaskState.FAILED, TaskState.CANCELLED)


# Intervalo mínimo entre señales de progreso hacia la GUI. Un instalador que
# imprime miles de líneas por segundo no debe encolar miles de eventos: la GUI
# lee el estado real de la tarea (task.read_log), así que basta con avisar a
# ritmo humano. Los latidos (≤1 s) garantizan que no quede nada rezagado.
_EMIT_INTERVAL = 0.06


class TaskWorker(QThread):
    progress_updated = Signal(str, int, str)   # task_id, percent, status_text
    task_finished    = Signal(str, bool, str)  # task_id, success, message
    choice_requested = Signal(str, str, list)  # task_id, pregunta, [[número, texto], ...]

    def __init__(self, task: Task, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.task = task
        self._choice: Optional[str] = None
        self._choice_event = threading.Event()
        task.ask_choice = self._ask_choice

    def _ask_choice(self, title: str, options: list) -> Optional[str]:
        """Bloquea el hilo del worker hasta que la GUI devuelve la elección."""
        self._choice = None
        self._choice_event.clear()
        self.choice_requested.emit(self.task.id, title, options)
        while not self._choice_event.wait(0.25):
            if self.task.cancel_event.is_set():
                return None
        return self._choice

    def set_choice(self, value: Optional[str]) -> None:
        self._choice = value
        self._choice_event.set()

    def _pump(self, steps) -> None:
        """Consume el generador del backend emitiendo progreso con límite de ritmo."""
        task = self.task
        last = 0.0
        pending = None
        for progress, status in steps:
            task.progress = progress
            task.status_text = status
            now = time.monotonic()
            if now - last >= _EMIT_INTERVAL:
                self.progress_updated.emit(task.id, progress, status)
                last = now
                pending = None
            else:
                pending = (progress, status)
        if pending is not None:
            self.progress_updated.emit(task.id, *pending)

    def run(self):
        task = self.task
        task.state = TaskState.RUNNING

        if task.package.source == PackageSource.LOCAL and _local:
            backend = None  # local usa run_local_*_task directamente
            try:
                if task.task_type == TaskType.LOCAL_REMOVE:
                    gen = _local.run_local_remove_task(task)
                elif task.task_type == TaskType.LOCAL_REINSTALL:
                    gen = _local.run_local_reinstall_task(task)
                else:
                    gen = _local.run_local_task(task)
                self._pump(gen)
            except Exception as e:
                task.state = TaskState.FAILED
                task.error_message = str(e)
                self.task_finished.emit(task.id, False, str(e))
                return
            success = task.state == TaskState.DONE
            self.task_finished.emit(
                task.id,
                success,
                "Done" if success else task.error_message,
            )
            return

        if task.package.source == PackageSource.FLATPAK:
            backend = _flatpak_backend
        elif task.package.source == PackageSource.APPIMAGE:
            backend = _appimage_backend
        else:
            backend = _xbps

        try:
            self._pump(backend.run_task(task))
        except Exception as e:
            if task.cancel_event.is_set():
                task.state = TaskState.CANCELLED
                message = "Cancelled"
            else:
                task.state = TaskState.FAILED
                task.error_message = str(e)
                message = str(e)
            self.task_finished.emit(task.id, False, message)
            return

        success = task.state == TaskState.DONE
        self.task_finished.emit(
            task.id,
            success,
            "Done" if success else task.error_message,
        )


class TaskManager(QObject):
    """
    Cola central de tareas.
    Ejecuta una sola tarea a la vez, en orden de llegada, y espera mientras
    una operación de Actualizaciones esté en curso (ver op_gate).
    Nuevas llamadas a submit() siempre se encolan aunque haya tareas activas.
    """

    task_added     = Signal(object)         # Task
    task_started   = Signal(str)            # task_id (pasó de la cola a ejecutarse)
    task_updated   = Signal(str, int, str)  # task_id, progress, status
    task_completed = Signal(str, bool, str) # task_id, success, message
    task_cancelled = Signal(str)            # task_id
    task_removed   = Signal(str)            # task_id (quitada de la lista)

    _MAX_CONCURRENT = 1
    # Tareas terminadas que se conservan en el historial (cada una retiene su
    # log); las más antiguas se descartan solas para que la memoria no crezca
    # sin límite tras días de uso.
    _MAX_FINISHED_HISTORY = 100

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._tasks:   dict[str, Task]       = {}
        self._workers: dict[str, TaskWorker] = {}
        self._queue:   list[str]             = []
        op_gate.changed.connect(self._try_start_next)

    # Public

    def submit(self, package: Package, task_type: TaskType,
               extra_packages: Optional[list[str]] = None) -> Task:
        """
        Encola una nueva tarea. Si hay un slot libre, arranca inmediatamente;
        de lo contrario espera en la cola FIFO.
        Siempre es seguro llamar mientras hay otras tareas en curso.
        """
        task = Task(
            id=str(uuid.uuid4()),
            package=package,
            task_type=task_type,
            extra_packages=list(extra_packages or []),
        )
        self._tasks[task.id] = task
        self._queue.append(task.id)
        self.task_added.emit(task)
        self._try_start_next()
        return task

    def cancel(self, task_id: str):
        """Cancela una tarea (si está corriendo, la termina; si está pendiente, la saca de la cola)."""
        task = self._tasks.get(task_id)
        if task and task.state in _FINISHED_STATES:
            return
        worker = self._workers.get(task_id)
        if worker and worker.isRunning():
            # Nunca terminar el QThread a la fuerza: el trabajo real se ejecuta
            # en un proceso hijo (a menudo pkexec/xbps-*). terminate() mata
            # solamente este hilo y deja ese hijo privilegiado huérfano, que
            # puede conservar el lock y completar la instalación tras cancelar.
            # Cada backend debe observar el evento y matar su propio grupo.
            if task:
                task.cancel_event.set()
                # Todos los backends deben registrar aquí su proceso raíz;
                # XBPS, Flatpak y FPM/AppImage quedan cubiertos por la misma
                # ruta de cancelación y sus grupos se aíslan individualmente.
                proc = task.active_process
                if proc is not None and proc.poll() is None:
                    # stream_process() crea una sesión/grupo propio. Terminar
                    # solo pkexec no basta: xbps-install puede seguir vivo.
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    except (ProcessLookupError, PermissionError, OSError):
                        pass
                    try:
                        proc.wait(timeout=0.25)
                    except Exception:
                        try:
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                        except (ProcessLookupError, PermissionError, OSError):
                            pass
            return
        if task:
            task.state = TaskState.CANCELLED
            task.finished_at = time.time()
        self._workers.pop(task_id, None)
        if task_id in self._queue:
            self._queue.remove(task_id)
        if task:
            self.task_cancelled.emit(task_id)
        # Intentar arrancar la siguiente tarea pendiente
        self._try_start_next()

    def retry(self, task_id: str) -> Optional[Task]:
        """Vuelve a encolar una tarea terminada (fallida/cancelada/lista)
        como una tarea nueva con el mismo paquete y tipo; la anterior se
        quita de la lista (la nueva pasa a «En curso»)."""
        old = self._tasks.get(task_id)
        if old is None or old.state not in _FINISHED_STATES:
            return None
        task = self.submit(old.package, old.task_type, old.extra_packages)
        self.remove_task(task_id)
        return task

    def shlib_conflicts(self, task_id: str) -> list[str]:
        """Paquetes instalados que hicieron fallar la tarea por librerías
        compartidas; vacío si el fallo fue de otro tipo."""
        task = self._tasks.get(task_id)
        if task is None or task.state != TaskState.FAILED:
            return []
        task.flush_log()
        from .xbps_error_handler import dependent_packages, shlib_conflict_packages
        text = "\n".join(task.log_lines)
        if task.task_type == TaskType.INSTALL:
            return shlib_conflict_packages(text)
        if task.task_type == TaskType.REMOVE:
            # Otros programas dependen de este: se pueden quitar en la
            # misma transacción (sin forzar con -f).
            return dependent_packages(text)
        return []

    def retry_with_conflicts(self, task_id: str) -> Optional[Task]:
        """Reintenta la instalación actualizando en la misma transacción los
        paquetes que causaban el conflicto de librerías."""
        pkgs = self.shlib_conflicts(task_id)
        old = self._tasks.get(task_id)
        if not pkgs or old is None:
            return None
        merged = list(dict.fromkeys([*old.extra_packages, *pkgs]))
        task = self.submit(old.package, old.task_type, merged)
        self.remove_task(task_id)
        return task

    def get(self, task_id: str) -> Optional[Task]:
        return self._tasks.get(task_id)

    def remove_task(self, task_id: str) -> bool:
        """Quita una tarea ya terminada del historial."""
        task = self._tasks.get(task_id)
        if task is None or task.state not in _FINISHED_STATES:
            return False
        del self._tasks[task_id]
        self.task_removed.emit(task_id)
        return True

    def clear_finished(self) -> int:
        """Quita del historial todas las tareas terminadas. Devuelve cuántas."""
        ids = [tid for tid, t in self._tasks.items() if t.state in _FINISHED_STATES]
        for tid in ids:
            self.remove_task(tid)
        return len(ids)

    @property
    def active_tasks(self) -> list[Task]:
        return [t for t in self._tasks.values()
                if t.state in (TaskState.RUNNING, TaskState.PENDING)]

    @property
    def all_tasks(self) -> list[Task]:
        return list(self._tasks.values())

    # Internals

    def _prune_history(self) -> None:
        finished = [t.id for t in self._tasks.values() if t.state in _FINISHED_STATES]
        for tid in finished[:max(0, len(finished) - self._MAX_FINISHED_HISTORY)]:
            self.remove_task(tid)

    def _try_start_next(self):
        """Arranca la siguiente tarea pendiente si no hay otra corriendo ni
        una operación de Actualizaciones en curso."""
        running = sum(1 for w in self._workers.values() if w.isRunning())
        while (running < self._MAX_CONCURRENT and self._queue
               and not op_gate.updates_active):
            task_id = self._queue.pop(0)
            task = self._tasks.get(task_id)
            if task and task.state == TaskState.PENDING:
                self._start_task(task)
                running += 1
        op_gate.set_tasks_active(bool(self.active_tasks))

    def _start_task(self, task: Task):
        task.state = TaskState.RUNNING
        task.started_at = time.time()
        worker = TaskWorker(task, parent=self)
        self._workers[task.id] = worker
        worker.progress_updated.connect(self._on_progress)
        worker.task_finished.connect(self._on_finished)
        worker.choice_requested.connect(self._on_choice_requested)
        # El worker tiene parent=self: sin esto cada tarea dejaba un QThread
        # terminado vivo para siempre (fuga lenta en sesiones largas).
        worker.finished.connect(worker.deleteLater)
        worker.start()
        self.task_started.emit(task.id)

    @Slot(str, str, list)
    def _on_choice_requested(self, task_id: str, title: str, options: list):
        worker = self._workers.get(task_id)
        if worker is None:
            return
        from PySide6.QtWidgets import QApplication, QInputDialog
        labels = [f"{num}. {text}" for num, text in options]
        label, ok = QInputDialog.getItem(
            QApplication.activeWindow(), tr("install"), title, labels, 0, False)
        worker.set_choice(options[labels.index(label)][0] if ok else None)

    @Slot(str, int, str)
    def _on_progress(self, task_id: str, progress: int, status: str):
        self.task_updated.emit(task_id, progress, status)

    @Slot(str, bool, str)
    def _on_finished(self, task_id: str, success: bool, message: str):
        self._workers.pop(task_id, None)
        _t = self._tasks.get(task_id)
        if _t is not None:
            _t.finished_at = time.time()
            _t.flush_log()
        self.task_completed.emit(task_id, success, message)

        # Notificación de escritorio
        task = self._tasks.get(task_id)
        if task:
            try:
                from .notifier import notify_task_done
                notify_task_done(task.package.name, task.task_type.value, success)
            except Exception:
                pass

            # Tras un INSTALL/UPDATE/REMOVE exitoso → sincronizar la base de
            # datos de actualizaciones pendientes y las cachés de paquetes
            if success and task.task_type in (TaskType.INSTALL, TaskType.UPDATE, TaskType.REMOVE):
                try:
                    if task.package.source != PackageSource.LOCAL:
                        from .updates_db import updates_db as _updates_db
                        real_name = getattr(task.package, "pkgname", "") or task.package.name
                        _updates_db.remove_applied(
                            [real_name], task.package.source.value
                        )
                except Exception as _e:
                    print(f"[task_manager] updates_db sync error: {_e}")

                # Avisar al applet para que reprograme su re-chequeo
                # (ver _notify_applet_update_done arriba). Solo tras una
                # ACTUALIZACIÓN: instalar o eliminar un paquete no genera
                # actualizaciones nuevas (updates_db.remove_applied ya
                # descuenta lo aplicado) y la comprobación completa que
                # dispara el applet sincroniza repos y bloquea la UI cada
                # vez que se quita un paquete.
                if task.task_type == TaskType.UPDATE:
                    _notify_applet_update_done()

            # Tras un REFRESH exitoso → sincronización adicional si hiciera falta
            if success and task.task_type == TaskType.REFRESH:
                pass

        # Arrancar siguiente tarea pendiente
        self._try_start_next()
        self._prune_history()
