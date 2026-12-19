"""Offline end-to-end simulation in a disposable, unprivileged Batocera tree."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tarfile
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = "sunshine.AppImage"


class InstallTest(unittest.TestCase):
    real_app = False

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.home = self.root / "system"
        self.base = self.home / "sunshine"
        self.service = self.home / "services/SUNSHINE"
        self.log = self.root / "run/captured-output"
        self.current = self.base / "current"
        self.src = self.root / "batocera-sunshine-main"
        for folder in ["run", "dev/dri", "bin", "system/.config/labwc", "system/services",
                       "system/sunshine", "batocera-sunshine-main"]:
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        for file in ("dev/uinput", "dev/uhid", "dev/fuse", "dev/dri/renderD128", "dev/dri/radeonsi_drv_video.so"):
            (self.root / file).touch()
        (self.root / "run/wayland-0").touch()
        self.sysctl = self.root / "ipv4"
        self.sysctl.mkdir()
        (self.sysctl / "ip_local_port_range").write_text("32768 60999\n")
        self.env = dict(os.environ, PATH=f"{self.root}/bin:{os.environ['PATH']}",
                        FIXTURE=str(self.root), TMPDIR=str(self.root))
        self.command("curl", r'''
[[ ! -e $FIXTURE/offline ]] || exit 7
case "$*" in
  *codeload.github.com*) f=main.tar.gz ;;
  *api.github.com*) f=latest.json ;;
  *AppImage*) f=payload ;;
  *) exit 99 ;;
esac
while [[ $1 != --output && $1 != -o ]]; do shift; done
cp "$FIXTURE/$f" "$2"''')
        self.command("batocera-services", 'echo "$*" >> "$FIXTURE/services.log"')
        # Never contact a developer's real Avahi daemon from these fixtures.
        self.command("avahi-browse", "exit 1")
        self.command("ip", '''echo '2: eth0: <BROADCAST,UP,LOWER_UP> mtu 1500 state UP
    inet 192.168.10.42/24 brd 192.168.10.255 scope global dynamic eth0' ''')
        self.command("vainfo", 'echo "VAProfileH264High : VAEntrypointEncSlice"')
        self.command("pgrep", '[[ "$1" != -o ]]')
        self.command("wlr-randr", '''echo 'SUNSHINE "Headless output 2"
  Enabled: yes
  Modes:
    1920x1080 px, 60.000000 Hz (current)' ''')
        for cmd in ("sleep", "wtype", "labwc", "modprobe"):
            self.command(cmd, "exit 0")
        (self.home / ".config/labwc/rc.xml").write_text(
            '<labwc_config><keyboard>'
            '<keybind key="C-A-F11"><action name="VirtualOutputAdd" output_name="SUNSHINE"/></keybind>'
            '<keybind key="C-A-F12"><action name="VirtualOutputRemove" output_name="SUNSHINE"/></keybind>'
            '</keyboard></labwc_config>')
        (self.src / "tools").mkdir()
        for name in ("manager.py", "install.sh", "assets.py", "worker.sh", "sunshine.conf.example", "SUNSHINE",
                     "tools/headless_x11.py", "tools/drm_outputs.py", "tools/fallback_edid.py", "tools/local_pads.py",
                     "tools/x11_screenshot.py", "tools/ports.py", "tools/mdns.py"):
            script = (ROOT / name).read_text().replace("/userdata/system", str(self.home))
            script = script.replace('"/run', f'"{self.root}/run').replace('"/dev', f'"{self.root}/dev')
            script = script.replace("/usr/lib64/dri", str(self.root / "dev/dri"))
            script = script.replace("/proc/sys/net/ipv4", str(self.sysctl))
            script = script.replace("/sys/", str(self.root / "sys") + "/")
            script = script.replace("/var/lib/.Xauthority", str(self.root / "Xauthority"))
            script = script.replace("/usr/bin/batocera-screenshot", str(self.root / "bin/batocera-screenshot"))
            script = script.replace("os.geteuid() != 0", "False").replace("EUID == 0", "1 == 1")
            script = script.replace(".is_socket()", ".is_file()").replace("[[ -S ", "[[ -f ")
            script = script.replace("os.uname().nodename", '"BATO-SALON"')
            script = script.replace("OUTPUT = Path(os.devnull)", f"OUTPUT = Path({str(self.log)!r})")
            if not self.real_app:
                script = script.replace('os.execv(SRC / APP, argv)',
                                        'Path(os.environ["FIXTURE"], "active-config").write_text(str(argv[1]))\n'
                                        '    Path(os.environ["FIXTURE"], "app-args").write_text(json.dumps(argv[2:]))\n'
                                        '    os.execl("/bin/sleep", "sleep", "120")')
            (self.src / name).write_text(script)
        self.snapshot()
        self.release("v2026.914.233613")
        self.addCleanup(self.cleanup_service)

    def cleanup_service(self):
        if self.service.is_file() and "manager.py" in self.service.read_text():
            self.run_cmd(self.service, "stop")

    def snapshot(self):
        with tarfile.open(self.root / "main.tar.gz", "w:gz") as archive:
            archive.add(self.src, arcname=self.src.name)

    def command(self, name, script):
        p = self.root / "bin" / name
        p.write_text("#!/bin/bash\nset -eu\n" + script + "\n")
        p.chmod(0o755)

    def release(self, tag, executable="/bin/true", bad=False):
        name = f"Sunshine_{tag[1:]}_x86_64.AppImage"
        payload = Path(executable).read_bytes() + tag.encode()
        (self.root / "payload").write_bytes(payload)
        digest = "0" * 64 if bad else hashlib.sha256(payload).hexdigest()
        asset = dict(name=name, state="uploaded", size=len(payload), digest="sha256:" + digest,
                     browser_download_url=f"https://github.com/SunshineStream/Sunshine/releases/download/{tag}/{name}")
        info = dict(tag_name=tag, draft=False, prerelease=False, assets=[asset])
        (self.root / "latest.json").write_text(json.dumps(info))

    def run_cmd(self, *args, fail=False):
        result = sp.run(["bash", *args], env=self.env, stdout=sp.PIPE, stderr=sp.STDOUT,
                        text=True, timeout=16)
        self.assertEqual(result.returncode == 0, not fail, result.stdout)
        return result.stdout

    def wait_launch(self, count):
        for _ in range(120):
            if self.log.exists() and self.log.read_text().count("Launching Sunshine") >= count:
                return
            time.sleep(.05)
        self.fail(self.log.read_text())

    def xorg(self):
        for tool in ("wlr-randr", "wtype", "labwc"):
            (self.root / "bin" / tool).unlink()
        (self.root / "run/wayland-0").unlink()
        shutil.rmtree(self.root / "dev/dri")
        (self.root / "Xauthority").touch()
        self.env.update(DISPLAY="localhost:10.0", WAYLAND_DISPLAY="wayland-0",
                        XAUTHORITY="/unused/ssh-auth")
        self.command("pgrep", r'''
case "$*" in
    "-x Xorg|X") exit 0 ;;
    "-o -f "*) echo 99999999 ;;
    *) exit 1 ;;
esac''')
        self.command("getLocalXDisplay", "echo :2")
        self.command("xrandr", r'''
[[ "$*" == "--query" && $DISPLAY == :2 && $XAUTHORITY == "$FIXTURE/Xauthority" ]]
[[ -z ${WAYLAND_DISPLAY+x} && $XDG_SESSION_TYPE == x11 ]]
echo "HDMI-1 connected primary 1920x1080+0+0"''')

    def test_xorg_install_update_restart(self):
        self.xorg()
        wayland = self.base / "sunshine.conf"
        wayland.write_bytes(b"capture = wlr\noutput_name = SUNSHINE\n")
        rc = self.home / ".config/labwc/rc.xml"
        rc.write_bytes(b"unchanged")
        self.assertIn("Xorg accessible sur :2", self.run_cmd(self.src / "install.sh"))
        self.wait_launch(1)
        config = self.base / "sunshine-x11.conf"
        self.assertIn("capture = x11", config.read_text())
        self.assertNotIn("output_name", config.read_text())
        self.assertNotIn("encoder", config.read_text())
        self.assertIn("Capture x11", self.run_cmd(self.service, "status"))
        self.assertFalse((self.current / "bin").exists())
        config.write_bytes(b"capture = x11\nlocale = en\n")
        self.run_cmd(self.service, "update")
        self.release("v2026.915.3")
        (self.base / "last-check").unlink()
        self.run_cmd(self.service, "restart")
        self.wait_launch(2)
        self.assertIn("v2026.915.3", self.run_cmd(self.service, "status"))
        self.assertEqual(config.read_bytes(), b"capture = x11\nlocale = en\n")
        self.assertEqual((self.root / "active-config").read_text().strip(), str(config))
        self.assertEqual(rc.read_bytes(), b"unchanged")
        self.assertEqual(wayland.read_bytes(), b"capture = wlr\noutput_name = SUNSHINE\n")

    def test_xorg_prefers_es_environment(self):
        self.xorg()
        process = sp.Popen(["/bin/sleep", "60"], env=dict(self.env, DISPLAY=":7.0", XAUTHORITY="/es/auth"))
        self.addCleanup(process.wait)
        self.addCleanup(process.terminate)
        self.command("pgrep", f'[[ "$*" != "-x labwc" ]] || exit 1\necho {process.pid}')
        self.command("xrandr", '[[ $DISPLAY == :7.0 && $XAUTHORITY == /es/auth && -z ${WAYLAND_DISPLAY+x} ]]')
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        self.assertIn("Xorg, DISPLAY=:7.0", self.log.read_text())

    def test_xorg_rejects_inaccessible_server_and_xwayland(self):
        self.xorg()
        self.command("xrandr", "echo 'Cannot open display' >&2\nexit 1")
        self.assertIn("Cannot open display", self.run_cmd(self.src / "install.sh", fail=True))
        self.command("pgrep", '[[ "$*" == "-x Xwayland" ]]')
        self.assertIn("Aucune session", self.run_cmd(self.src / "install.sh", fail=True))
        self.assertFalse(self.service.exists())
        self.assertFalse(self.current.exists())

    def xorg_no_monitor(self):
        self.xorg()
        self.command("xrandr", r'''
[[ $DISPLAY == :2 && $XAUTHORITY == "$FIXTURE/Xauthority" ]]
echo "$*" >> "$FIXTURE/xrandr.log"
case "$*" in
    --query)
        size="320 x 200"
        if [[ -f $FIXTURE/full-hd ]]; then size="1920 x 1080"; fi
        echo "Screen 0: minimum 320 x 200, current $size, maximum 16384 x 16384"
        echo "HDMI-1 disconnected (normal left inverted right x axis y axis)"
        echo "DP-1 disconnected (normal left inverted right x axis y axis)" ;;
    "--fb 1920x1080")
        [[ ! -f $FIXTURE/refuse-resize ]] || exit 1
        touch "$FIXTURE/full-hd" ;;
    *) exit 99 ;;
esac''')
        return self.root / "xrandr.log"

    def test_xorg_headless_resizes_once_then_verifies(self):
        calls = self.xorg_no_monitor()
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        actions = calls.read_text().splitlines()
        self.assertEqual(actions.count("--fb 1920x1080"), 1)
        resize = actions.index("--fb 1920x1080")
        self.assertGreaterEqual(actions[:resize].count("--query"), 2)
        self.assertIn("--query", actions[resize + 1:])
        self.run_cmd(self.service, "restart")
        self.wait_launch(2)
        self.assertEqual(calls.read_text().splitlines().count("--fb 1920x1080"), 1)

    def test_xorg_headless_resize_failure_still_starts(self):
        calls = self.xorg_no_monitor()
        (self.root / "refuse-resize").touch()
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        self.assertIn("--fb 1920x1080", calls.read_text().splitlines())
        self.assertFalse((self.root / "full-hd").exists())
        self.assertNotIn("PID inactif", self.run_cmd(self.service, "status"))

    def test_xorg_headless_opt_out_and_check_leave_size_alone(self):
        calls = self.xorg_no_monitor()
        marker = self.base / "x11-headless.off"
        marker.touch()
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        marker.unlink()
        self.run_cmd(self.service, "check")
        self.assertEqual(set(calls.read_text().splitlines()), {"--query"})

    def test_existing_xorg_custom_port_and_dhcp_change(self):
        self.xorg()
        config = self.base / "sunshine-x11.conf"
        original = (b"capture = x11\nport = 48989\n"
                    b"csrf_allowed_origins = https://proxy.local:444, https://bato-salon:48990\n")
        config.write_bytes(original)
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        status = self.run_cmd(self.service, "status")
        self.assertIn("https://192.168.10.42:48990/pin", status)
        self.assertIn("https://bato-salon:48990/pin", status)
        self.assertNotIn("proxy.local", status)
        self.command("ip", '''echo '3: wlan0: <BROADCAST,UP,LOWER_UP> mtu 1500 state UP
    inet 10.1.2.3/24 scope global dynamic wlan0' ''')
        self.run_cmd(self.service, "restart")
        self.wait_launch(2)
        self.assertIn("https://10.1.2.3:48990/pin", self.run_cmd(self.service, "status"))
        self.assertEqual(json.loads((self.root / "app-args").read_text()), [
            "csrf_allowed_origins=https://proxy.local:444,https://bato-salon:48990,"
            "https://10.1.2.3:48990,https://bato-salon.local:48990",
            f"log_path={self.root}/run/batocera-sunshine/sunshine.log"])
        self.assertEqual(config.read_bytes(), original)
        (self.base / "lan-origins.off").touch()
        self.run_cmd(self.service, "restart")
        self.wait_launch(3)
        self.assertNotIn("/pin", self.run_cmd(self.service, "status"))
        self.assertEqual(json.loads((self.root / "app-args").read_text()),
                         [f"log_path={self.root}/run/batocera-sunshine/sunshine.log"])

    def test_xorg_update_then_repair_legacy_tile(self):
        self.xorg()
        apps = self.home / ".config/sunshine/apps.json"
        apps.parent.mkdir()
        state = apps.with_name("sunshine_state.json")
        state.write_bytes(b"fixture")
        legacy = "xrandr --output HDMI-1 --mode 1920x1080"
        pair = {"do": legacy, "undo": legacy}
        icon = self.home / "pro/sunshine/extras/batocera.png"
        other = {"name": "Autre", "prep-cmd": [pair]}
        tile = {"name": "BATOCERA", "image-path": str(icon), "prep-cmd": [pair]}
        data = {"env": {"TEST": "abc"}, "apps": [tile, other]}
        original = json.dumps(data).replace("/", r"\/").encode()
        apps.write_bytes(original)
        apps.chmod(0o600)
        manager = self.src / "manager.py"
        latest = manager.read_text()
        old = latest.replace("repair_batocera(legacy_only=True)", "pass")
        manager.write_text(re.sub(r'^VERSION = ".+"$', 'VERSION = "4.1.1"', old, flags=re.M))
        self.snapshot()
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        self.assertEqual(apps.read_bytes(), original)
        manager.write_text(latest)
        self.snapshot()
        self.run_cmd(self.service, "update")
        self.wait_launch(2)
        self.assertIn("réparée", self.log.read_text())
        data["apps"][0] = {"name": "BATOCERA"}
        self.assertEqual(json.loads(apps.read_bytes()), data)
        self.assertEqual(apps.stat().st_mode & 0o777, 0o600)
        backups = self.base / "app-backups"
        backup, = backups.iterdir()
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(state.read_bytes(), b"fixture")
        self.assertIn("inchangée", self.run_cmd(self.service, "repair-batocera"))
        self.assertEqual(list(backups.iterdir()), [backup])
        self.assertIn("Capture x11", self.run_cmd(self.service, "status"))
        self.assertNotIn("PID inactif", self.run_cmd(self.service, "status"))

    def test_repair_preserves_custom_commands_and_icon(self):
        self.xorg()
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        self.run_cmd(self.service, "stop")
        apps = self.home / ".config/sunshine/apps.json"
        apps.parent.mkdir()
        icon = self.home / "pro/sunshine/extras/batocera.png"
        icon.parent.mkdir(parents=True)
        icon.touch()
        legacy = "xrandr --output HDMI-1 --mode 1920x1080"
        custom = {"do": legacy, "undo": "xrandr --output HDMI-1 --mode 3840x2160"}
        tile = {"name": "BATOCERA", "image-path": str(icon), "prep-cmd": [custom]}
        data = {"env": {}, "apps": [tile]}
        apps.write_text(json.dumps(data))
        self.assertIn("inchangée", self.run_cmd(self.service, "repair-batocera"))
        tile["prep-cmd"].append({"do": legacy, "undo": legacy, "elevated": False})
        apps.write_text(json.dumps(data))
        self.run_cmd(self.service, "repair-batocera")
        tile["prep-cmd"].pop()
        self.assertEqual(json.loads(apps.read_bytes()), data)
        self.assertIn("PID inactif", self.run_cmd(self.service, "status"))

    def test_repair_refuses_ambiguous_profiles(self):
        self.xorg()
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        apps = self.home / ".config/sunshine/apps.json"
        apps.parent.mkdir()
        for contents in ('{', '{"apps": []}', '{"env":{},"apps":[{}]}',
                         '{"env":{},"apps":[{"name":"BATOCERA"},{"name":"BATOCERA"}]}'):
            apps.write_text(contents)
            self.run_cmd(self.service, "repair-batocera", fail=True)
            self.assertEqual(apps.read_text(), contents)
        (self.base / "sunshine-x11.conf").write_text("file_apps = custom.json\n")
        self.assertIn("personnalisée", self.run_cmd(self.service, "repair-batocera", fail=True))
        self.assertFalse((self.base / "app-backups").exists())
        self.assertEqual(self.log.read_text().count("Launching Sunshine"), 1)

    def test_install_update_and_rollback(self):
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        self.assertIn("enable SUNSHINE", (self.root / "services.log").read_text())
        self.assertIn("Auto on", self.run_cmd(self.service, "status"))
        self.assertIn("https://bato-salon.local:47990/pin", self.run_cmd(self.service, "status"))
        self.assertEqual((self.base / "sunshine.conf").read_bytes(),
                         (ROOT / "sunshine.conf.example").read_bytes())
        first = self.current.resolve()
        self.run_cmd(self.service, "update")
        self.assertEqual(first, self.current.resolve())
        self.release("v2026.915.1", bad=True)
        self.assertIn("SHA-256", self.run_cmd(self.service, "update", fail=True))
        self.release("v2026.915.1", "/bin/false")
        self.assertIn("--version", self.run_cmd(self.service, "update", fail=True))
        self.assertEqual(first, self.current.resolve())
        self.assertEqual(1, self.log.read_text().count("Launching Sunshine"))
        self.release("v2026.915.1")
        self.run_cmd(self.service, "check")
        self.assertEqual(first, self.current.resolve())
        self.run_cmd(self.service, "update")
        self.wait_launch(2)
        self.assertIn("v2026.915.1", self.run_cmd(self.service, "status"))
        self.run_cmd(self.service, "rollback")
        self.wait_launch(3)
        self.assertEqual(first, self.current.resolve())
        self.assertIn("Auto off", self.run_cmd(self.service, "status"))
        self.run_cmd(self.service, "uninstall")
        self.assertFalse(self.service.exists())
        self.assertTrue((first / APP).exists())

    def test_migration_and_automatic_update(self):
        conf = self.base / "sunshine.conf"
        state = self.home / ".config/sunshine/sunshine_state.json"
        state.parent.mkdir()
        state.write_bytes(b"fixture")
        conf.write_bytes(b"custom")
        self.service.write_text("#!/bin/bash\n# old launcher")
        (self.base / "sunshine-service.pid").write_text(str(os.getpid()))
        shutil.copyfile(self.root / "payload", self.base / APP)
        (self.root / "payload").unlink()  # verified v3 binary must be reused
        self.run_cmd(self.src / "install.sh", "--no-auto")
        self.wait_launch(1)
        self.assertEqual(len(list((self.base / "service-backups").iterdir())), 1)
        self.assertEqual(list(self.service.parent.iterdir()), [self.service])
        self.assertFalse((self.base / "sunshine-service.pid").exists())
        self.release("v2026.916.2")
        manager = self.src / "manager.py"
        manager.write_text(re.sub(r'^VERSION = ".+"$', 'VERSION = "99.0.1"', manager.read_text(), flags=re.M))
        self.snapshot()
        (self.base / "last-check").unlink()
        self.run_cmd(self.service, "restart")
        self.wait_launch(2)
        self.assertFalse((self.base / "last-check").exists())
        self.run_cmd(self.service, "auto", "on")
        self.run_cmd(self.service, "restart")
        self.wait_launch(3)
        self.assertIn("99.0.1 | Sunshine v2026.916.2", self.run_cmd(self.service, "status"))
        (self.root / "offline").touch()
        self.run_cmd(self.service, "restart")
        self.wait_launch(4)
        self.assertNotIn("Contrôle impossible", self.log.read_text())
        (self.base / "last-check").unlink()
        self.run_cmd(self.service, "restart")
        self.wait_launch(5)
        self.assertIn("Contrôle impossible", self.log.read_text())
        self.assertEqual(conf.read_bytes(), b"custom")
        self.assertEqual(state.read_bytes(), b"fixture")
        self.assertIn("v2026.916.2", self.run_cmd(self.service, "status"))

    def test_unsupported_host_and_local_install(self):
        (self.root / "dev/uinput").unlink()
        self.assertIn("uinput", self.run_cmd(self.src / "install.sh", fail=True))
        self.assertFalse(self.current.exists())
        self.assertFalse(self.service.exists())
        (self.root / "dev/uinput").touch()
        (self.root / "offline").touch()
        self.run_cmd(self.src / "install.sh", "--local", "--no-auto", self.root / "payload")
        self.wait_launch(1)
        self.assertIn("Sunshine local | Auto off", self.run_cmd(self.service, "status"))

    def test_enable_failure_restores_legacy_service(self):
        self.command("batocera-services", 'echo "$*" >> "$FIXTURE/services.log"\n[[ "$1" != enable ]]')
        legacy = b"#!/bin/bash\n# original service\n"
        self.service.write_bytes(legacy)
        self.run_cmd(self.src / "install.sh", fail=True)
        self.assertEqual(self.service.read_bytes(), legacy)
        self.assertFalse(self.current.exists())
        self.assertIn("start SUNSHINE", (self.root / "services.log").read_text())

    def test_bad_snapshot_and_missing_driver(self):
        (self.src / "worker.sh").unlink()
        self.snapshot()
        self.run_cmd(self.src / "install.sh", fail=True)
        self.assertFalse(self.service.exists())
        (self.root / "dev/dri/renderD128").unlink()
        self.assertIn("DRM", self.run_cmd(self.src / "install.sh", "--local", fail=True))
        self.assertFalse(self.service.exists())
