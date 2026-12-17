"""Migrate a disposable legacy installation through its existing service entry point."""
import hashlib
import json
import re
import shutil
import unittest

import manager
import test_install


class MigrationTest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.xorg()
        f.base.rmdir()
        self.old = f.home / "sunshine-test"
        # Seed v4's absolute current link, old settings and a runnable release.
        release = self.old / "releases/build-123"
        shutil.copytree(f.src, release)
        (self.old / "current").symlink_to(release)
        for name in ("manager.py", "SUNSHINE", "tools/headless_x11.py"):
            path = release / name
            data = path.read_text().replace(str(f.base) + "/", str(self.old) + "/")
            data = data.replace('BASE = HOME / "sunshine"', 'BASE = HOME / "sunshine-test"')
            data = data.replace('LEGACY = HOME / "sunshine-test"', 'LEGACY = HOME / "absent"')
            data = re.sub(r'^VERSION = ".+"$', 'VERSION = "4.3.0"', data, flags=re.M)
            path.write_text(data)
        shutil.copyfile(release / "SUNSHINE", f.service)
        f.service.chmod(0o755)
        self.launcher = f.service.read_bytes()
        self.assertIn(bytes(self.old), self.launcher)
        app = release / test_install.APP
        shutil.copyfile(f.root / "payload", app)
        app.chmod(0o755)
        (release / "version.json").write_text(json.dumps({
            "integration": "4.3.0", "tag": "v2026.914.233613", "backend": "x11",
            "sha256": hashlib.sha256(app.read_bytes()).hexdigest(), "libraries": {},
        }))
        self.keep = {
            "sunshine-x11.conf": b"capture = x11\nlocale = en\n",
            "sunshine.conf": b"capture = wlr\n",
            "auto.off": b"", "pads-local.on": b"", "lan-origins.off": b"",
            "personal.log": b"user file",
        }
        for name, data in self.keep.items():
            (self.old / name).write_bytes(data)
        self.obsolete = ("network-check.log", "sunshine-test4.log", "sunshine-service.log")
        for name in self.obsolete:
            (self.old / name).write_bytes(b"old output")
        self.pairing = f.home / ".config/sunshine/sunshine_state.json"
        self.pairing.parent.mkdir(exist_ok=True)
        self.pairing.write_bytes(b"pairing fixture")

    def assert_preserved(self, base):
        self.assertEqual(self.pairing.read_bytes(), b"pairing fixture")
        for name, data in self.keep.items():
            self.assertEqual((base / name).read_bytes(), data)

    def assert_original(self):
        self.assertEqual(self.fixture.service.read_bytes(), self.launcher)
        self.assert_preserved(self.old)
        for name in self.obsolete:
            self.assertEqual((self.old / name).read_bytes(), b"old output")

    def test_check_does_not_move_or_clean(self):
        f = self.fixture
        f.run_cmd(f.service, "check")
        self.assert_original()
        self.assertFalse(f.base.exists() or f.base.is_symlink())

    def test_interrupted_rename_can_be_completed_by_installer(self):
        f = self.fixture
        self.old.rename(f.base)
        self.assertTrue(f.current.is_symlink() and not f.current.exists())
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assert_preserved(f.base)
        self.assertNotIn(bytes(self.old), f.service.read_bytes())
        self.assertFalse(f.current.readlink().is_absolute())
        self.assertFalse((f.base / "previous").readlink().is_absolute())
        self.assertIn("4.3.0", (f.base / "previous/version.json").read_text())

    def test_custom_launcher_and_data_preserved_only_known_logs_cleaned(self):
        f = self.fixture
        custom = self.launcher + b"# local changes\n"
        f.service.write_bytes(custom)
        retired = f.service.parent / "SUNSHINE-v3"
        retired.write_bytes(self.launcher)
        legacy_log = self.pairing.parent / "sunshine.log"
        legacy_log.write_bytes(b"old")
        other = self.pairing.parent / "personal.log"
        other.write_bytes(b"keep")
        (self.old / "diagnostic-service.log").symlink_to(other)
        home_script = f.home / "diagnostic-hdmi.sh"
        home_script.write_bytes(b"# personal tool")
        report = f.home / "diagnostic-hdmi.txt"
        report.write_bytes(b"Diagnostic HDMI Batocera\nSOURCE WINDOWS\n")
        f.run_cmd(f.service, "update")
        self.assertFalse(report.exists() or legacy_log.exists() or retired.exists())
        self.assertEqual(home_script.read_bytes(), b"# personal tool")
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertTrue((f.base / "diagnostic-service.log").is_symlink())
        self.assertEqual({p.read_bytes() for p in (f.base / "service-backups").iterdir()},
                         {custom, self.launcher})
        self.assert_preserved(f.base)

    def test_custom_log_path_and_profile_rebased(self):
        f = self.fixture
        profile = self.old / "sunshine-x11.conf"
        profile.write_bytes(profile.read_bytes() + b"log_path = " + bytes(self.old) + b"/personal.log\n")
        custom = self.pairing.parent / "sunshine.log"
        custom.write_bytes(b"chosen by owner")
        f.run_cmd(f.service, "update")
        f.run_cmd(f.service, "start")
        f.wait_launch(1)
        self.assertIn(bytes(f.base / "personal.log"), (f.base / profile.name).read_bytes())
        self.assertEqual(custom.read_bytes(), b"chosen by owner")
        self.assertEqual(json.loads((f.root / "app-args").read_bytes()), [])

    def test_modified_previous_binary_refuses_rollback_before_stop(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        active = f.current.resolve()
        pid = f.root / "run/batocera-sunshine.pid"
        running = pid.read_bytes()
        (f.base / "previous" / test_install.APP).write_bytes(b"invalid")
        self.assertIn("altérée", f.run_cmd(f.service, "rollback", fail=True))
        self.assertEqual(active, f.current.resolve())
        self.assertEqual(running, pid.read_bytes())

    def test_bad_appimage_keeps_old_release_available(self):
        f = self.fixture
        f.release("v2026.915.1", bad=True)
        self.assertIn("SHA-256", f.run_cmd(f.service, "update", fail=True))
        self.assert_original()
        self.assertFalse(f.base.exists() or f.base.is_symlink())
        self.assertIn("4.3.0", f.run_cmd(f.service, "status"))

    def test_enable_failure_after_launcher_swap_restores_original(self):
        f = self.fixture
        f.command("batocera-services", '''
if [[ "$*" == "enable SUNSHINE" ]]; then
    cp "$FIXTURE/system/services/SUNSHINE" "$FIXTURE/launcher-on-enable"
    exit 23
fi''')
        f.run_cmd(f.src / "install.sh", fail=True)
        self.assertEqual((f.root / "launcher-on-enable").read_bytes(),
                         (f.src / "SUNSHINE").read_bytes())
        self.assert_original()
        self.assertFalse(f.base.exists() or f.base.is_symlink())
        self.assertIn("4.3.0", f.run_cmd(f.service, "status"))
        f.run_cmd(f.service, "start")
        f.wait_launch(1)
        self.assertEqual((f.root / "active-config").read_text(), str(self.old / "sunshine-x11.conf"))

    def test_running_service_restarts_from_new_tree(self):
        f = self.fixture
        f.run_cmd(f.service, "start")
        f.wait_launch(1)
        pid = f.root / "run/batocera-sunshine.pid"
        original_pid = pid.read_bytes()
        f.run_cmd(f.service, "update")
        f.wait_launch(2)
        self.assertNotEqual(pid.read_bytes(), original_pid)
        self.assertEqual((f.root / "active-config").read_text(), str(f.base / "sunshine-x11.conf"))
        self.assert_preserved(f.base)
        self.assertFalse(self.old.exists() or self.old.is_symlink())

    def test_upgrade_and_rollback_use_only_the_new_directory(self):
        f = self.fixture
        f.run_cmd(f.service, "update")
        self.assertFalse(self.old.exists() or self.old.is_symlink())
        self.assertEqual(f.service.read_bytes(), (f.src / "SUNSHINE").read_bytes())
        self.assert_preserved(f.base)
        for name in self.obsolete:
            self.assertFalse((f.base / name).exists())
        for link in (f.current, f.base / "previous"):
            self.assertEqual(link.resolve(strict=True).parent, f.base / "releases")
        self.assertEqual(json.loads((f.current / "version.json").read_bytes())["integration"],
                         manager.VERSION)
        f.run_cmd(f.service, "rollback")
        self.assertIn("4.3.0", f.run_cmd(f.service, "status"))
        f.run_cmd(f.service, "start")
        f.wait_launch(1)
        self.assertEqual((f.root / "active-config").read_text(), str(f.base / "sunshine-x11.conf"))
        self.assertFalse(self.old.exists() or self.old.is_symlink())
        self.assert_preserved(f.base)

    def test_conflicting_installation_left_untouched(self):
        f = self.fixture
        f.base.mkdir()
        config = f.base / "sunshine-x11.conf"
        config.write_bytes(b"other installation")
        f.run_cmd(f.service, "update", fail=True)
        self.assertEqual(config.read_bytes(), b"other installation")
        self.assert_original()

    def test_destination_symlink_is_not_followed(self):
        f = self.fixture
        outside = f.root / "empty"
        outside.mkdir()
        f.base.symlink_to(outside)
        f.run_cmd(f.service, "update", fail=True)
        self.assertEqual(f.base.readlink(), outside)
        self.assertEqual(list(outside.iterdir()), [])
        self.assert_original()

    def test_external_release_link_rejected_before_migration(self):
        f = self.fixture
        link = self.old / "current"
        target = link.resolve(strict=True)
        outside = f.root / "other/build-123"
        shutil.copytree(target, outside)
        link.unlink()
        link.symlink_to(outside)
        self.addCleanup(self.restore_link, link, target)
        original = (outside / "manager.py").read_bytes()
        f.run_cmd(f.src / "install.sh", fail=True)
        self.assertEqual(link.resolve(strict=True), outside)
        self.assertEqual((outside / "manager.py").read_bytes(), original)
        self.assert_original()

    @staticmethod
    def restore_link(link, target):
        if link.is_symlink():
            link.unlink()
            link.symlink_to(target)
