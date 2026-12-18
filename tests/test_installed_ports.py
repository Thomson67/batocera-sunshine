"""Use real local UDP sockets around the offline Batocera installer."""
import errno
import json
import socket
import unittest

import test_install


class InstalledPortsTest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def occupy_control(self, port):
        sock = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                self.skipTest(f"UDP {port} already in use on this host")
            raise
        return sock

    def launched(self, count):
        f = self.fixture
        f.wait_launch(count)
        status = f.run_cmd(f.service, "status")
        args = json.loads((f.root / "app-args").read_bytes())
        return status, args

    def test_xorg_conflict_at_install_keeps_new_port_across_restarts(self):
        f = self.fixture
        f.xorg()
        config = f.base / "sunshine-x11.conf"
        original = b"capture = x11\n# port = 47989\ncsrf_allowed_origins = https://proxy.local:444\n"
        config.write_bytes(original)
        mountd = self.occupy_control(47999)
        install = f.run_cmd(f.src / "install.sh")
        self.assertIn("UDP 47999", install)
        self.assertIn("Moonlight 27989", install)
        status, args = self.launched(1)
        self.assertIn("port=27989", args)
        self.assertIn("192.168.10.42:27989", status)
        self.assertIn("https://192.168.10.42:27990/pin", status)
        self.assertNotIn(":47990", status)
        origins, = [a for a in args if a.startswith("csrf_allowed_origins=")]
        self.assertIn("https://proxy.local:444", origins)
        self.assertIn("https://bato-salon.local:27990", origins)
        self.assertNotIn(":47990", origins)
        mountd.close()
        f.run_cmd(f.service, "restart")
        status, args = self.launched(2)
        self.assertIn("port=27989", args)
        self.assertIn(":27990/pin", status)
        self.assertEqual(config.read_bytes(), original)
        # A foreign Xorg port preference must never change labwc's default.
        self.assertFalse((f.base / "sunshine.conf.port").exists())

    def test_exhaustion_aborts_install_before_activation(self):
        f = self.fixture
        self.occupy_control(47999)
        (f.sysctl / "ip_local_port_range").write_text("1024 65535\n")
        result = f.run_cmd(f.src / "install.sh", fail=True)
        self.assertIn("UDP 47999", result)
        self.assertIn("Aucun groupe", result)
        self.assertFalse(f.current.exists())
        self.assertFalse(f.service.exists())
        self.assertFalse((f.base / "sunshine.conf").exists())
        self.assertFalse((f.base / "sunshine.conf.port").exists())

    def test_wayland_boot_conflict_after_install_and_auto_update(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        self.launched(1)
        self.occupy_control(47999)
        self.occupy_control(27999)
        f.release("v2026.915.3")
        (f.base / "last-check").unlink()
        f.run_cmd(f.service, "restart")
        status, args = self.launched(2)
        self.assertIn("v2026.915.3", status)
        self.assertIn("port=28989", args)
        self.assertIn("https://192.168.10.42:28990/pin", status)
        self.assertEqual((f.base / "sunshine.conf.port").read_text().strip(), "28989")
        self.assertFalse((f.base / "sunshine-x11.conf.port").exists())

    def test_wayland_upgrade_via_441_installer_with_new_conflict(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh", "--no-auto")
        status, args = self.launched(1)
        self.assertIn(":47990/pin", status)
        self.assertFalse(any(a.startswith("port=") for a in args))
        config = f.base / "sunshine.conf"
        original = config.read_bytes()
        installer = f.current / "install.sh"
        installer.write_text(installer.read_text().replace(', "tools/ports.py"', ''))
        self.assertNotIn("tools/ports.py", installer.read_text())
        (f.current / "tools/ports.py").unlink()
        self.occupy_control(47999)
        f.run_cmd(f.service, "update")
        status, args = self.launched(2)
        self.assertTrue((f.current / "tools/ports.py").is_file())
        self.assertIn("Auto off", status)
        self.assertIn("port=27989", args)
        self.assertIn("https://bato-salon:27990/pin", status)
        self.assertEqual(config.read_bytes(), original)

    def test_explicit_port_only_overridden_while_busy_without_opening_lan_ui(self):
        f = self.fixture
        f.xorg()
        config = f.base / "sunshine-x11.conf"
        original = b"capture = x11\nport = 27989\norigin_web_ui_allowed = pc\n"
        config.write_bytes(original)
        f.run_cmd(f.src / "install.sh")
        status, args = self.launched(1)
        self.assertIn("27989", status)
        self.assertFalse(any(a.startswith("port=") for a in args))
        holder = self.occupy_control(27999)
        f.run_cmd(f.service, "restart")
        status, args = self.launched(2)
        override, = [a for a in args if a.startswith("port=")]
        self.assertNotEqual(override, "port=27989")
        self.assertIn(override.split("=")[1], status)
        self.assertNotIn("/pin", status)
        self.assertFalse(any(a.startswith("csrf_allowed_origins=") for a in args))
        holder.close()
        f.run_cmd(f.service, "restart")
        status, args = self.launched(3)
        self.assertIn("27989", status)
        self.assertFalse(any(a.startswith("port=") for a in args))
        self.assertEqual(config.read_bytes(), original)

    def test_check_and_noop_update_leave_live_ports_alone(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        status, _ = self.launched(1)
        self.assertIn(":47990/pin", status)
        # The fixture runs sleep instead of the AppImage. Stand in for its UDP socket.
        sock = self.occupy_control(47999)
        for action in ("check", "update"):
            f.run_cmd(f.service, action)
            self.assertEqual(f.run_cmd(f.service, "status"), status)
        sock.close()
        f.run_cmd(f.service, "restart")
        status, args = self.launched(2)
        self.assertIn(":47990/pin", status)
        self.assertFalse(any(a.startswith("port=") for a in args))
