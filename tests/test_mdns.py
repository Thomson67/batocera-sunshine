"""Verify LAN discovery without announcing anything on the test machine."""
import os
from pathlib import Path
import signal
import socket
import subprocess as sp
import time
import unittest
from unittest.mock import patch

import manager
import test_install
from tools import mdns


HOST = "BATO-SALON.local"
IP = "192.168.10.42"
OTHER = "=;eth0;IPv4;BATOCERA;_nvstream._tcp;local;BATOCERA.local;192.168.10.41;47989;\n"


def record(ip=IP, port=27989):
    return f"=;eth0;IPv4;BATO-SALON;_nvstream._tcp;local;{HOST};{ip};{port};\n"


class DiscoveryTest(unittest.TestCase):
    def test_only_one_eligible_address_and_matching_binding(self):
        for bind in ("0.0.0.0", "::", IP):
            self.assertEqual(mdns.target([IP], bind), IP)
            self.assertIsNone(mdns.target([IP, "10.1.1.1"], bind))
            self.assertIsNone(mdns.target([], bind))
        for bind in ("::1", "127.0.0.1", "192.168.1.10", "2001:db8::1"):
            self.assertIsNone(mdns.target([IP], bind))

    def test_only_local_daemon_hostname_is_trusted(self):
        with patch.object(mdns, "browse") as browse:
            for name in ("BATO-SALON-2.local", "PC.local.", "-alias.local", "a.b.local",
                         "bad;name.local", "test.lan", "x" * 64 + ".local"):
                browse.return_value.stderr = f"Server version: avahi 0.8; Host name: {name}\n"
                expected = name.rstrip(".") if name in ("BATO-SALON-2.local", "PC.local.") else None
                self.assertEqual(mdns.local_name(), expected)

    def test_ignore_unrelated_records_and_never_duplicate_uncertain_service(self):
        pending = "+;eth0;IPv6;BATO-SALON;_nvstream._tcp;local\n"

        def state(rows, error=""):
            return mdns.service_state(sp.CompletedProcess([], 0, OTHER + rows, error), HOST, IP, 27989)

        self.assertEqual(state(""), "absent")
        self.assertEqual(state("", "Client failure, exiting"), "unknown")
        self.assertEqual(state(pending + record()), "local")
        for rows in (pending, record(port=47989), record("10.0.0.1"),
                     record().replace(HOST, "other.local"), record().replace("BATO-SALON;", "other;")):
            self.assertEqual(state(rows), "unknown")

    def test_optional_tools_and_launch_failure(self):
        with patch.object(manager, "MDNS_OFF", Path("/this/path/does/not/exist")), \
                patch.object(manager.shutil, "which", return_value=None) as which, \
                patch.object(manager.sp, "Popen", side_effect=OSError("unavailable")) as launch:
            manager.start_discovery(27989, "0.0.0.0")
            launch.assert_not_called()
            which.return_value = "/bin/mock"
            manager.start_discovery(27989, "0.0.0.0")
            launch.assert_called_once()

    def test_no_service_invention_or_stale_address_after_slow_browse(self):
        with patch.object(mdns, "local_name", return_value=HOST), \
                patch.object(mdns, "browse") as browse, patch.object(mdns.sp, "Popen") as start:
            browse.return_value = sp.CompletedProcess([], 0, OTHER, "")
            self.assertIsNone(mdns.advertise(IP, 27989, None, [], lambda: True))
            mdns.advertise(IP, 27989, "OLD.local", [], lambda: True)
            browse.return_value = sp.CompletedProcess([], 0, record(), "")
            valid = iter([True, False])
            mdns.advertise(IP, 27989, None, [], lambda: next(valid))
            start.assert_not_called()

    def test_native_service_restored_itself(self):
        with patch.object(mdns, "local_name", return_value=HOST), \
                patch.object(mdns, "browse", return_value=sp.CompletedProcess([], 0, record(), "")), \
                patch.object(mdns.sp, "Popen") as start:
            mdns.advertise(IP, 27989, HOST, [], lambda: True)
            start.assert_called_once_with(["avahi-publish", "-a", "-R", HOST, IP])

    def test_unresponsive_helper_is_reaped(self):
        with patch.object(mdns.sp, "Popen") as process:
            child = process.return_value
            child.poll.return_value = None
            child.wait.side_effect = [sp.TimeoutExpired("avahi-publish", 1), -9]
            children = [child]
            mdns.withdraw(children)
            child.terminate.assert_called_once()
            child.kill.assert_called_once()
            self.assertEqual(children, [])


