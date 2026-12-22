import tempfile
import unittest
from pathlib import Path

import core.settings as app_settings
from backend import xbps_backend
from backend.blacklist import filter_packages
from backend.models import Package, PackageSource
from backend.updates_db import UpdatesDB


class SecurityProfileDefaultsTests(unittest.TestCase):
    """El perfil de seguridad (Instaladas/Explorar) no debe relajarse."""

    def test_default_filters_stay_conservative(self):
        defaults = app_settings._system_defaults()
        self.assertEqual(defaults["search_show_hidden"], "false")
        self.assertEqual(defaults["omit_multilib"], "true")

    def test_blacklist_hides_library_and_runtime_packages(self):
        pkgs = [
            Package(id="xbps:glibc", name="glibc", summary="", source=PackageSource.XBPS),
            Package(id="xbps:firefox", name="firefox", summary="", source=PackageSource.XBPS),
            Package(id="flatpak:org.freedesktop.Platform", name="Platform", summary="",
                    source=PackageSource.FLATPAK, appstream_id="org.freedesktop.Platform"),
        ]
        names = [p.name for p in filter_packages(pkgs)]
        self.assertIn("firefox", names)
        self.assertNotIn("Platform", names)


class XbpsMetadataTests(unittest.TestCase):
    OUTPUT = (
        "pkgname: demo\npkgver: demo-1.2_1\nshort_desc: Demo\n"
        "maintainer: Dev <d@example.org>\nlicense: GPL-3.0-or-later\n"
        "homepage: https://example.org\ninstalled_size: 12MB\nfilename-size: 3MB\n"
        "run_depends:\n\tglibc>=2.36_1\n\tlibfoo>=1.0_1\n"
    )

    def test_sizes_license_maintainer_and_dependencies_are_parsed(self):
        pkg = xbps_backend._parse_xbps_show(self.OUTPUT, "demo")
        self.assertEqual(pkg.size_bytes, 3 * 1024 ** 2)
        self.assertEqual(pkg.disk_size_bytes, 12 * 1024 ** 2)
        self.assertEqual(pkg.license, "GPL-3.0-or-later")
        self.assertEqual(pkg.developer, "Dev <d@example.org>")
        self.assertEqual(pkg.website, "https://example.org")
        self.assertEqual(pkg.dependencies, ["glibc>=2.36_1", "libfoo>=1.0_1"])

    def test_size_units(self):
        self.assertEqual(xbps_backend._parse_size_bytes("1234"), 1234)
        self.assertEqual(xbps_backend._parse_size_bytes("2 KB"), 2048)
        self.assertEqual(xbps_backend._parse_size_bytes("1.5M"), int(1.5 * 1024 ** 2))


class UpdateSizesPersistenceTests(unittest.TestCase):
    def test_download_sizes_survive_the_pending_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = UpdatesDB(Path(tmp) / "u.db")
            db.save_pending([{"name": "a", "new_version": "2", "manager": "xbps",
                              "download_size": 5000, "install_size": 9000}])
            row = db.load_pending()[0][0]
            self.assertEqual((row["download_size"], row["install_size"]), (5000, 9000))


if __name__ == "__main__":
    unittest.main()
