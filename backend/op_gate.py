from PySide6.QtCore import QObject, Signal


class OperationGate(QObject):
    """Semáforo global: solo una cosa a la vez. Las tareas (instalar,
    desinstalar...) y las operaciones de Actualizaciones (buscar, actualizar,
    limpiar caché) se excluyen entre sí; lo que llega mientras el otro bando
    trabaja queda esperando y arranca cuando termina."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._updates = False
        self._tasks = False

    @property
    def updates_active(self) -> bool:
        return self._updates

    @property
    def tasks_active(self) -> bool:
        return self._tasks

    def set_updates_active(self, on: bool) -> None:
        if on != self._updates:
            self._updates = on
            self.changed.emit()

    def set_tasks_active(self, on: bool) -> None:
        if on != self._tasks:
            self._tasks = on
            self.changed.emit()


op_gate = OperationGate()
