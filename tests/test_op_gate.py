import threading
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from backend import task_manager as tm
from backend.models import Package, TaskState, TaskType
from backend.op_gate import op_gate

_app = QApplication.instance() or QApplication([])


def _pump(cond, timeout=3.0):
    import time
    end = time.time() + timeout
    while time.time() < end:
        _app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class SerialQueueTests(unittest.TestCase):
    def setUp(self):
        op_gate.set_updates_active(False)
        self.started = []
        self.release = {}
        outer = self

        def fake_run(worker):
            task = worker.task
            outer.started.append(task.package.name)
            ev = outer.release.setdefault(task.package.name, threading.Event())
            ev.wait(3)
            from backend.models import TaskState as S
            task.state = S.DONE
            worker.task_finished.emit(task.id, True, "Done")

        self.patch = patch.object(tm.TaskWorker, "run", fake_run)
        self.patch.start()
        self.mgr = tm.TaskManager()

    def tearDown(self):
        for ev in self.release.values():
            ev.set()
        _pump(lambda: not self.mgr.active_tasks)
        self.patch.stop()
        op_gate.changed.disconnect(self.mgr._try_start_next)
        op_gate.set_tasks_active(False)
        op_gate.set_updates_active(False)

    def _submit(self, name, kind=TaskType.INSTALL):
        return self.mgr.submit(Package(id=f"xbps:{name}", name=name, summary=""), kind)

    def _states(self, *tasks):
        return [t.state for t in tasks]

    def test_tasks_run_one_by_one_in_arrival_order(self):
        a = self._submit("a")
        b = self._submit("b", TaskType.REMOVE)
        c = self._submit("c")
        self.assertTrue(_pump(lambda: self.started == ["a"]))
        self.assertEqual(self._states(a, b, c),
                         [TaskState.RUNNING, TaskState.PENDING, TaskState.PENDING])
        self.assertTrue(op_gate.tasks_active)
        self.release.setdefault("a", threading.Event()).set()
        self.assertTrue(_pump(lambda: self.started == ["a", "b"]))
        self.assertEqual(c.state, TaskState.PENDING)
        self.release["b"].set()
        self.assertTrue(_pump(lambda: self.started == ["a", "b", "c"]))
        self.release["c"].set()
        self.assertTrue(_pump(lambda: not op_gate.tasks_active))

    def test_tasks_wait_while_an_update_operation_runs(self):
        op_gate.set_updates_active(True)
        a = self._submit("a")
        _pump(lambda: False, 0.3)
        self.assertEqual(a.state, TaskState.PENDING)
        self.assertEqual(self.started, [])
        self.assertTrue(op_gate.tasks_active)
        op_gate.set_updates_active(False)
        self.assertTrue(_pump(lambda: self.started == ["a"]))
        self.release["a"].set()
        self.assertTrue(_pump(lambda: not op_gate.tasks_active))

    def test_retry_replaces_the_failed_task(self):
        op_gate.set_updates_active(True)
        a = self._submit("a")
        a.state = TaskState.FAILED
        b = self.mgr.retry(a.id)
        self.assertIsNone(self.mgr.get(a.id))
        self.assertIs(self.mgr.get(b.id), b)
        self.assertEqual(b.state, TaskState.PENDING)


if __name__ == "__main__":
    unittest.main()
