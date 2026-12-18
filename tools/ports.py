"""Check Sunshine's local sockets before launch, including the late RTSP session binds."""
import errno
import ipaddress
import os
from pathlib import Path
import re
import socket
import tempfile
from typing import NamedTuple

DEFAULT = 47989
# Sunshine nvhttp, HTTP, web UI, RTSP and video, ENet control, audio.
TCP = (-5, 0, 1, 21)
UDP = (9, 10, 11)
ALTERNATIVES = (27989, 28989, 29989, 30989, 31989, 26989, 25989, 24989, 23989, 22989, 21989, 20989)
SYSCTL = Path("/proc/sys/net/ipv4")


class Selection(NamedTuple):
    base: int
    override: bool
    conflict: str

    def summary(self):
        reason = f"{self.conflict} occupé au démarrage · " if self.conflict else ""
        return (f"{reason}Moonlight {self.base} | Web {self.base + 1} | "
                f"RTSP {self.base + 21} TCP | Contrôle {self.base + 10} UDP")


def endpoint(settings):
    dual = settings.get("address_family") == "both"
    host = settings.get("bind_address") or ("::" if dual else "0.0.0.0")
    # An explicit IPv4 bind on a dual-stack host also limits Sunshine to IPv4.
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("Vérifie l’adresse IP bind_address de Sunshine.") from None
    if addr.version == 6 and not dual:
        raise ValueError("Une adresse IPv6 nécessite address_family = both.")
    return socket.AF_INET6 if addr.version == 6 else socket.AF_INET, str(addr)


def conflict(address, base):
    """Probe only local binds. Never listen, send traffic or keep a socket open."""
    family, host = address
    for kind, protocol, offsets in ((socket.SOCK_STREAM, "TCP", TCP), (socket.SOCK_DGRAM, "UDP", UDP)):
        for offset in offsets:
            port = base + offset
            with socket.socket(family, kind) as sock:
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                if kind == socket.SOCK_STREAM:
                    # As in Sunshine, allow old TCP connections in TIME_WAIT.
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind((host, port))
                except OSError as exc:
                    if exc.errno == errno.EADDRINUSE:
                        return f"{protocol} {port}"
                    raise
    return ""


def excluded():
    """Never select a fallback from the kernel's dynamic range or reserved ports."""
    first, last = map(int, (SYSCTL / "ip_local_port_range").read_text().split())
    ranges = [(first, last)]
    try:
        reserved = (SYSCTL / "ip_local_reserved_ports").read_text().strip()
    except FileNotFoundError:
        reserved = ""
    for entry in reserved.split(","):
        if entry:
            low, _, high = entry.partition("-")
            ranges.append((int(low), int(high or low)))
    return {base for base in ALTERNATIVES
            if any(low <= base + offset <= high for offset in TCP + UDP for low, high in ranges)}


def select(settings, cache):
    explicit = "port" in settings
    value = settings.get("port", str(DEFAULT))
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if not re.fullmatch(r"[0-9]+|0x[0-9a-fA-F]+", value):
        raise ValueError("Port Sunshine invalide.")
    requested = int(value, 16 if value.startswith("0x") else 10)
    if not 1029 <= requested <= 65514:
        raise ValueError("Le port Sunshine doit être compris entre 1029 et 65514.")
    address = endpoint(settings)
    preferred = requested
    skip = None
    if not explicit and not cache.is_symlink() and cache.is_file():
        with cache.open("rb") as stream:
            saved = stream.read(16)
        if re.fullmatch(rb"[0-9]{5}\n?", saved) and int(saved) in ALTERNATIVES:
            skip = excluded()
            if int(saved) not in skip:
                preferred = int(saved)
    busy = conflict(address, preferred)
    if not busy:
        return Selection(preferred, preferred != requested, "")
    if skip is None:
        skip = excluded()
    for base in ALTERNATIVES:
        if base != preferred and base not in skip and not conflict(address, base):
            return Selection(base, base != requested, busy)
    if preferred != requested and not conflict(address, requested):
        return Selection(requested, False, busy)
    raise RuntimeError(f"{busy} occupé. Aucun groupe de ports de secours disponible. "
                       "Choisis un autre port dans le profil Sunshine.")


def remember(cache, base):
    """Keep automatic choices stable without editing either Sunshine profile."""
    if cache.is_symlink():
        raise OSError("Lien symbolique ignoré")
    if base == DEFAULT:
        cache.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=cache.parent, delete=False) as tmp:
        try:
            tmp.write(f"{base}\n".encode())
            tmp.flush()
            os.replace(tmp.name, cache)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
