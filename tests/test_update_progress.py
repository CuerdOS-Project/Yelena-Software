import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from backend import update_activity
from backend.update_progress import UpdateProgress

SAMPLE = """\
[*] Downloading packages
foo-1.2_1.x86_64.xbps: 1234KB [avg rate: 5MB/s]
bar-libs-3.0_2.x86_64.xbps: 800KB [avg rate: 5MB/s]
[*] Verifying package integrity
foo-1.2_1: verifying RSA signature...
bar-libs-3.0_2: verifying RSA signature...
[*] Unpacking packages
foo-1.2_1: unpacking ...
bar-libs-3.0_2: unpacking ...
[*] Configuring unpacked packages
foo-1.2_1: configuring ...
bar-libs-3.0_2: configuring ...
foo-1.2_1: updated successfully.
""".splitlines()


class UpdateProgressTests(unittest.TestCase):
    def _run(self, total, lines=SAMPLE):
        tracker = UpdateProgress(total)
        return [i for i in (tracker.feed(l) for l in lines) if i is not None]

    def test_reports_package_and_counter_per_phase(self):
        infos = self._run(2)
        installs = [i for i in infos if i.phase == "install"]
        self.assertEqual([i.package for i in installs], ["foo", "bar-libs"])
        self.assertEqual([i.counter for i in installs], ["1/2", "2/2"])

    def test_fraction_is_monotonic_and_ends_complete(self):
        fractions = [i.fraction for i in self._run(2)]
        self.assertEqual(fractions, sorted(fractions))
        self.assertAlmostEqual(fractions[-1], 1.0)

    def test_skipped_download_phase_does_not_cap_the_bar(self):
        lines = [l for l in SAMPLE if ".xbps" not in l]
        infos = self._run(2, lines)
        self.assertAlmostEqual(infos[-1].fraction, 1.0)

    def test_unknown_total_gives_bare_counter_and_no_fraction(self):
        infos = self._run(0)
        self.assertEqual(infos[-1].total, 0)
        self.assertEqual(infos[-1].counter, "2")
        self.assertEqual(infos[-1].fraction, 0.0)

    def test_total_grows_when_dependencies_exceed_estimate(self):
        infos = self._run(1)
        self.assertEqual(max(i.total for i in infos), 2)

    def test_verify_and_signature_lines_do_not_leave_download_phase(self):
        tracker = UpdateProgress(2)
        lines = [
            "foo-1.2_1.x86_64.xbps: [17MB 36%] 2466KB/s ETA: 00m05s",
            "foo-1.2_1: verifying RSA signature...",
            "bar-3.0_1.x86_64.xbps.sig2: [512B 100%] 29MB/s ETA: 00m00s",
            "bar-3.0_1.x86_64.xbps: [98MB 1%] 2475KB/s ETA: 01m19s",
        ]
        infos = [i for i in (tracker.feed(l) for l in lines) if i]
        self.assertTrue(all(i.phase == "download" for i in infos))
        self.assertEqual([i.counter for i in infos], ["1/2", "2/2"])

    def test_noise_lines_are_ignored(self):
        tracker = UpdateProgress(2)
        for line in ("", "Do you want to continue? [Y/n]", "Name  Action  Version",
                     "[*] Updating repository `https://x/repodata' ..."):
            self.assertIsNone(tracker.feed(line))

    def test_duplicate_line_does_not_repeat_info(self):
        tracker = UpdateProgress(2)
        self.assertIsNotNone(tracker.feed("foo-1.2_1: unpacking ..."))
        self.assertIsNone(tracker.feed("foo-1.2_1: unpacking ..."))


class UpdateResultMarkerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(update_activity, "UPDATE_ACTIVITY_FLAG", base / "flag"),
            mock.patch.object(update_activity, "UPDATE_RESULT_FILE", base / "result.json"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def test_failure_is_recorded_before_marker_disappears(self):
        pid = update_activity.begin_system_update()
        self.assertTrue(update_activity.end_system_update(pid, success=False))
        self.assertFalse(update_activity.is_system_update_active())
        self.assertIs(update_activity.consume_update_result(), False)

    def test_success_is_recorded_and_consumed_once(self):
        pid = update_activity.begin_system_update()
        update_activity.end_system_update(pid, success=True)
        self.assertIs(update_activity.consume_update_result(), True)
        self.assertIsNone(update_activity.consume_update_result())

    def test_no_result_means_unknown(self):
        pid = update_activity.begin_system_update()
        update_activity.end_system_update(pid)
        self.assertIsNone(update_activity.consume_update_result())

    def test_stale_result_is_ignored(self):
        update_activity.UPDATE_RESULT_FILE.write_text(
            json.dumps({"ok": True, "ts": time.time() - 3600}), encoding="utf-8")
        self.assertIsNone(update_activity.consume_update_result())

    def test_new_update_clears_previous_result(self):
        pid = update_activity.begin_system_update()
        update_activity.end_system_update(pid, success=True)
        update_activity.begin_system_update()
        self.assertIsNone(update_activity.consume_update_result())


if __name__ == "__main__":
    unittest.main()
