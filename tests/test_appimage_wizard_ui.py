import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QUrl, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from backend.models import Package, PackageSource, PackageStatus
from ui import appimage_wizard as wz

_app = QApplication.instance() or QApplication([])


def _drop(widget, path):
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(path)])
    ev = QDropEvent(QPointF(10, 10), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    widget.dropEvent(ev)


class WizardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Path(self.tmp.name) / "My_Player-1.0.AppImage"
        self.app.write_bytes(b"x" * 10)

    def test_drop_on_wizard_selects_and_replaces_file(self):
        w = wz.AppImageInstallWizard()
        _drop(w, str(self.app))
        self.assertTrue(w._file_page.isComplete())
        self.assertTrue(w._file_page.validatePage())
        self.assertEqual(w.data["name"], "My Player 1.0")
        other = Path(self.tmp.name) / "Other_App.AppImage"
        other.write_bytes(b"y")
        _drop(w, str(other))
        self.assertEqual(w._file_page.path, str(other))
        self.assertEqual(w.data["path"], str(other))
        self.assertEqual(w.data["name"], "Other App")

    def test_drop_ignores_non_appimage(self):
        w = wz.AppImageInstallWizard()
        _drop(w, str(Path(self.tmp.name) / "notes.txt"))
        self.assertEqual(w._file_page.path, "")

    def test_drop_from_later_page_returns_to_first(self):
        w = wz.AppImageInstallWizard(initial_path=str(self.app))
        w.show()
        _app.processEvents()
        w.next()
        self.assertEqual(w.currentId(), 1)
        other = Path(self.tmp.name) / "Other_App.AppImage"
        other.write_bytes(b"y")
        _drop(w, str(other))
        self.assertEqual(w.currentId(), 0)
        self.assertEqual(w.data["path"], str(other))

    def test_formats_follow_category_and_collect_selection(self):
        w = wz.AppImageInstallWizard(initial_path=str(self.app))
        w.data["category"] = "Audio"
        page = w.page(3)
        page.initializePage()
        self.assertEqual(page._list.count(), len(wz.appimage_profiles.profile_for("Audio").formats))
        self.assertTrue(page.validatePage())
        self.assertIn("audio/mpeg", w.data["mimes"])
        self.assertNotIn("video/mp4", w.data["mimes"])
        # al cambiar de categoría se re-siembran los formatos
        w.data["category"] = "Graphics"
        page.initializePage()
        page.validatePage()
        self.assertIn("image/png", w.data["mimes"])
        self.assertNotIn("audio/mpeg", w.data["mimes"])

    def test_invalid_custom_mime_blocks_page(self):
        w = wz.AppImageInstallWizard(initial_path=str(self.app))
        page = w.page(3)
        page.initializePage()
        page._custom.setText("bad mime!")
        with patch.object(QMessageBox, "warning") as warn:
            self.assertFalse(page.validatePage())
        warn.assert_called_once()

    def test_edit_mode_prefills_from_desktop_and_locks_name(self):
        desktop = Path(self.tmp.name) / "my.desktop"
        desktop.write_text(
            "[Desktop Entry]\nName=My Player\nComment=Plays\nIcon=/i.png\n"
            "Categories=AudioVideo;Video;\nMimeType=video/mp4;video/x-foo;\n"
            "Keywords=movie;\nTerminal=false\nExec=/x\n")
        pkg = Package(id="appimage:My Player", name="My Player", summary="Video",
                      source=PackageSource.APPIMAGE, status=PackageStatus.INSTALLED,
                      pkgname="My Player", source_path=str(self.app),
                      desktop_path=str(desktop), repository="FPM-local")
        w = wz.AppImageInstallWizard(edit_pkg=pkg)
        self.assertEqual(w.data["category"], "Video")
        self.assertEqual(w.data["description"], "Plays")
        self.assertTrue(w._file_page.isComplete())
        w.page(1).initializePage()
        self.assertFalse(w.page(1)._name.isEnabled())
        w.page(2).initializePage()
        fp = w.page(3)
        fp.initializePage()
        self.assertEqual(fp._custom.text(), "video/x-foo")  # MIME fuera del perfil
        self.assertTrue(fp.validatePage())
        self.assertEqual(set(w.data["mimes"]), {"video/mp4", "video/x-foo"})
        self.assertEqual(w.data["keywords"], "movie")


if __name__ == "__main__":
    unittest.main()