class InstalledDiscoveryTest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.log = f.root / "announcements"
        self.records = f.root / "records"
        self.records.write_text(OTHER + record())
        f.command("avahi-browse", '''
[[ "$2" == _nvstream._tcp && $LC_ALL == C ]]
echo "$1" >> "$FIXTURE/browses"
case "$1" in
    -vc) echo 'Server version: avahi 0.8; Host name: BATO-SALON.local' >&2 ;;
    -rtp) cat "$FIXTURE/records" ;;
    *) exit 5 ;;
esac''')
        f.command("avahi-publish", '''
echo "$$ $*" >> "$FIXTURE/announcements"
exec /bin/sleep 120''')
        helper = f.src / "tools/mdns.py"
        helper.write_text(helper.read_text().replace("CHECK_SECONDS = 10", "CHECK_SECONDS = 1")
                          .replace("RETRY_SECONDS = 3", "RETRY_SECONDS = 1"))
        f.snapshot()

    def events(self, count):
        for _ in range(120):
            rows = self.log.read_text().splitlines() if self.log.exists() else []
            if len(rows) >= count:
                return [(int(row.split()[0]), row.split(" ", 1)[1]) for row in rows]
            time.sleep(.05)
        self.fail(f"Expected {count} announcements, got {rows}. {self.fixture.log.read_text()}")

    def gone(self, pid):
        for _ in range(60):
            try:
                if manager.proc_fields(Path(f"/proc/{pid}/stat"))[0] == b"Z":
                    return
            except FileNotFoundError:
                return
            time.sleep(.05)
        self.fail(f"Publisher {pid} still running")

    def test_xorg_custom_port_and_avahi_restart(self):
        f = self.fixture
        f.xorg()
        config = f.base / "sunshine-x11.conf"
        original = b"capture = x11\nport = 27989\norigin_web_ui_allowed = pc\n"
        config.write_bytes(original)
        f.run_cmd(f.src / "install.sh", "--no-auto")
        f.wait_launch(1)
        (pid, first), = self.events(1)
        self.assertEqual(first, f"-a -R {HOST} {IP}")
        self.assertNotIn("/pin", f.run_cmd(f.service, "status"))
        self.records.write_text(OTHER)
        os.kill(pid, signal.SIGTERM)
        recovered = self.events(3)[1:]
        self.assertCountEqual([row for _, row in recovered], [first, "-s BATO-SALON _nvstream._tcp 27989"])
        self.assertEqual(config.read_bytes(), original)
        f.run_cmd(f.service, "stop")
        for child, _ in recovered:
            self.gone(child)

    def test_wayland_conflict_uses_selected_port_and_follows_dhcp_and_app_exit(self):
        f = self.fixture
        sock = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        sock.bind(("127.0.0.1", 47999))
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        (pid, first), = self.events(1)
        self.assertEqual(first, f"-a -R {HOST} {IP}")
        self.assertIn("Moonlight 27989", f.run_cmd(f.service, "status"))
        new = "192.168.10.99"
        self.records.write_text(OTHER + record(new))
        f.command("ip", f'''echo '2: eth0: <BROADCAST,UP> state UP
    inet {new}/24 scope global eth0' ''')
        _, (new_pid, second) = self.events(2)
        self.assertEqual(second, f"-a -R {HOST} {new}")
        self.gone(pid)
        parent = int((f.root / "run/batocera-sunshine.pid").read_text().split()[0])
        os.kill(parent, signal.SIGTERM)
        self.gone(new_pid)

    def test_upgrade_via_450_installer_default_port_and_opt_out(self):
        f = self.fixture
        self.records.write_text(OTHER + record(port=47989))
        off = f.base / "mdns.off"
        off.touch()
        f.run_cmd(f.src / "install.sh", "--no-auto")
        f.wait_launch(1)
        installer = f.current / "install.sh"
        installer.write_text(installer.read_text().replace(', "tools/mdns.py"', ''))
        (f.current / "tools/mdns.py").unlink()
        self.assertFalse((f.root / "browses").exists())
        off.unlink()
        f.run_cmd(f.service, "update")
        f.wait_launch(2)
        self.assertTrue((f.current / "tools/mdns.py").is_file())
        (_, args), = self.events(1)
        self.assertEqual(args, f"-a -R {HOST} {IP}")
        self.assertIn("Auto off", f.run_cmd(f.service, "status"))
