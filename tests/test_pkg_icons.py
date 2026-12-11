import os
import unittest
from pathlib import Path
from xml.etree import ElementTree

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "resources" / "icons" / "pkg"


class PackageTypeIconTests(unittest.TestCase):
    def test_three_svgs_exist_and_parse(self):
        for name in ("system", "flatpak", "appimage"):
            with self.subTest(name=name):
                path = PKG_DIR / f"{name}.svg"
                self.assertTrue(path.is_file(), str(path))
                self.assertTrue(ElementTree.parse(path).getroot().tag.endswith("svg"))

    def test_no_nested_svg_elements(self):
        # Qt (Svg Tiny 1.2) ignora los <svg> anidados y deja el icono vacío.
        for name in ("system", "flatpak", "appimage"):
            text = (PKG_DIR / f"{name}.svg").read_text(encoding="utf-8")
            self.assertEqual(text.count("<svg"), 1, name)

    def test_kind_detection(self):
        from ui.pkg_icons import pkg_kind
        self.assertEqual(pkg_kind({"type": "flatpak"}), "flatpak")
        self.assertEqual(pkg_kind({"manager": "appimage"}), "appimage")
        self.assertEqual(pkg_kind({"type": "xbps"}), "system")
        self.assertEqual(pkg_kind({}), "system")

    def test_pixmaps_render_and_differ(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from ui.pkg_icons import pkg_pixmap
        images = {k: pkg_pixmap(k, 26, 1.0).toImage() for k in ("system", "flatpak", "appimage")}
        for kind, img in images.items():
            opaque = sum(1 for x in range(img.width()) for y in range(img.height())
                         if img.pixelColor(x, y).alpha() > 0)
            self.assertGreater(opaque, 40, kind)
        self.assertNotEqual(images["flatpak"], images["appimage"])


if __name__ == "__main__":
    unittest.main()
