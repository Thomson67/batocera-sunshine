"""Use the real Linux loader with an offline Xorg installation fixture."""
import hashlib
import io
from pathlib import Path
import platform
import shutil
import subprocess as sp
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

import assets
import manager
import test_install
from test_assets import ar_member


class ProbeTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.app = self.root / "sunshine.AppImage"
        shutil.copyfile("/bin/true", self.app)

    def missing(self, name):
        msg = (f"/tmp/.mount_sunshiHGhdMc/usr/bin/sunshine: error while loading shared libraries: "
               f"{name}: cannot open shared object file: No such file or directory\n")
        return sp.CompletedProcess([], 127, stdout=msg.encode())

    def test_xorg_missing_wayland_then_ffi(self):
        names = ["libwayland-client.so.0", "libffi.so.8"]
        probes = [self.missing(name) for name in names] + [sp.CompletedProcess([], 0)]

        def add_library(directory, old, name):
            (directory / "lib").mkdir(exist_ok=True)
            return "a" * 64

        with patch.object(manager.sp, "run", side_effect=probes) as run, \
             patch.object(assets, "install_library", side_effect=add_library):
            result = manager.validate_app(self.app, self.root, {"LD_LIBRARY_PATH": "/existing"})
        self.assertEqual(list(result), names)
        self.assertEqual(run.call_args.kwargs["env"]["LD_LIBRARY_PATH"], f"{self.root}/lib:/existing")
        self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")

    def test_no_download_for_unknown_dependency(self):
        with patch.object(manager.sp, "run", return_value=self.missing("libunknown.so.2")), \
             patch.object(assets, "fetch") as fetch:
            with self.assertRaisesRegex(RuntimeError, "non prise en charge"):
                manager.validate_app(self.app, self.root, {})
            fetch.assert_not_called()

    def test_no_endless_retry(self):
        with patch.object(manager.sp, "run", return_value=self.missing("libwayland-client.so.0")), \
             patch.object(assets, "install_library") as install:
            with self.assertRaisesRegex(RuntimeError, "copie privée"):
                manager.validate_app(self.app, self.root, {})
            install.assert_called_once()


@unittest.skipUnless(platform.system() == "Linux" and platform.machine() == "x86_64" and shutil.which("cc"),
                     "requires Linux x86_64 and cc")
class PrivateRuntimeTest(unittest.TestCase):
    def test_missing_library_resolved_for_probe_and_service(self):
        fixture = test_install.InstallTest()
        fixture.real_app = True
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.xorg()
        root = fixture.root
        soname = "libfixture.so.0"
        sp.run(["cc", "-shared", "-fPIC", f"-Wl,-soname,{soname}", "-o", soname, "-x", "c", "-"],
               cwd=root, input="int fixture(void) { return 42; }", text=True, check=True)
        app = root / "probe"
        sp.run(["cc", "-o", app, "-x", "c", "-", "-L.", f"-l:{soname}"],
               cwd=root, text=True, check=True, input=r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
extern int fixture(void);
int main(int argc, char **argv) {
    if (argc < 2 || fixture() != 42 || chdir(getenv("FIXTURE"))) return 1;
    if (strcmp(argv[1], "--version") == 0) {
        if (argc != 2) return 1;
    } else if (argc != 4 || strncmp(argv[3], "log_path=", 9) || strcmp(argv[2], "csrf_allowed_origins=https://192.168.10.42:47990,"
                                  "https://bato-salon:47990,https://bato-salon.local:47990")) return 1;
    FILE *f = fopen("calls", "a");
    if (!f) return 1;
    fprintf(f, "%s\n", argv[1]);
    fclose(f);
    if (strcmp(argv[1], "--version")) sleep(60);
    return 0;
}
""")
        # Debian's SONAME is typically a symlink to a regular, versioned library.
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:xz") as tar:
            path = "./usr/lib/x86_64-linux-gnu/" + soname
            alias = tarfile.TarInfo(path)
            alias.type, alias.linkname = tarfile.SYMTYPE, soname + ".1.2"
            tar.addfile(alias)
            tar.add(root / soname, arcname=path + ".1.2")
        deb = b"!<arch>\n" + ar_member("debian-binary", b"2.0\n") + ar_member("data.tar.xz", data.getvalue())
        (root / "example.deb").write_bytes(deb)
        (root / soname).unlink()
        missing = sp.run([app, "--version"], env=fixture.env, capture_output=True, timeout=5)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(soname.encode(), missing.stderr)

        digest = hashlib.sha256(deb).hexdigest()
        with (fixture.src / "assets.py").open("a") as source:
            source.write(f"\n_LIBRARIES[{soname!r}] = ('w/wayland/example.deb', '{digest}')\n")
        curl = root / "bin/curl"
        match = "  */pool/main/w/wayland/example.deb*) f=example.deb ;;"
        curl.write_text(curl.read_text().replace("  *) exit 99", match + "\n  *) exit 99"))
        fixture.snapshot()
        fixture.release("v2026.914.233613", app)
        fixture.run_cmd(fixture.src / "install.sh")
        installed = fixture.current / "lib" / soname
        self.assertTrue(installed.is_file() and not installed.is_symlink())
        config = str(fixture.base / "sunshine-x11.conf")
        calls = root / "calls"
        for count in (1, 2, 3):
            if count == 2:
                # Repair from the verified cache even when the package URL is unavailable.
                (root / "example.deb").unlink()
                installed.unlink()
                fixture.run_cmd(fixture.service, "update")
                self.assertTrue(installed.is_file())
            if count == 3:
                (root / "offline").touch()
                fixture.run_cmd(fixture.service, "restart")
            for _ in range(120):
                if calls.exists() and calls.read_text().splitlines().count(config) == count:
                    break
                time.sleep(.05)
            else:
                self.fail(fixture.log.read_text())
        self.assertIn("--version", calls.read_text().splitlines())
