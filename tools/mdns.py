"""Help IPv6 mDNS listeners resolve Sunshine's local IPv4, without modifying Avahi."""
import os
import re
import select
import signal
import subprocess as sp


SERVICE = "_nvstream._tcp"
CHECK_SECONDS = 10
RETRY_SECONDS = 3


def target(addresses, bind):
    # avahi-publish applies to every Avahi interface. Never guess between LANs.
    if len(addresses) == 1 and bind in ("0.0.0.0", "::", addresses[0]):
        return addresses[0]
    return None


def browse(options):
    return sp.run(["avahi-browse", options, SERVICE], capture_output=True, check=True,
                  text=True, errors="replace", timeout=6, env=dict(os.environ, LC_ALL="C"))


def local_name():
    # This comes from the local daemon, not a neighbour's DNS response. Avahi
    # may have renamed this machine after a collision. Preserve its casing.
    result = browse("-vc")
    match = re.search(r"^Server version: .*; Host name: ([a-z0-9][a-z0-9-]{0,62}\.local)\.?$",
                      result.stderr, re.MULTILINE | re.IGNORECASE | re.ASCII)
    if match:
        return match[1]
    return None


def service_state(report, host, address, port):
    """Distinguish a confirmed local Sunshine from a missing or ambiguous record."""
    # avahi-browse can return success on a daemon disconnect with partial output.
    state = "unknown" if report.stderr.strip() else "absent"
    instance = host.partition(".")[0].lower()
    for line in report.stdout.splitlines():
        fields = line.split(";", 9)
        if len(fields) < 6 or fields[4:6] != [SERVICE, "local"]:
            continue
        same_instance = fields[3].lower() == instance
        if fields[0] == "=" and len(fields) >= 9 and fields[6].lower() == host.lower():
            if same_instance and fields[7:9] == [address, str(port)]:
                return "local"
            state = "unknown"
        elif same_instance:
            state = "unknown"
    return state


def withdraw(children):
    for child in children:
        if child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=1)
        except sp.TimeoutExpired:
            child.kill()
            child.wait()
    children.clear()


def advertise(address, port, confirmed, children, still_valid):
    host = local_name()
    if not host or not still_valid():
        return confirmed
    state = service_state(browse("-rtp"), host, address, port)
    # Sunshine may lose its Avahi client on daemon restart. Restore only a
    # previously verified instance. Leave pending or conflicting names alone.
    restore = state == "absent" and host == confirmed
    if (state == "local" or restore) and still_valid():
        children.append(sp.Popen(["avahi-publish", "-a", "-R", host, address]))
        if restore:
            instance = host.partition(".")[0]
            children.append(sp.Popen(["avahi-publish", "-s", instance, SERVICE, str(port)]))
        return host
    return confirmed


def watch(parent, port, bind, addresses):
    """Follow the AppImage's lifetime and DHCP. Never block Sunshine startup."""
    poll = select.poll()
    try:
        poll.register(os.pidfd_open(parent), select.POLLIN)
    except (AttributeError, OSError):
        pass
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    def active():
        return not stopping and os.getppid() == parent

    def still_valid():
        return target(addresses(), bind) == current and active()

    signal.signal(signal.SIGTERM, stop)
    children = []
    confirmed = current = None
    try:
        while active():
            address = target(addresses(), bind)
            if address != current or any(child.poll() is not None for child in children):
                withdraw(children)
                current = address
            if address and not children:
                try:
                    confirmed = advertise(address, port, confirmed, children, still_valid)
                except (OSError, sp.SubprocessError):
                    withdraw(children)
            for _ in range(CHECK_SECONDS if children else RETRY_SECONDS):
                if not active() or poll.poll(1000):
                    return
    finally:
        withdraw(children)
