import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import applet
except Exception:
    applet = None


@unittest.skipIf(applet is None, "PySide6 not available")
class GnomeDetectionTests(unittest.TestCase):
    def _env(self, **env):
        keys = ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "XDG_SESSION_DESKTOP")
        return patch.dict(os.environ, {**{k: "" for k in keys}, **env})

    def test_detects_plain_and_derived_gnome(self):
        for value in ("GNOME", "ubuntu:GNOME", "pop:GNOME", "GNOME-Classic:GNOME"):
            with self.subTest(value=value), self._env(XDG_CURRENT_DESKTOP=value):
                self.assertTrue(applet._is_gnome())

    def test_other_desktops_are_not_gnome(self):
        for value in ("KDE", "XFCE", "LXQt", "labwc"):
            with self.subTest(value=value), self._env(XDG_CURRENT_DESKTOP=value):
                self.assertFalse(applet._is_gnome())

    def test_gnome_without_watcher_has_no_usable_tray(self):
        with self._env(XDG_CURRENT_DESKTOP="ubuntu:GNOME"), \
                patch.object(applet.QSystemTrayIcon, "isSystemTrayAvailable", return_value=True), \
                patch.object(applet, "_has_status_notifier_watcher", return_value=False):
            self.assertFalse(applet._tray_actually_usable())

    def test_gnome_panel_uses_light_strokes(self):
        with self._env(XDG_CURRENT_DESKTOP="GNOME"), patch.dict(os.environ, {"YL_SOFT_TRAY_ICON": ""}):
            self.assertEqual(applet._detect_icon_variant(), "dark")

    def test_non_gnome_follows_palette_and_override(self):
        with self._env(XDG_CURRENT_DESKTOP="KDE"), patch.dict(os.environ, {"YL_SOFT_TRAY_ICON": ""}):
            with patch.object(applet, "_palette_is_dark", return_value=True):
                self.assertEqual(applet._detect_icon_variant(), "dark")
            with patch.object(applet, "_palette_is_dark", return_value=False):
                self.assertEqual(applet._detect_icon_variant(), "light")
        with patch.dict(os.environ, {"YL_SOFT_TRAY_ICON": "light"}):
            self.assertEqual(applet._detect_icon_variant(), "light")

    def test_sni_only_desktops(self):
        for value in ("GNOME", "Budgie:GNOME", "Pantheon"):
            with self.subTest(value=value), self._env(XDG_CURRENT_DESKTOP=value):
                self.assertTrue(applet._needs_status_notifier())
        for value in ("KDE", "XFCE", "LXQt", "X-Cinnamon", "MATE"):
            with self.subTest(value=value), self._env(XDG_CURRENT_DESKTOP=value):
                self.assertFalse(applet._needs_status_notifier())

    def test_tray_extension_state_missing_when_not_installed(self):
        with patch.dict(os.environ, {"HOME": "/nonexistent", "XDG_DATA_DIRS": "/nonexistent"}):
            self.assertEqual(applet._gnome_tray_extension_state(), "missing")

    def test_hint_mentions_appindicator_when_missing(self):
        with self._env(XDG_CURRENT_DESKTOP="GNOME"), \
                patch.object(applet, "_gnome_tray_extension_state", return_value="missing"):
            self.assertIn("AppIndicator", applet._gnome_tray_hint())

    def test_hint_mentions_enable_when_disabled(self):
        with self._env(XDG_CURRENT_DESKTOP="GNOME"), \
                patch.object(applet, "_gnome_tray_extension_state", return_value="disabled"):
            self.assertIn("gnome-extensions enable", applet._gnome_tray_hint())


if __name__ == "__main__":
    unittest.main()
