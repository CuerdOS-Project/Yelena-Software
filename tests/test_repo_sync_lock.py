import unittest
from contextlib import contextmanager
from unittest.mock import patch

from backend import repo_sync
from backend.updates_db import updates_db


@contextmanager
def _not_acquired():
    yield False


class RepoSyncLockTests(unittest.TestCase):
    def test_local_refresh_uses_cache_when_another_check_owns_lock(self):
        cached = [{"name": "cached-update"}]
        with patch.object(repo_sync, "check_lock", return_value=_not_acquired()), \
                patch.object(updates_db, "load_pending", return_value=(cached, 1)), \
                patch.object(repo_sync, "_refresh_pending_updates_local") as refresh:
            result = repo_sync.refresh_pending_updates_local()
        self.assertEqual(result, (True, cached, ""))
        refresh.assert_not_called()

    def test_manual_sync_returns_error_when_lock_wait_expires(self):
        with patch.object(repo_sync, "is_busy", return_value=False), \
                patch.object(repo_sync, "check_lock", return_value=_not_acquired()), \
                patch.object(repo_sync, "_sync_repos_and_refresh") as refresh:
            result = repo_sync.sync_repos_and_refresh()
        self.assertFalse(result[0])
        self.assertIn("tiempo de espera", result[2])
        refresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
