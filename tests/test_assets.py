"""Vérifications locales, sans connexion ni exécution des fichiers de test."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import assets


def ar_member(name, content):
    header = f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(content):<10}`\n"
    return header.encode() + content + b"\n" * (len(content) % 2)


def fake_deb():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for path in ("./usr/bin/other", "./usr/bin/wtype"):
            item = tarfile.TarInfo(path)
            item.size = 3
            archive.addfile(item, io.BytesIO(b"abc"))
    deb = b"!<arch>\n" + ar_member("debian-binary", b"2.0\n")
    deb += ar_member("control.tar.xz", b"odd") + ar_member("data.tar.xz", b"mock-xz")
    return deb, stream.getvalue()


class AssetsTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.tmp = Path(work.name)

    def test_fetch_rejects_corruption(self):
        def curl(args, **kwargs):
            self.assertEqual(args[args.index("--proto-redir") + 1], "=https")
            Path(args[args.index("--output") + 1]).write_bytes(b"abc")

        dest = self.tmp / "file"
        with patch.object(assets.subprocess, "run", curl):
            for options in ({"size": 4}, {"sha256": "0" * 64}):
                with self.assertRaises(RuntimeError):
                    assets.fetch("https://example.org/file", dest, **options)
                self.assertFalse(dest.exists())
            with self.assertRaises(ValueError):
                assets.fetch("http://example.org/file", dest)

    def test_stable_release(self):
        tag = "v2026.914.233613"
        name = f"Sunshine_{tag[1:]}_x86_64.AppImage"
        url = f"https://github.com/SunshineStream/Sunshine/releases/download/{tag}/{name}"
        asset = dict(name=name, state="uploaded", browser_download_url=url,
                     digest="sha256:" + "a" * 64, size=43883000)
        release = dict(draft=False, prerelease=False, tag_name=tag, assets=[asset])

        def parse(**changes):
            def download(source, dest):
                dest.write_text(json.dumps({**release, **changes}))
            with patch.object(assets, "fetch", download):
                return assets.latest(self.tmp)

        self.assertEqual(parse(), dict(tag=tag, url=url, sha256="a" * 64, size=43883000))
        old_url = url.replace("SunshineStream", "LizardByte")
        self.assertEqual(parse(assets=[dict(asset, browser_download_url=old_url)])["url"], old_url)
        for changes in (dict(draft=True), dict(prerelease=True), dict(assets=[asset, asset]),
                        dict(assets=[dict(asset, digest=None)]),
                        dict(assets=[dict(asset, name=name.replace("x86_64", "arm64"))]),
                        dict(assets=[dict(asset, browser_download_url=url + "?wrong")])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                parse(**changes)

    def test_verified_fallback_then_offline_reuse(self):
        deb, data = fake_deb()
        digest = hashlib.sha256(deb).hexdigest()

        def run(args, **kwargs):
            if args[0] == "curl":
                self.assertIn("/wtype/", args[-1])
                Path(args[args.index("--output") + 1]).write_bytes(deb)
            else:
                self.assertEqual(args, ["xz", "-dc"])
                self.assertEqual(kwargs["input"], b"mock-xz")
                return subprocess.CompletedProcess(args, 0, stdout=data)

        old, new = self.tmp / "old", self.tmp / "new"
        old.mkdir()
        new.mkdir()
        packages = {**assets._PACKAGES, "wtype": ("0.4-3", digest)}
        with (
            patch.object(assets, "_PACKAGES", packages),
            patch.dict(sys.modules, {"lzma": None}),
            patch.object(assets.shutil, "which", {"wlr-randr": "/usr/bin/wlr-randr"}.get),
            patch.object(assets.subprocess, "run", run),
        ):
            assets.tools(old, None)
            (old / "bin/wtype").write_bytes(b"corrompu")
            with patch.object(assets, "fetch", side_effect=AssertionError):
                assets.tools(new, old)
        self.assertEqual((new / "bin/wtype").read_bytes(), b"abc")
        self.assertTrue((new / "bin/wtype").stat().st_mode & 0o111)
        self.assertFalse((new / "bin/wlr-randr").exists())
        self.assertFalse((new / "bin/other").exists())
