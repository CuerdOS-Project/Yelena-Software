import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from backend.models import Package, PackageSource, Task, TaskState, TaskType
from ui.tasks_page import TaskRow, _GhostButton

_app = QApplication.instance() or QApplication([])


def _task(state, src=PackageSource.XBPS, logs=()):
    pkg = Package(id=f"{src.value}:demo", name="Demo", summary="x", source=src)
    t = Task(id="t1", package=pkg, task_type=TaskType.INSTALL, state=state)
    t.started_at = time.time() - 10
    if state in (TaskState.DONE, TaskState.FAILED, TaskState.CANCELLED):
        t.finished_at = t.started_at + 6
    for line in logs:
        t.add_log(line)
    return t


class TaskRowTests(unittest.TestCase):
    def test_footer_is_outside_the_console(self):
        row = TaskRow(_task(TaskState.DONE, logs=["uno", "dos"]))
        row.show()
        row.open_log()
        text = row._console.toPlainText()
        self.assertEqual(text, "uno\ndos")
        self.assertNotIn("===", text)
        self.assertTrue(row._footer_lbl.isVisible())
        self.assertNotIn("===", row._footer_lbl.text())

    def test_footer_hidden_while_running(self):
        row = TaskRow(_task(TaskState.RUNNING, logs=["a"]))
        row.show()
        row.open_log()
        self.assertFalse(row._footer_lbl.isVisible())

    def test_action_slot_follows_state(self):
        active = TaskRow(_task(TaskState.RUNNING))
        self.assertIs(active._slot.currentWidget(), active._cancel_btn)
        self.assertFalse(active._trash.isVisibleTo(active))
        done = TaskRow(_task(TaskState.DONE))
        self.assertIs(done._slot.currentWidget(), done._retry_btn)
        self.assertTrue(done._trash.isVisibleTo(done))

    def test_columns_align_across_states(self):
        a = TaskRow(_task(TaskState.RUNNING))
        b = TaskRow(_task(TaskState.DONE))
        for r in (a, b):
            r.resize(900, r.sizeHint().height())
            r.show()
        _app.processEvents()
        self.assertEqual(a._status.mapTo(a, a._status.rect().topLeft()).x(),
                         b._status.mapTo(b, b._status.rect().topLeft()).x())

    def test_meta_line_uses_svg_separator_not_text_glyphs(self):
        row = TaskRow(_task(TaskState.DONE))
        parts = row._sub.parts()
        self.assertGreaterEqual(len(parts), 2)
        for part in parts:
            for glyph in ("\u00b7", "\u2022", "=", ">"):
                self.assertNotIn(glyph, part)

    def test_source_icon_is_shown_for_every_backend(self):
        for src in (PackageSource.XBPS, PackageSource.FLATPAK, PackageSource.APPIMAGE):
            row = TaskRow(_task(TaskState.DONE, src=src))
            row.show()
            self.assertTrue(row._source.isVisible())
            self.assertFalse(row._source.pixmap().isNull())

    def test_toggle_is_flat_and_expands(self):
        row = TaskRow(_task(TaskState.DONE))
        self.assertIsInstance(row._toggle, _GhostButton)
        row.show()
        self.assertFalse(row._log_box.isVisible())
        row._toggle.click()
        self.assertTrue(row._log_box.isVisible())
        row._toggle.click()
        self.assertFalse(row._log_box.isVisible())


if __name__ == "__main__":
    unittest.main()
