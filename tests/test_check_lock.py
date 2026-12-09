import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import check_lock


class CheckLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(check_lock, "LOCK_PATH", Path(self.tmp.name) / "check.lock")
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_second_holder_is_refused_until_release(self):
        with check_lock.check_lock(0.0) as first:
            self.assertTrue(first)
            self.assertTrue(check_lock.is_busy())
            with check_lock.check_lock(0.0) as second:
                self.assertFalse(second)
        self.assertFalse(check_lock.is_busy())

    def test_lock_is_shared_between_processes(self):
        script = (
            "import sys; from pathlib import Path; from backend import check_lock;"
            f"check_lock.LOCK_PATH = Path({str(check_lock.LOCK_PATH)!r});"
            "cm = check_lock.check_lock(0.0); ok = cm.__enter__();"
            "print(ok, flush=True); sys.stdin.readline()"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True, cwd=Path(__file__).resolve().parents[1],
        )
        try:
            self.assertEqual(proc.stdout.readline().strip(), "True")
            self.assertTrue(check_lock.is_busy())
        finally:
            proc.stdin.write("\n")
            proc.stdin.flush()
            proc.wait(timeout=10)
        self.assertFalse(check_lock.is_busy())

    def test_wait_acquires_after_release(self):
        with check_lock.check_lock(0.0):
            pass
        with check_lock.check_lock(1.0) as acquired:
            self.assertTrue(acquired)


if __name__ == "__main__":
    unittest.main()
