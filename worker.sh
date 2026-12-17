#!/bin/bash
# The manager prepares the session environment.
set -eu
MANAGER="$(dirname "$0")/manager.py"
if [[ ${1:-} == x11 ]]; then
  exec python3 -IBu "$MANAGER" _serve
fi

exec python3 -IBu - "$MANAGER" <<'PY'
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

RC = Path(os.environ["XDG_CONFIG_HOME"]) / "labwc/rc.xml"
SOCKET = Path(os.environ["XDG_RUNTIME_DIR"]) / os.environ["WAYLAND_DISPLAY"]
WATCH_SECONDS = 5
RETRY_SECONDS = 3
TARGET = ["wlr-randr", "--output", "SUNSHINE", "--on", "--custom-mode", "1920x1080@60Hz"]
ADD = ["wtype", "-M", "ctrl", "-M", "alt", "-k", "F11", "-m", "alt", "-m", "ctrl"]


def log(message):
    print(time.strftime("[%Y-%m-%dT%H:%M:%S%z]"), message)


def run(*args):
    return sp.run(args, env=dict(os.environ, LC_ALL="C"), timeout=5,
                  capture_output=True, text=True, errors="replace", check=True).stdout


def shortcuts():
    """Validate both bindings before editing. Preserve everything outside keyboard."""
    original = RC.read_bytes()
    root = ET.fromstring(original)
    if root.tag != 'labwc_config' or len(root.findall('keyboard')) != 1:
        raise ValueError('Expected one labwc keyboard section, rc.xml unchanged')
    missing = []
    for key, name in [('C-A-F11', 'VirtualOutputAdd'), ('C-A-F12', 'VirtualOutputRemove')]:
        found = False
        for binding in root.findall('keyboard/keybind'):
            combo = binding.get('key') or binding.findtext('key', '')
            if set(combo.strip().upper().split('-')) != set(key.split('-')):
                continue
            actions = binding.findall('action')
            if (found or len(actions) != 1 or actions[0].get('name') != name
                    or actions[0].get('output_name') != 'SUNSHINE'):
                raise ValueError(f'Conflicting {key} shortcut in {RC}, rc.xml unchanged')
            found = True
        if not found:
            missing.append(f'  <keybind key="{key}"><action name="{name}" output_name="SUNSHINE" /></keybind>\n  ')
    if not missing:
        return False
    backup = RC.with_name(RC.name + '.bak-sunshine-service')
    if RC.is_symlink() or backup.is_symlink():
        raise ValueError('Refusing to overwrite a labwc symlink')
    if original.count(b'</keyboard>') != 1:
        raise ValueError('Ambiguous labwc keyboard section, rc.xml unchanged')
    updated = original.replace(b'</keyboard>', ''.join(missing).encode() + b'</keyboard>')
    ET.fromstring(updated)
    pid = int(run('pgrep', '-o', '-x', 'labwc').strip())
    if pid <= 1:
        raise ValueError('Invalid labwc PID')
    with tempfile.NamedTemporaryFile(dir=RC.parent, delete=False) as tmp:
        tmp.write(updated)
    try:
        if RC.read_bytes() != original:
            raise OSError('rc.xml changed during startup')
        shutil.copymode(RC, tmp.name)
        # Batocera may regenerate rc.xml on each start. Keep the first
        # pre-Sunshine copy instead of replacing it on every reload.
        if not backup.exists():
            with backup.open("xb") as saved:
                os.fchmod(saved.fileno(), 0o600)
                saved.write(original)
        os.replace(tmp.name, RC)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    os.kill(pid, signal.SIGHUP)
    log("Restored SUNSHINE shortcuts, reloading labwc")
    return True


def output_state(report):
    # HDMI can also be at 1080p60. Check only a unique named headless output.
    outputs = [block for block in re.split(r"\n(?=\S)", report)
               if re.match(r'^SUNSHINE(?:\s|$)', block)]
    if not outputs:
        return "absent"
    if len(outputs) != 1 or not re.match(r'^SUNSHINE\s+"Headless output', outputs[0]):
        raise ValueError("SUNSHINE already names a different display")
    if (re.search(r"^\s*Enabled:\s+yes\s*$", outputs[0], re.M) and
            re.search(r"^\s*1920x1080 px, 60(?:\.0+)? Hz .*\bcurrent\b", outputs[0], re.M)):
        return "ready"
    return "configure"


class VirtualOutput:
    def __init__(self):
        self.session = None
        self.last = None
        self.tries = {}

    def check(self):
        try:
            if not SOCKET.is_socket():
                self.session = None
                return "waiting for labwc"
            state = output_state(run("wlr-randr"))
            # Recheck bindings when Batocera refreshes rc.xml or replaces labwc.
            info = RC.stat()
            session = (SOCKET.stat().st_ino, info.st_ino, info.st_mtime_ns, info.st_size)
            if session != self.session:
                run("pgrep", "-x", "labwc")
                changed = shortcuts()
                if changed:
                    self.session = None
                    return "reloading labwc"
                verified = RC.stat()
                if session != (SOCKET.stat().st_ino, verified.st_ino, verified.st_mtime_ns, verified.st_size):
                    return "waiting for stable labwc configuration"
                self.session = session
                self.tries.clear()
            if state == "ready":
                self.tries.clear()
                return "ready"
            # Transient failures are retried, but never inject shortcuts forever.
            tries, due = self.tries.get(state, (0, 0))
            if tries >= 3:
                return f"{state} (retry limit reached)"
            if time.monotonic() >= due:
                self.tries[state] = (tries + 1, time.monotonic() + RETRY_SECONDS)
                run(*(ADD if state == "absent" else TARGET))
            return state
        except ValueError as error:
            return f"conflict: {error}"
        except (OSError, sp.SubprocessError, ET.ParseError) as error:
            # A partially rewritten rc.xml can be visible during startup.
            return f"unavailable: {error}"

    def poll(self):
        state = self.check()
        if state != self.last:
            log(f"Wayland output {state}")
            self.last = state
        return state


def prepare(output):
    # ES itself can wait for an output. Create it first, then keep checking
    # while ES comes up as Batocera can regenerate the labwc config again.
    stable = 0
    es = False
    for tick in range(180):
        state = output.poll()
        if state.startswith("conflict:"):
            raise SystemExit(1)
        stable = stable + 1 if state == "ready" else 0
        if stable and not es:
            # Linux truncates the process name. Match the full command.
            es = sp.run(["pgrep", "-f", r"(^|/)emulationstation( |$)"], stdout=sp.DEVNULL).returncode == 0
        if stable >= 4 and (es or tick >= 120):
            return
        sp.run(["sleep", "1"], check=True)
    raise SystemExit("SUNSHINE output unavailable or unstable")


def watch(output, parent):
    # The service leader execs Sunshine. A pidfd wakes us on its exit even
    # when the AppImage quits on its own, without a service stop signal.
    poll = select.poll()
    try:
        poll.register(os.pidfd_open(parent), select.POLLIN)
    except (AttributeError, OSError):
        pass  # Older Python/kernel: check our parent every interval instead.
    while os.getppid() == parent and not poll.poll(WATCH_SECONDS * 1000):
        if os.getppid() == parent:
            output.poll()


output = VirtualOutput()
prepare(output)
parent = os.getpid()
try:
    child = os.fork()
except OSError as error:
    log(f"Unable to monitor Wayland output: {error}")
else:
    if child == 0:
        watch(output, parent)
        sys.exit(0)
os.execv(sys.executable, [sys.executable, "-IBu", sys.argv[1], "_serve"])
PY
