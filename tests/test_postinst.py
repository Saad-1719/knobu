"""Exercise the upgrade hook with a private PATH and fake systemd instances."""

import subprocess
import tempfile
import unittest
from pathlib import Path


class PostInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "sed").symlink_to("/usr/bin/sed")
        script = Path(__file__).resolve().parents[1] / "debian" / "knobu.postinst"
        self.script = script.read_text().replace("[ -d /run/systemd/system ]", "true")
        ctl = self.root / "systemctl"
        ctl.write_text("""#!/bin/sh
echo "$@" >> calls
case "$1" in
    list-units)
        echo "user@1000.service loaded active running User Manager"
        echo "  user@1001.service loaded active running User Manager"
        echo "user@1002.service loaded active running User Manager"
        exit 0 ;;
esac
case "$2 $3" in
    '--machine=1000@ show') echo /home/user/.config/systemd/user/knobu.service ;;
    *' show') echo /usr/lib/systemd/user/knobu.service ;;
    '--machine=1002@ is-active') exit 3 ;;
    *' try-restart') exit "$RESULT" ;;
esac
""")
        ctl.chmod(0o700)

    def configure(self, *args, result=0):
        return subprocess.run(["/bin/sh", "-c", self.script, "postinst", "configure", *args],
                              cwd=self.root, env={"PATH": str(self.root), "RESULT": str(result)},
                              check=True, capture_output=True, text=True)

    def test_first_install(self):
        self.configure()
        self.assertFalse((self.root / "calls").exists())

    def test_only_active_packaged_service_restarted(self):
        self.configure("0.1.0")
        calls = (self.root / "calls").read_text().splitlines()
        self.assertEqual([c for c in calls if "restart" in c or "reload" in c],
                         ["--user --machine=1001@ daemon-reload",
                          "--user --machine=1001@ try-restart knobu.service"])

    def test_failure_reports_retry_without_breaking_install(self):
        self.assertIn("Reopen Knobu Settings", self.configure("0.2.0", result=1).stderr)
