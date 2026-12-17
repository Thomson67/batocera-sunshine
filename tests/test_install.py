"""Offline end-to-end simulation in a disposable, unprivileged Batocera tree."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tarfile
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = "sunshine.AppImage"


class InstallTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.home = self.root / "system"
        self.base = self.home / "sunshine-test"
        self.service = self.home / "services/SUNSHINE"
        self.log = self.base / "sunshine-service.log"
        self.current = self.base / "current"
        self.src = self.root / "batocera-sunshine-main"
        for folder in ["run", "dev/dri", "bin", "system/.config/labwc", "system/services",
                       "system/sunshine-test", "batocera-sunshine-main"]:
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        for file in ("dev/uinput", "dev/uhid", "dev/fuse", "dev/dri/renderD128", "dev/dri/radeonsi_drv_video.so"):
            (self.root / file).touch()
        (self.root / "run/wayland-0").touch()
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
        for name in ("manager.py", "install.sh", "assets.py", "worker.sh", "sunshine.conf.example", "SUNSHINE"):
            script = (ROOT / name).read_text().replace("/userdata/system", str(self.home))
            script = script.replace('"/run', f'"{self.root}/run').replace('"/dev', f'"{self.root}/dev')
            script = script.replace("/usr/lib64/dri", str(self.root / "dev/dri"))
            script = script.replace("os.geteuid() != 0", "False").replace("EUID == 0", "1 == 1")
            script = script.replace(".is_socket()", ".is_file()").replace("[[ -S ", "[[ -f ")
            script = script.replace('exec "$APP" "$CONF"', 'exec /bin/sleep 120')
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

    def test_install_update_and_rollback(self):
        self.run_cmd(self.src / "install.sh")
        self.wait_launch(1)
        self.assertIn("enable SUNSHINE", (self.root / "services.log").read_text())
        self.assertIn("Auto on", self.run_cmd(self.service, "status"))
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
        manager.write_text(manager.read_text().replace('VERSION = "4.0.0"', 'VERSION = "4.0.1"'))
        self.snapshot()
        (self.base / "last-check").unlink()
        self.run_cmd(self.service, "restart")
        self.wait_launch(2)
        self.assertFalse((self.base / "last-check").exists())
        self.run_cmd(self.service, "auto", "on")
        self.run_cmd(self.service, "restart")
        self.wait_launch(3)
        self.assertIn("4.0.1 | Sunshine v2026.916.2", self.run_cmd(self.service, "status"))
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
