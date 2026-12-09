import threading
import unittest

from backend.models import (
    LOG_MAX_LINES, LOG_MAX_LINE_CHARS, LOG_TRIM_SLACK,
    Package, PackageSource, Task, TaskType,
)


def _task() -> Task:
    pkg = Package(id="appimage:x", name="x", summary="", source=PackageSource.APPIMAGE)
    return Task(id="t", package=pkg, task_type=TaskType.INSTALL)


class TaskLogTests(unittest.TestCase):
    def test_progress_bars_collapse_into_one_live_line(self):
        t = _task()
        for i in range(5000):
            t.add_log(f"{i * 50}K .......... .......... .......... {i % 100}% 3.88M 19s")
        self.assertEqual(t.log_lines, [])
        self.assertTrue(t.live_line.endswith("19s"))
        t.add_log("Unpacking")
        # la última barra se conserva y la línea normal va detrás
        self.assertEqual(len(t.log_lines), 2)
        self.assertEqual(t.log_lines[-1], "Unpacking")
        self.assertEqual(t.live_line, "")

    def test_plain_lines_that_mention_percent_are_kept(self):
        t = _task()
        t.add_log("Downloading 35%")
        self.assertEqual(t.log_lines, ["Downloading 35%"])

    def test_log_is_bounded_and_indices_stay_absolute(self):
        t = _task()
        total = LOG_MAX_LINES + LOG_TRIM_SLACK * 3
        seen = 0
        collected: list[str] = []
        for i in range(total):
            t.add_log(f"line {i}")
            if i % 777 == 0:           # un lector que sondea de vez en cuando
                new, seen_total, _ = t.read_log(seen)
                collected += new
                seen = seen_total
        new, seen_total, _ = t.read_log(seen)
        collected += new
        self.assertLessEqual(len(t.log_lines), LOG_MAX_LINES + LOG_TRIM_SLACK)
        self.assertEqual(t.log_total(), total)
        self.assertEqual(seen_total, total)
        # el lector no pierde ni duplica líneas mientras sondee a tiempo
        self.assertEqual(collected, [f"line {i}" for i in range(total)])

    def test_reader_that_fell_behind_gets_what_is_left(self):
        t = _task()
        for i in range(LOG_MAX_LINES + LOG_TRIM_SLACK * 2):
            t.add_log(f"line {i}")
        new, total, _ = t.read_log(5)
        self.assertEqual(new, t.log_lines)
        self.assertEqual(total, t.log_total())

    def test_very_long_line_is_truncated(self):
        t = _task()
        t.add_log("x" * (LOG_MAX_LINE_CHARS * 5))
        self.assertLessEqual(len(t.log_lines[0]), LOG_MAX_LINE_CHARS + 1)

    def test_concurrent_writer_and_reader(self):
        t = _task()
        stop = threading.Event()
        errors: list[str] = []

        def writer():
            for i in range(60000):
                t.add_log(f"line {i}")
            stop.set()

        def reader():
            seen = 0
            last = -1
            while not stop.is_set():
                new, seen, _ = t.read_log(seen)
                for line in new:
                    n = int(line.split()[1])
                    if n <= last:
                        errors.append(f"orden roto {last}->{n}")
                    last = n

        threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(30)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
