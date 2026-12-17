"""Exercise the installed Wayland worker without a real display or AppImage."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest

import test_install


class WaylandWatchTest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.rc = f.home / ".config/labwc/rc.xml"
        self.socket = f.root / "run/wayland-0"
        self.actions = f.root / "actions"
        self.polls = f.root / "polls"
        self.mode = f.root / "mode"
        self.mode.write_text("ready\n")
        self.actions.touch()
        worker = f.src / "worker.sh"
        worker.write_text(worker.read_text().replace("WATCH_SECONDS = 5", "WATCH_SECONDS = 0.05")
                          .replace("RETRY_SECONDS = 3", "RETRY_SECONDS = 0.1"))
        f.snapshot()
        # A real SIGHUP handler, isolated from the test process and the host.
        compositor = subprocess.Popen([sys.executable, "-c", """
import os, signal, time
from pathlib import Path
signal.signal(signal.SIGHUP, lambda *_: Path("reloaded").touch())
Path("labwc-pid").write_text(str(os.getpid()))
time.sleep(60)
"""], cwd=f.root)
        self.addCleanup(compositor.wait)
        self.addCleanup(compositor.terminate)
        self.wait_for(lambda: (f.root / "labwc-pid").exists())
        f.command("pgrep", r'''
case "$*" in
    "-o -x labwc") cat "$FIXTURE/labwc-pid" ;;
    "-x labwc") exit 0 ;;
    "-f "*emulationstation*) [[ $(cat "$FIXTURE/mode") == ready ]] || touch "$FIXTURE/early-es" ;;
    *) exit 1 ;;
esac''')
        f.command("wtype", r'''
[[ "$*" == "-M ctrl -M alt -k F11 -m alt -m ctrl" ]]
echo create >> "$FIXTURE/actions"
[[ ! -f $FIXTURE/refuse ]] || exit 1
echo configure > "$FIXTURE/mode"''')
        f.command("wlr-randr", r'''
if (( $# )); then
    echo "$*" >> "$FIXTURE/actions"
    [[ "$*" == "--output SUNSHINE --on --custom-mode 1920x1080@60Hz" ]]
    echo ready > "$FIXTURE/mode"
    exit 0
fi
echo "$PPID" >> "$FIXTURE/polls"
if [[ -f $FIXTURE/hdmi ]]; then
    printf 'HDMI-A-1 "Projector"\n  Enabled: yes\n  1920x1080 px, 60.000000 Hz (current)\n'
fi
case $(cat "$FIXTURE/mode") in
    ready) printf 'SUNSHINE "Headless output 2"\n  Enabled: yes\n  1920x1080 px, 60.000000 Hz (current)\n' ;;
    configure) printf 'SUNSHINE "Headless output 2"\n  Enabled: no\n' ;;
    conflict) echo 'SUNSHINE "Physical display"' ;;
    outage) exit 1 ;;
esac''')

    def wait_for(self, condition):
        for _ in range(150):
            if condition():
                return
            time.sleep(.02)
        self.fail(self.fixture.log.read_text() if self.fixture.log.exists() else "worker not ready")

    def polls_later(self):
        before = len(self.polls.read_text().splitlines())
        self.wait_for(lambda: len(self.polls.read_text().splitlines()) >= before + 4)

    def set_mode(self, state):
        staging = self.mode.with_suffix(".tmp")
        staging.write_text(state)
        staging.replace(self.mode)

    def start(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        return f

    def test_create_before_es_then_survive_hdmi_changes_and_labwc_restart(self):
        original = b"<labwc_config><keyboard></keyboard></labwc_config>"
        self.rc.write_bytes(original)
        self.set_mode("absent")
        f = self.start()
        self.assertFalse((f.root / "early-es").exists())
        self.assertTrue((f.root / "reloaded").exists())
        self.assertEqual(self.rc.with_name("rc.xml.bak-sunshine-service").read_bytes(), original)
        pair = ["create", "--output SUNSHINE --on --custom-mode 1920x1080@60Hz"]
        hdmi = f.root / "hdmi"
        hdmi.touch()
        self.polls_later()
        hdmi.unlink()
        self.polls_later()
        self.assertEqual(self.actions.read_text().splitlines(), pair)
        self.set_mode("absent")
        self.wait_for(lambda: self.mode.read_text().strip() == "ready")
        self.polls_later()
        self.assertEqual(self.actions.read_text().splitlines(), pair * 2)
        self.socket.unlink()
        self.wait_for(lambda: "waiting for labwc" in f.log.read_text())
        self.rc.write_bytes(original.replace(b"<keyboard>", b"<!-- regenerated --><keyboard>"))
        self.set_mode("absent")
        self.socket.touch()
        self.wait_for(lambda: self.mode.read_text().strip() == "ready")
        self.assertEqual(self.rc.read_text().count("VirtualOutputAdd"), 1)
        self.assertIn("regenerated", self.rc.read_text())
        self.assertEqual(self.rc.with_name("rc.xml.bak-sunshine-service").read_bytes(), original)
        self.assertEqual(self.actions.read_text().splitlines(), pair * 3)
        self.assertEqual(f.log.read_text().count("Launching Sunshine"), 1)

    def test_no_injection_on_query_failure_or_conflict_and_no_busy_loop(self):
        f = self.start()
        (f.root / "hdmi").touch()
        for state in ("outage", "conflict"):
            self.set_mode(state)
            self.polls_later()
        bindings = self.rc.read_bytes()
        conflict = bindings.replace(b"VirtualOutputAdd", b"NextWindow")
        self.rc.write_bytes(conflict)
        self.set_mode("absent")
        self.polls_later()
        self.assertEqual(self.actions.read_bytes(), b"")
        self.assertEqual(self.rc.read_bytes(), conflict)
        self.assertEqual(f.log.read_text().count("Conflicting C-A-F11"), 1)
        (f.root / "refuse").touch()
        self.rc.write_bytes(bindings)
        self.wait_for(lambda: "retry limit reached" in f.log.read_text())
        self.polls_later()
        self.assertEqual(self.actions.read_text().splitlines(), ["create"] * 3)
        self.set_mode("configure")
        self.wait_for(lambda: self.mode.read_text().strip() == "ready")
        self.assertEqual(f.log.read_text().count("Launching Sunshine"), 1)

    def test_watcher_exits_if_appimage_dies_outside_service_stop(self):
        f = self.start()
        self.polls_later()
        parent = int((f.root / "run/batocera-sunshine.pid").read_text().split()[0])
        watcher = int(self.polls.read_text().splitlines()[-1])
        self.assertNotEqual(parent, watcher)
        self.assertIn(b"sleep", Path(f"/proc/{parent}/cmdline").read_bytes())
        os.kill(parent, signal.SIGTERM)
        stat = Path(f"/proc/{watcher}/stat")
        self.wait_for(lambda: not stat.exists() or stat.read_text().split()[2] == "Z")
