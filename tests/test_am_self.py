import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend import am_self, appimage_backend


class AmSelfTests(unittest.TestCase):
    def setUp(self):
        am_self._latest_cache = (0.0, "")

    @patch.object(am_self, "cli_path", return_value="/home/u/.local/bin/appman")
    @patch.object(am_self, "installed_version", return_value="10.7-1")
    @patch.object(am_self.appimage_meta, "_get", return_value=b'#!/bin/sh\nAMVERSION="10.8-1"\n')
    def test_reports_update_when_online_version_is_higher(self, _get, _ver, _cli):
        update = am_self.pending_update()
        self.assertEqual(update["name"], am_self.AM_UPDATE_NAME)
        self.assertEqual(update["current_version"], "10.7-1")
        self.assertEqual(update["new_version"], "10.8-1")
        self.assertEqual(update["type"], "appimage")

    @patch.object(am_self, "cli_path", return_value="/usr/bin/am")
    @patch.object(am_self, "installed_version", return_value="10.7-1")
    @patch.object(am_self.appimage_meta, "_get", return_value=b'AMVERSION="10.7-1"\n')
    def test_no_update_when_versions_match(self, _get, _ver, _cli):
        self.assertIsNone(am_self.pending_update())

    @patch.object(am_self, "cli_path", return_value="/usr/bin/am")
    @patch.object(am_self, "installed_version", return_value="10.10-1")
    @patch.object(am_self.appimage_meta, "_get", return_value=b'AMVERSION="10.9-1"\n')
    def test_versions_compare_numerically(self, _get, _ver, _cli):
        self.assertIsNone(am_self.pending_update())

    @patch.object(am_self, "cli_path", return_value="/usr/bin/am")
    @patch.object(am_self, "installed_version", return_value="10.7-1")
    @patch.object(am_self.appimage_meta, "_get", return_value=None)
    def test_no_update_when_offline(self, _get, _ver, _cli):
        self.assertIsNone(am_self.pending_update())

    @patch.object(am_self, "cli_path", return_value=None)
    def test_no_update_without_cli(self, _cli):
        self.assertIsNone(am_self.pending_update())

    @patch.object(am_self.subprocess, "run")
    def test_installed_version_parses_cli_output(self, run):
        run.return_value = SimpleNamespace(stdout="10.7-1\n", returncode=0)
        self.assertEqual(am_self.installed_version("/usr/bin/am"), "10.7-1")
        run.return_value = SimpleNamespace(stdout="error: something\n", returncode=0)
        self.assertEqual(am_self.installed_version("/usr/bin/am"), "")

    @patch.object(am_self, "cli_path", return_value="/home/u/.local/bin/appman")
    def test_update_command_syncs_am(self, _cli):
        cmd = appimage_backend.update_command(am_self.AM_UPDATE_NAME)
        self.assertEqual(cmd, ["/home/u/.local/bin/appman", "-s"])
        self.assertTrue(am_self.is_command(cmd))
        self.assertFalse(am_self.is_command(["/usr/bin/fpm", "aimg", "update"]))

    @patch.object(appimage_backend, "am_fusion_status", return_value={"available": True, "enabled": True})
    @patch.object(appimage_backend, "list_installed", return_value=[])
    @patch.object(appimage_backend.am_self, "pending_update", return_value={"name": "AM"})
    def test_get_updates_includes_am(self, _pending, _list, _status):
        with patch("backend.appimage_meta.fetch_many"):
            self.assertEqual(appimage_backend.get_updates(), [{"name": "AM"}])


if __name__ == "__main__":
    unittest.main()
