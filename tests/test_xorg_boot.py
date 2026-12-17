"""Exercise the optional Xorg boot hook on a disposable Batocera tree."""
import unittest

import test_install


class XorgBootTest(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = test_install.InstallTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.xorg()
        root = fixture.root
        self.postshare = root / "boot/postshare.sh"
        self.serverrc = root / "etc/X11/xinit/xserverrc"
        init = root / "etc/init.d"
        tools = root / "usr/bin"
        for directory in (self.postshare.parent, self.serverrc.parent, init, tools):
            directory.mkdir(parents=True)

        manager = fixture.src / "manager.py"
        script = manager.read_text().replace("os.path.ismount(BOOT)", "True")
        for path in ("/boot", "/etc/init.d", "/etc/X11", "/usr/bin/startx", "/usr/bin/X", "/.xserverrc"):
            script = script.replace(path, str(root) + path)
        manager.write_text(script)
        fixture.snapshot()
        fixture.command("mount", "exit 99")
        fixture.command("umount", "exit 99")
        self.populate = init / "S12populateshare"
        self.populate.write_text(
            f"test -e {self.postshare} && bash {self.postshare} start\n")
        (init / "S31emulationstation").write_text("startx &\n")
        (tools / "startx").write_text(
            f"#!/bin/sh\nsysserverrc={self.serverrc}\ndefaultserver={tools}/X\n")
        (tools / "startx").chmod(0o755)
        (tools / "X").write_text(r"""#!/bin/sh
if [ "$1" = -help ]; then
    echo '-fakescreenfps #       fake screen default fps (1-600)' >&2
    exit 0
fi
printf '%s\n' "$@" > "$FIXTURE/X-args"
""")
        (tools / "X").chmod(0o755)

    def test_install_repeated_boot_and_disable(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh", "--xorg-60")
        f.wait_launch(1)
        enabled = self.postshare.read_bytes()
        f.run_cmd(f.src / "install.sh", "--xorg-60")
        f.run_cmd(f.service, "xorg-60", "on")
        self.assertEqual(self.postshare.read_bytes(), enabled)
        f.run_cmd(self.postshare, "stop")
        self.assertFalse(self.serverrc.exists())
        f.run_cmd(self.populate)
        wrapper = self.serverrc.read_bytes()
        f.run_cmd(self.populate)
        self.assertEqual(self.serverrc.read_bytes(), wrapper)
        self.assertTrue(self.serverrc.stat().st_mode & 0o111)
        args = [":0", "-auth", "/tmp/file with spaces", "-nolisten", "tcp"]
        f.run_cmd(self.serverrc, *args)
        self.assertEqual((f.root / "X-args").read_text().splitlines(), args + ["-fakescreenfps", "60"])
        f.run_cmd(self.serverrc, *args, "-fakescreenfps", "90")
        self.assertEqual((f.root / "X-args").read_text().splitlines(), args + ["-fakescreenfps", "90"])
        self.assertIn("Configuré oui | Actif non", f.run_cmd(f.service, "status"))
        f.run_cmd(f.service, "xorg-60", "off")
        self.assertFalse(self.postshare.exists())
        self.assertFalse(self.serverrc.exists())

    def test_existing_postshare_runs_and_is_restored_exactly(self):
        f = self.fixture
        original = b'#!/bin/bash\necho "$1" >> "$FIXTURE/original-calls"\nexit 0\n'
        self.postshare.write_bytes(original)
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertEqual(self.postshare.read_bytes(), original)
        f.run_cmd(f.service, "xorg-60", "on")
        backup, = (f.base / "boot-backups").iterdir()
        self.assertEqual(backup.read_bytes(), original)
        f.run_cmd(self.populate)
        self.assertTrue(self.serverrc.is_file())
        self.assertEqual((f.root / "original-calls").read_text(), "start\n")
        f.run_cmd(f.service, "xorg-60", "off")
        self.assertEqual(self.postshare.read_bytes(), original)
        f.run_cmd(f.service, "xorg-60", "on")
        f.run_cmd(self.populate)
        f.run_cmd(f.service, "uninstall")
        self.assertEqual(self.postshare.read_bytes(), original)
        self.assertFalse(self.serverrc.exists())

    def test_custom_serverrc_added_after_install_is_preserved(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh", "--xorg-60")
        f.wait_launch(1)
        custom = b"#!/bin/sh\n# User-managed server settings\nexit 0\n"
        self.serverrc.write_bytes(custom)
        self.serverrc.chmod(0o755)
        f.run_cmd(self.populate)
        self.assertEqual(self.serverrc.read_bytes(), custom)
        f.run_cmd(f.service, "xorg-60", "off")
        self.assertEqual(self.serverrc.read_bytes(), custom)

    def test_incompatible_xorg_is_rejected_before_install(self):
        f = self.fixture
        (f.root / "usr/bin/X").write_text("#!/bin/sh\necho 'Other Xorg options' >&2\n")
        result = f.run_cmd(f.src / "install.sh", "--xorg-60", fail=True)
        self.assertIn("-fakescreenfps", result)
        self.assertFalse(f.service.exists())
        self.assertFalse(self.postshare.exists())

    def test_existing_serverrc_blocks_activation(self):
        f = self.fixture
        self.serverrc.write_text("#!/bin/sh\nexit 0\n")
        f.run_cmd(f.src / "install.sh", "--xorg-60", fail=True)
        self.assertEqual(self.serverrc.read_text(), "#!/bin/sh\nexit 0\n")
        self.assertFalse(self.postshare.exists())

    def test_updates_keep_boot_opt_in_and_skip_unsupported_server(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        f.release("v2026.915.1")
        f.run_cmd(f.service, "update")
        f.wait_launch(2)
        self.assertFalse(self.postshare.exists())
        f.run_cmd(f.service, "xorg-60", "on")
        enabled = self.postshare.read_bytes()
        f.release("v2026.915.2")
        (f.base / "last-check").unlink()
        f.run_cmd(f.service, "restart")
        f.wait_launch(3)
        self.assertEqual(self.postshare.read_bytes(), enabled)
        (f.root / "usr/bin/X").write_text("#!/bin/sh\nexit 1\n")
        f.run_cmd(self.populate)
        self.assertFalse(self.serverrc.exists())
