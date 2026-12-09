import unittest

from backend.applet_protocol import decode_worker_result


class AppletWorkerResultTests(unittest.TestCase):
    def test_decodes_json_after_backend_diagnostics(self):
        result = decode_worker_result(
            'warning: repo slow\n{"ok": true, "updates": [{"name": "pkg"}], "error": ""}\n'
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["updates"][0]["name"], "pkg")

    def test_rejects_output_without_result_record(self):
        self.assertIsNone(decode_worker_result("backend failed\n"))

    def test_rejects_non_boolean_status(self):
        self.assertIsNone(decode_worker_result('{"ok": "yes"}\n'))


if __name__ == "__main__":
    unittest.main()
