from types import SimpleNamespace
import unittest
from unittest.mock import patch

from knobu import service


class ServiceTests(unittest.TestCase):
    def status(self, state="active", started="@100", unit=service.PACKAGED_UNIT):
        output = (f"ActiveState={state}\nExecMainStartTimestamp={started}\n"
                  f"FragmentPath={unit}\n")
        with patch.object(service, "_systemctl", return_value=SimpleNamespace(stdout=output)), \
                patch.object(service.Path, "stat", return_value=SimpleNamespace(st_ctime=200.5)):
            return service.status()

    def test_upgrade_detection(self):
        self.assertEqual(self.status(), (True, True))
        self.assertEqual(self.status(started="@201"), (True, False))
        self.assertEqual(self.status(started="@200"), (True, False))
        self.assertEqual(self.status(state="inactive"), (False, False))
        self.assertEqual(self.status(started="unknown"), (True, False))
        self.assertEqual(self.status(unit="/home/user/knobu.service"), (True, False))

    def test_restart_only_active(self):
        with patch.object(service, "_systemctl") as ctl:
            ctl.return_value = SimpleNamespace(returncode=0, stdout="active")
            service.restart()
            self.assertEqual([call.args for call in ctl.call_args_list],
                             [("daemon-reload",), ("try-restart", service.UNIT),
                              ("is-active", service.UNIT)])

    def test_restart_error(self):
        with patch.object(service, "_systemctl") as ctl:
            ctl.return_value = SimpleNamespace(returncode=1, stderr="denied")
            with self.assertRaisesRegex(RuntimeError, "denied"):
                service.restart()
