"""Install the complete Xorg service against an isolated, simulated DRM device."""
import hashlib
import json
import time
import unittest

import test_install
from tools.fallback_edid import fallback_edid


# Regular files do not implement sysfs status transitions or debugfs 'reset'.
DRM_WRITE = '''
    root = Path(os.environ["FIXTURE"])
    assert root in path.parents
    if path.name == "edid_override":
        path.write_bytes(b"" if data == b"reset" else data)
    elif path.name == "status" and data in (b"on", b"detect"):
        force = root / "sys/kernel/debug/dri/0/HDMI-A-1/force"
        force.write_text("on" if data == b"on" else "unspecified")
        path.write_text("connected" if data == b"on" else "disconnected")
    else:
        raise AssertionError(path)
    return
'''


class AutoServiceTest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.calls = f.xorg_no_monitor()
        drm = f.root / "sys/class/drm"
        gpu = f.root / "sys/devices/0000:03:00.0"
        (gpu / "amdgpu").mkdir(parents=True)
        (gpu / "driver").symlink_to("amdgpu")
        (drm / "card0").mkdir(parents=True)
        (drm / "card0/device").symlink_to(gpu)
        (drm / "card0/dev").write_text("226:0")
        self.port = drm / "card0-HDMI-A-1"
        self.port.mkdir()
        (self.port / "connector_id").write_text("42")
        self.plug(b"")
        debug = f.root / "sys/kernel/debug"
        node = debug / "dri/0/HDMI-A-1"
        node.mkdir(parents=True)
        self.override = node / "edid_override"
        self.override.touch()
        (node / "force").write_text("unspecified")
        self.active = f.root / "run/sunshine-hdmi/active.json"
        self.profile = f.base / "hdmi-profile.json"
        mounts = f.root / "mounts"
        mounts.write_text(f"debugfs {debug} debugfs rw 0 0\n")
        for cmd in ("mount", "umount"):
            f.command(cmd, "exit 93")
        helper = f.src / "tools/headless_x11.py"
        text = helper.read_text().replace("/proc/mounts", str(mounts))
        self.assertIn(f'DRM = Path("{drm}")', text)
        start = text.index("def write(path, data):")
        text = text[:start] + "def write(path, data):" + DRM_WRITE + "\n" + text[text.index("@contextmanager", start):]
        helper.write_text(text.replace("time.sleep(6)", "time.sleep(0.01)"))
        manager = f.src / "manager.py"
        manager.write_text(manager.read_text().replace("time.sleep(3)", "time.sleep(0.03)")
                           .replace("time.sleep(4)", "time.sleep(0.04)"))
        f.command("xrandr", r'''
[[ $DISPLAY == :2 && $XAUTHORITY == "$FIXTURE/Xauthority" ]]
echo "$*" >> "$FIXTURE/xrandr.log"
port="$FIXTURE/sys/class/drm/card0-HDMI-A-1"
case "$*" in
    --query|--prop)
        size="320 x 200"
        if grep -q '^enabled' "$port/enabled"; then size="1920 x 1080"; fi
        echo "Screen 0: minimum 320 x 200, current $size, maximum 16384 x 16384"
        echo "DP-1 disconnected"
        if grep -q '^connected' "$port/status"; then
            if grep -q '^enabled' "$port/enabled"; then
                echo "HDMI-1 connected primary 1920x1080+0+0"
                echo "   1920x1080  60.00*+"
            else
                echo "HDMI-1 connected (normal left inverted right x axis y axis)"
                echo "   1920x1080  60.00+"
            fi
        else
            echo "HDMI-1 disconnected"
        fi
        echo "    CONNECTOR_ID: 42" ;;
    "--output HDMI-1 --mode 1920x1080 --rate 60 --primary")
        grep -q '^connected' "$port/status"
        echo enabled > "$port/enabled" ;;
    "--output HDMI-1 --off --fb 1920x1080") echo disabled > "$port/enabled" ;;
    --listactivemonitors)
        echo "Monitors: 1"
        echo " 0: +*HDMI-1 1920/480x1080/270+0+0 HDMI-1" ;;
    *) exit 99 ;;
esac''')
        f.command("batocera-resolution", r'''
[[ "$*" == currentResolution ]]
grep -q '^enabled' "$FIXTURE/sys/class/drm/card0-HDMI-A-1/enabled"
echo 1920x1080''')
        f.snapshot()

    def plug(self, data):
        (self.port / "edid").write_bytes(data)
        (self.port / "enabled").write_text("enabled" if data else "disabled")
        (self.port / "status").write_text("connected" if data else "disconnected")

    def check_screen(self, source, edid):
        f = self.fixture
        for _ in range(120):
            if "active en 1080p60" in f.log.read_text():
                break
            time.sleep(.025)
        else:
            self.fail(f.log.read_text())
        state = json.loads(self.active.read_bytes())
        self.assertEqual(state["source"], source)
        self.assertEqual(state["digest"], hashlib.sha256(edid).hexdigest())
        self.assertEqual(self.override.read_bytes(), edid)
        actions = self.calls.read_text().splitlines()
        self.assertEqual(actions.count("--output HDMI-1 --mode 1920x1080 --rate 60 --primary"), 1)
        self.assertNotIn("--fb 1920x1080", actions)
        self.assertEqual(f.log.read_text().count("Launching Sunshine"), 1)

    def test_auto_fallback_at_boot_and_disable(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.check_screen("fallback", fallback_edid())
        self.assertIn("EDID appliqué (secours) | HDMI-1", f.run_cmd(f.service, "status"))
        self.assertFalse(self.profile.exists())
        f.run_cmd(f.service, "hdmi", "off")
        self.assertFalse(self.active.exists())
        self.assertEqual(self.override.read_bytes(), b"")
        self.assertEqual((self.port / "status").read_text(), "disconnected")

    def test_real_screen_learned_then_restored_by_watcher(self):
        f = self.fixture
        screen = bytearray(fallback_edid())
        screen[10] += 1  # distinct product ID, with updated base checksum
        screen[127] = -sum(screen[:127]) & 255
        self.plug(bytes(screen))
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertTrue(self.profile.exists(), f.log.read_text())
        self.assertFalse(self.active.exists())
        self.assertEqual(self.override.read_bytes(), b"")
        self.assertNotIn("--output", self.calls.read_text())
        self.plug(b"")
        self.check_screen("screen", bytes(screen))
