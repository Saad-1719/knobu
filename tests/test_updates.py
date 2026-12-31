import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from knobu import config, updates


class UpdateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(patch.dict(os.environ, XDG_CACHE_HOME=directory.name,
                                     XDG_CONFIG_HOME=directory.name))
        self.enterContext(patch.object(updates, "__version__", "0.2.0"))
        self.open = self.enterContext(patch.object(updates, "urlopen"))
        self.notify = self.enterContext(patch.object(updates, "notify_release", return_value=1))
        self.release("v0.3.0")

    def release(self, tag, **extra):
        response = self.open.return_value.__enter__.return_value
        response.read.return_value = json.dumps(dict(tag_name=tag, **extra)).encode()

    def cycle(self):
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = lambda delay: setattr(stop.is_set, "return_value", True)
        updates.check_background(stop)
        return stop.wait.call_args.args[0]

    def test_version_order(self):
        self.assertTrue(updates.newer("v0.10.0"))
        self.assertTrue(updates.newer("0.2.1"))
        self.assertFalse(updates.newer("v0.2.0"))
        self.assertFalse(updates.newer("v0.1.9"))

    def test_stable_only(self):
        for tag, flags in [("v1.0.0-rc.1", {}), ("../other", {}), (None, {}),
                           ("v1.0.0", {"draft": True}), ("v1.0.0", {"prerelease": True})]:
            with self.subTest(tag=tag, flags=flags), self.assertRaises(ValueError):
                self.release(tag, **flags)
                updates.check()
        self.assertIsNone(updates.available())

    def test_disabled_still_allows_manual_check(self):
        config.save({"updates": {"automatic": False}})
        self.cycle()
        self.open.assert_not_called()
        self.assertEqual(updates.check(), "v0.3.0")
        self.assertEqual(updates.available(), "v0.3.0")
        self.cycle()
        self.notify.assert_not_called()

    def test_daily_and_once_per_release(self):
        with patch.object(updates.time, "time", return_value=100) as now:
            self.cycle()
            now.return_value += updates.DAY - 1
            self.cycle()
            self.open.assert_called_once()
            now.return_value += 1
            self.cycle()
            self.assertEqual(self.open.call_count, 2)
            self.notify.assert_called_once_with("v0.3.0")
            self.release("v0.4.0")
            now.return_value += updates.DAY
            self.cycle()
            self.notify.assert_called_with("v0.4.0")

    def test_offline_keeps_last_result(self):
        updates.check()
        self.open.side_effect = OSError("offline")
        with patch.object(updates.time, "time", return_value=1), self.assertLogs("knobu.updates"):
            self.assertEqual(self.cycle(), 3600)
        self.assertEqual(updates.available(), "v0.3.0")

    def test_corrupt_cache_and_older_release(self):
        updates.cache_dir().mkdir()
        (updates.cache_dir() / "release.json").write_text("{")
        self.assertIsNone(updates.available())
        self.release("v0.1.0")
        self.cycle()
        self.open.assert_called_once()
        self.notify.assert_not_called()
        self.assertIsNone(updates.available())

    def test_release_link_uses_fixed_origin(self):
        self.release("v0.3.0", html_url="https://example.com/")
        self.assertEqual(updates.release_url(updates.check()),
                         "https://github.com/Saad-1719/knobu/releases/tag/v0.3.0")
