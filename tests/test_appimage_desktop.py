import tempfile
import unittest
from pathlib import Path

from backend import appimage_desktop as desktop
from backend import appimage_profiles as profiles

SAMPLE = """[Desktop Entry]
Type=Application
Name=Foo
Exec="/home/u/Apps/Foo.AppImage"
Icon=foo
Categories=Utility;
Name[es]=Fu

[Desktop Action new]
Name=New
"""


class ProfilesTests(unittest.TestCase):
    def test_audio_and_video_carry_audiovideo_parent(self):
        self.assertEqual(profiles.desktop_categories("Audio"), ["AudioVideo", "Audio"])
        self.assertEqual(profiles.desktop_categories("Video"), ["AudioVideo", "Video"])

    def test_every_wizard_category_has_a_profile_with_valid_mimes(self):
        from ui.appimage_wizard import CATEGORIES
        for cat in CATEGORIES:
            self.assertIn(cat, profiles.PROFILES, cat)
            for fmt in profiles.profile_for(cat).formats:
                self.assertTrue(profiles.is_valid_mime(fmt.mime), fmt.mime)

    def test_mime_validation_and_split(self):
        self.assertTrue(profiles.is_valid_mime("x-scheme-handler/https"))
        self.assertFalse(profiles.is_valid_mime("not a mime"))
        self.assertFalse(profiles.is_valid_mime("a/b;Exec=evil"))
        self.assertEqual(profiles.split_mimes("a/b, c/d;a/b e/f"), ["a/b", "c/d", "e/f"])

    def test_main_category_prefers_specific_media_category(self):
        allowed = ["AudioVideo", "Audio", "Video", "Utility"]
        self.assertEqual(profiles.main_category(["AudioVideo", "Audio"], allowed), "Audio")
        self.assertEqual(profiles.main_category(["GTK"], allowed), "Utility")


class DesktopPatchTests(unittest.TestCase):
    def test_patch_keeps_other_groups_and_localized_keys(self):
        updates = desktop.build_updates(
            {"comment": "Hi", "category": "Audio", "mimes": ["audio/mpeg"],
             "keywords": "music, player", "terminal": False},
            '"/home/u/Apps/Foo.AppImage"')
        out = desktop.patch_text(SAMPLE, updates)
        entry = desktop.read_entry(out)
        self.assertEqual(entry["Categories"], "AudioVideo;Audio;")
        self.assertEqual(entry["MimeType"], "audio/mpeg;")
        self.assertEqual(entry["Keywords"], "music;player;")
        self.assertTrue(entry["Exec"].endswith("%U"))
        self.assertEqual(entry["Name"], "Foo")
        self.assertIn("Name[es]=Fu", out)
        self.assertIn("[Desktop Action new]\nName=New", out)
        # las claves nuevas quedan dentro de [Desktop Entry]
        self.assertLess(out.index("MimeType="), out.index("[Desktop Action new]"))

    def test_no_key_injection_through_comment(self):
        updates = desktop.build_updates({"comment": "x\nExec=evil\r\nTerminal=true"})
        out = desktop.patch_text(SAMPLE, updates)
        entry = desktop.read_entry(out)
        self.assertEqual(entry["Exec"], '"/home/u/Apps/Foo.AppImage"')
        self.assertNotIn("Terminal", entry)

    def test_invalid_mimes_are_dropped_and_empty_removes_key(self):
        out = desktop.patch_text(SAMPLE, desktop.build_updates({"mimes": ["audio/mpeg"]}, "x"))
        self.assertIn("MimeType=audio/mpeg;", out)
        out2 = desktop.patch_text(out, desktop.build_updates({"mimes": ["bad mime"]}, "x"))
        self.assertNotIn("MimeType", desktop.read_entry(out2))

    def test_exec_field_code_not_duplicated(self):
        ex = '"/a/b.AppImage" %F'
        self.assertNotIn("Exec", desktop.build_updates({"mimes": ["a/b"]}, ex))

    def test_apply_meta_roundtrip_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "foo.desktop"
            path.write_text(SAMPLE)
            ok, msg = desktop.apply_meta(str(path), {
                "comment": "Editor", "icon": "/x/i.png", "category": "Graphics",
                "mimes": ["image/png", "image/svg+xml"], "keywords": ["draw"],
                "terminal": True})
            self.assertTrue(ok, msg)
            meta = desktop.read_meta(str(path))
            self.assertEqual(meta["comment"], "Editor")
            self.assertEqual(meta["icon"], "/x/i.png")
            self.assertEqual(meta["categories"], ["Graphics"])
            self.assertEqual(meta["mimes"], ["image/png", "image/svg+xml"])
            self.assertEqual(meta["keywords"], ["draw"])
            self.assertTrue(meta["terminal"])
            self.assertEqual(meta["name"], "Foo")

    def test_apply_meta_reports_missing_file(self):
        ok, msg = desktop.apply_meta("/nonexistent/foo.desktop", {"comment": "x"})
        self.assertFalse(ok)
        self.assertTrue(msg)


if __name__ == "__main__":
    unittest.main()
