"""Local socket checks, profile preferences and kernel port allocations."""
import errno
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from tools import ports


class PortTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.cache = root / "sunshine.conf.port"
        self.dynamic = root / "ip_local_port_range"
        self.dynamic.write_text("32768\t60999\n")
        self.reserved = root / "ip_local_reserved_ports"
        self.reserved.write_text("\n")
        self.enterContext(patch.object(ports, "SYSCTL", root))

    def test_all_seven_binds_and_immediate_release(self):
        address = (socket.AF_INET, "127.0.0.1")
        for kind, name, offsets in ((socket.SOCK_STREAM, "TCP", (-5, 0, 1, 21)),
                                    (socket.SOCK_DGRAM, "UDP", (9, 10, 11))):
            for offset in offsets:
                with self.subTest(protocol=name, offset=offset):
                    with socket.socket(socket.AF_INET, kind) as occupied:
                        occupied.bind((address[1], 0))
                        actual = occupied.getsockname()[1]
                        if kind == socket.SOCK_STREAM:
                            occupied.listen()
                        base = actual - offset
                        self.assertEqual(ports.conflict(address, base), f"{name} {actual}")
                    self.assertFalse(ports.conflict(address, base))
                    with socket.socket(socket.AF_INET, kind) as probe:
                        probe.bind((address[1], actual))

    def test_tcp_listener_with_reuse_and_local_bind(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            base = listener.getsockname()[1]
            self.assertEqual(ports.conflict(ports.endpoint({}), base), f"TCP {base}")
            self.assertEqual(ports.conflict(ports.endpoint({"bind_address": "127.0.0.2"}), base), "")

    def test_dual_stack_and_bind_restrictions(self):
        self.assertEqual(ports.endpoint({}), (socket.AF_INET, "0.0.0.0"))
        dual = {"address_family": "both"}
        self.assertEqual(ports.endpoint(dual), (socket.AF_INET6, "::"))
        self.assertEqual(ports.endpoint(dict(dual, bind_address="::1")), (socket.AF_INET6, "::1"))
        self.assertEqual(ports.endpoint(dict(dual, bind_address="10.0.0.1")), (socket.AF_INET, "10.0.0.1"))
        with self.assertRaises(ValueError):
            ports.endpoint({"bind_address": "::1"})
        with self.assertRaises(ValueError):
            ports.endpoint({"bind_address": "bad host"})

    @unittest.skipUnless(socket.has_ipv6, "No IPv6 support")
    def test_ipv6_wildcard_detects_ipv4_udp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
            occupied.bind(("127.0.0.1", 0))
            port = occupied.getsockname()[1]
            try:
                result = ports.conflict(ports.endpoint({"address_family": "both"}), port - 10)
            except OSError as exc:
                if exc.errno in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
                    self.skipTest("IPv6 disabled on this host")
                raise
            self.assertEqual(result, f"UDP {port}")

    def test_skip_dynamic_and_reserved_ranges_including_offsets(self):
        self.dynamic.write_text("28010 28099")
        self.reserved.write_text("28984,29998-30002\n")
        self.assertEqual(ports.excluded(), {27989, 28989, 29989})
        with patch.object(ports, "conflict", side_effect=["UDP 47999", ""]) as probe:
            self.assertEqual(ports.select({}, self.cache).base, 30989)
        self.assertEqual([x.args[1] for x in probe.call_args_list], [47989, 30989])
        self.assertEqual(self.reserved.read_text(), "28984,29998-30002\n")

    def test_busy_primary_and_first_fallback(self):
        with patch.object(ports, "conflict", side_effect=["UDP 47999", "TCP 27990", ""]):
            self.assertEqual(ports.select({}, self.cache), (28989, True, "UDP 47999"))

    def test_preference_and_revalidation(self):
        ports.remember(self.cache, 27989)
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o600)
        with patch.object(ports, "conflict", return_value=""):
            self.assertEqual(ports.select({}, self.cache), (27989, True, ""))
            self.assertEqual(ports.select({"port": "48989"}, self.cache), (48989, False, ""))
            self.reserved.write_text("27999")
            self.assertEqual(ports.select({}, self.cache), (47989, False, ""))

    def test_busy_remembered_port_can_return_to_default(self):
        ports.remember(self.cache, 27989)
        with patch.object(ports, "conflict", side_effect=lambda _, p: "" if p == 47989 else "UDP 27999"):
            selected = ports.select({}, self.cache)
        self.assertEqual(selected, (47989, False, "UDP 27999"))
        ports.remember(self.cache, selected.base)
        self.assertFalse(self.cache.exists())

    def test_invalid_or_symlinked_preference_not_used(self):
        with patch.object(ports, "conflict", return_value=""):
            for value in ("12345", "27989\nport=10000", "x", "0"):
                self.cache.write_text(value)
                self.assertEqual(ports.select({}, self.cache).base, 47989)
            other = self.cache.with_name("user-file")
            other.write_text("27989\n")
            self.cache.unlink()
            self.cache.symlink_to(other)
            self.assertEqual(ports.select({}, self.cache).base, 47989)
            with self.assertRaises(OSError):
                ports.remember(self.cache, 28989)
            self.assertTrue(self.cache.is_symlink())
            self.assertEqual(other.read_text(), "27989\n")

    def test_invalid_port_or_other_socket_errors_never_pick_another_port(self):
        for value in ("0", "1028", "65515", "27989 extra", "something"):
            with self.assertRaises(ValueError):
                ports.select({"port": value}, self.cache)
        with patch.object(ports.socket, "socket") as opened:
            sock = opened.return_value.__enter__.return_value
            sock.bind.side_effect = OSError(errno.EADDRNOTAVAIL, "DHCP")
            with self.assertRaises(OSError) as exc:
                ports.select({"port": "27989"}, self.cache)
            self.assertEqual(exc.exception.errno, errno.EADDRNOTAVAIL)
            sock.bind.assert_called_once_with(("0.0.0.0", 27984))

    def test_exhaustion_is_bounded_and_does_not_change_config(self):
        with patch.object(ports, "conflict", return_value="UDP 47999") as probe:
            with self.assertRaisesRegex(RuntimeError, "UDP 47999.*Aucun groupe"):
                ports.select({}, self.cache)
            self.assertEqual(probe.call_count, len(ports.ALTERNATIVES) + 1)
        self.assertFalse(self.cache.exists())
