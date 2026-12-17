"""Local web origins must come only from the host, never a remote client."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import manager


class OriginsTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.config = Path(work.name) / "sunshine.conf"
        self.config.touch()
        for mock in (patch.object(manager, "LAN_OFF", Path(work.name) / "off"),
                     patch.object(manager.os, "uname")):
            mock.start()
            self.addCleanup(mock.stop)
        manager.os.uname.return_value.nodename = "BATO-SALON.local."

    def test_only_active_private_lan_addresses(self):
        output = """1: lo: <LOOPBACK,UP> mtu 65536 state UNKNOWN
    inet 127.0.0.1/8 scope host lo
2: enp2s0: <BROADCAST,UP,LOWER_UP> mtu 1500 state UP
    inet 192.168.10.42/24 brd 192.168.10.255 scope global dynamic enp2s0
    inet 192.168.10.42/24 scope global secondary enp2s0
    inet 198.51.100.10/24 scope global enp2s0
    inet 192.168.999.1/24 scope global enp2s0
3: eth0: <BROADCAST,UP> mtu 1500 state DOWN
    inet 10.1.1.1/24 scope global eth0
4: docker0: <BROADCAST,UP,LOWER_UP> mtu 1500 state UP
    inet 172.17.0.1/16 scope global docker0
5: wlan0: <BROADCAST,UP,LOWER_UP> mtu 1500 state UP
    inet 172.31.0.20/16 scope global wlan0
    inet 10.0.0.1/8 scope link wlan0
6: tun0: <UP,LOWER_UP> state UNKNOWN
    inet 10.0.0.9/24 scope global tun0"""
        with patch.object(manager.sp, "run", return_value=subprocess.CompletedProcess([], 0, output)):
            self.assertEqual(manager.lan_addresses(), ["192.168.10.42", "172.31.0.20"])

    def test_no_override_of_explicit_restrictions_or_unusual_values(self):
        with patch.object(manager, "lan_addresses", return_value=["10.2.3.4"]):
            for entry in ("origin_web_ui_allowed = pc # local only", "bind_address = 127.0.0.1",
                          "bind_address = ::1", "bind_address = 10.2.3.9", "port = 99999",
                          "csrf_allowed_origins = https://proxy.local:444/path"):
                with self.subTest(entry=entry):
                    self.config.write_text(entry)
                    self.assertEqual(manager.web_origins(self.config), ([], None))

    def test_bind_filter_and_existing_origins(self):
        expected = ["https://10.2.3.4:47990", "https://bato-salon:47990", "https://bato-salon.local:47990"]
        self.config.write_text("bind_address = 10.2.3.4\ncsrf_allowed_origins = " + ", ".join(expected))
        with patch.object(manager, "lan_addresses", return_value=["10.2.3.4", "10.2.3.5"]):
            self.assertEqual(manager.web_origins(self.config), (expected, None))

    def test_delayed_dhcp_and_nonlocal_hostname(self):
        manager.os.uname.return_value.nodename = "unrelated.example.com"
        with patch.object(manager, "lan_addresses", side_effect=[[], [], ["10.1.2.3"]]), \
                patch.object(manager.shutil, "which", return_value="ip"), \
                patch.object(manager.time, "sleep") as pause:
            local, option = manager.web_origins(self.config, wait=True)
            self.assertEqual(pause.call_count, 2)
            self.assertEqual(local, ["https://10.1.2.3:47990"])
            self.assertEqual(option, "csrf_allowed_origins=https://10.1.2.3:47990")

    def test_ip_unavailable(self):
        with patch.object(manager.sp, "run", side_effect=FileNotFoundError), \
                patch.object(manager.shutil, "which", return_value=None):
            local, _ = manager.web_origins(self.config, wait=True)
            self.assertEqual(local, ["https://bato-salon:47990", "https://bato-salon.local:47990"])
