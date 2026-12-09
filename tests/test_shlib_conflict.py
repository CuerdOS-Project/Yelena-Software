import unittest

from backend.xbps_error_handler import (
    ERR_SHLIBS, classify_error, shlib_conflict_packages)

LOG = """gvfs-1.56.1_3: broken, unresolvable shlib `libbluray.so.2'
handbrake-1.11.2_1: broken, unresolvable shlib `libbluray.so.2'
handbrake-1.11.2_1: broken, unresolvable shlib `libtheoradec.so.1'
libavcodec6-6.1.6_3: broken, unresolvable shlib `libtheoraenc.so.1'
libavformat6-6.1.6_3: broken, unresolvable shlib `libbluray.so.2'
mpv-0.42.0_1: broken, unresolvable shlib `libbluray.so.2'
ERROR: Transaction aborted due to unresolved shlibs.
"""


class ShlibConflictTests(unittest.TestCase):
    def test_extracts_unique_package_names(self):
        self.assertEqual(
            shlib_conflict_packages(LOG),
            ["gvfs", "handbrake", "libavcodec6", "libavformat6", "mpv"])

    def test_classified_as_shlibs(self):
        self.assertEqual(classify_error(LOG).code, ERR_SHLIBS)

    def test_other_errors_have_no_conflicts(self):
        self.assertEqual(shlib_conflict_packages("ERROR: no space left"), [])


if __name__ == "__main__":
    unittest.main()
