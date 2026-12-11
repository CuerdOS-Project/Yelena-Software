import unittest

from backend.self_update import build_self_update_cmds, find_self_update


def upd(name, old, new):
    return {"name": name, "type": "xbps", "current_version": old, "new_version": new}


class SelfUpdateTests(unittest.TestCase):
    def test_only_a_greater_version_counts(self):
        for old, new, expected in (
            ("1.3.2_1", "1.3.2.6_1", True), ("1.9_1", "1.10_1", True),
            ("1.3_1", "1.3_2", True), ("1.4_1", "1.4.0_1", False),
            ("1.4_1", "1.3_9", False), ("1.4_1", "1.4_1", False),
        ):
            found = find_self_update([upd("yelena-software", old, new)])
            self.assertEqual(found is not None, expected, (old, new))

    def test_xbps_goes_first_and_the_rest_is_left_out(self):
        updates = [upd("firefox", "1_1", "2_1"), upd("yelena-software", "1_1", "2_1"),
                   upd("xbps", "1_1", "2_1")]
        cmds = build_self_update_cmds(updates, find_self_update(updates))
        self.assertEqual([c[1:] for c in cmds], [["-yu", "xbps"], ["-yu", "yelena-software"]])


if __name__ == "__main__":
    unittest.main()
