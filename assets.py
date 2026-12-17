"""Téléchargements, utilitaires et bibliothèques privés pour Batocera x86_64."""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path


# GitHub repository ID of SunshineStream/Sunshine (formerly LizardByte/Sunshine).
_RELEASE = "https://api.github.com/repositories/438803890/releases/latest"
_DEBIAN = "https://deb.debian.org/debian/pool/main"
_PACKAGES = {
    "wtype": ("0.4-3", "242f187a2da3a910fcbf28d4f13d4f6905b1eb2c3c666597dd1e45c4d3258c32"),
    "wlr-randr": ("0.4.1-1", "fd6a462fca32c9555f11b40eaeba61c7c31ed7b56d0cbd5bb3db06f92d0ec4fb"),
}
# Debian 13 amd64, verified against packages.debian.org/trixie/amd64/<package>/download.
# Only a missing SONAME from this table can trigger a download. Never install a
# compositor, execute package scripts, replace system libraries or fetch arbitrary names.
_LIBRARIES = {
    "libwayland-client.so.0": ("w/wayland/libwayland-client0_1.23.1-3_amd64.deb",
                               "d1607e1db1a7c5378a2e5c6ae7b20f64dc6acf134f953d84a7f5204b74339f33"),
    "libwayland-server.so.0": ("w/wayland/libwayland-server0_1.23.1-3_amd64.deb",
                               "2967212bd582e0dffca443fdc44f4c660e7368d41f7ee3a7f6314e0c3abfe9ea"),
    "libwayland-cursor.so.0": ("w/wayland/libwayland-cursor0_1.23.1-3_amd64.deb",
                               "26fccae2b1228744de0cad6c688550b8d13cd4e8d4ccf0cfdae015634ece673f"),
    "libwayland-egl.so.1": ("w/wayland/libwayland-egl1_1.23.1-3_amd64.deb",
                            "7c5c3429028b39b9432792db08cb218c43891df439ebc648b83ebee676a80ec5"),
    "libffi.so.8": ("libf/libffi/libffi8_3.4.8-2_amd64.deb",
                    "0ebdc340de33333639c3c63874cd4b15ac2e83dfa1ef3053b7eefaf4919f4f68"),
    "libva-wayland.so.2": ("libv/libva/libva-wayland2_2.22.0-3_amd64.deb",
                           "0ed2b236615b7dabee911e66152b3fb61572e6305811a9646cb4ef9828e3b78e"),
    "libxkbcommon.so.0": ("libx/libxkbcommon/libxkbcommon0_1.7.0-2_amd64.deb",
                          "f75ee544f55acc6a271debfab3ea4ae0458afc89d81cfe1a71137e07d4895b86"),
    "libnuma.so.1": ("n/numactl/libnuma1_2.0.19-1_amd64.deb",
                     "e578583f73f8208564e5035b18aa729c441fc7ecb389c666923552e123f4d655"),
}


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(url, dest, *, sha256=None, size=None):
    """Écrire un nouveau fichier privé. Les redirections doivent rester en HTTPS."""
    if not url.startswith("https://"):
        raise ValueError("Téléchargement HTTPS requis")
    limit, retries = (15, 0) if size is None else (120, 1)
    dest.touch(mode=0o600, exist_ok=False)
    try:
        subprocess.run([
            "curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
            "--globoff", "--retry", str(retries), "--connect-timeout", "5",
            "--max-time", str(limit), "--max-filesize", str(size or 4 * 1024 * 1024),
            "--output", dest, "--url", url,
        ], check=True, timeout=limit * (retries + 1) + 5)
        if size is not None and dest.stat().st_size != size:
            raise ValueError(f"Taille incorrecte pour {dest.name}")
        if sha256 is not None and sha(dest) != sha256:
            raise ValueError(f"SHA-256 incorrect pour {dest.name}")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"Échec du téléchargement de {url} ({exc})") from exc


def latest(tmp):
    """Ne retenir que l'AppImage officielle x86_64 de la dernière version stable."""
    if os.uname().machine != "x86_64":
        raise ValueError("Sunshine pour Batocera requiert x86_64")
    info = tmp / "sunshine-release.json"
    fetch(_RELEASE, info)
    try:
        release = json.loads(info.read_bytes())
    finally:
        info.unlink()
    if not isinstance(release, dict) or any(
        release.get(flag) is not False for flag in ("draft", "prerelease")
    ):
        raise ValueError("Version stable de Sunshine introuvable")
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Version Sunshine inattendue")
    name = f"Sunshine_{tag[1:]}_x86_64.AppImage"
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Liste des fichiers Sunshine absente")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == name]
    if len(matches) != 1 or matches[0].get("state") != "uploaded":
        raise ValueError(f"AppImage x86_64 absente ou ambiguë pour {tag}")
    asset = matches[0]
    url, size = asset.get("browser_download_url"), asset.get("size")
    urls = [f"https://github.com/{org}/Sunshine/releases/download/{tag}/{name}"
            for org in ("SunshineStream", "LizardByte")]
    digest = re.fullmatch(r"sha256:([a-f0-9]{64})", str(asset.get("digest")))
    if url not in urls or type(size) is not int or not 0 < size <= 512 * 1024 * 1024 or not digest:
        raise ValueError(f"URL, taille ou empreinte SHA-256 invalide pour {name}")
    return {"tag": tag, "sha256": digest[1], "size": size, "url": url}


def _extract(package, name, *, library=False):
    """Lire uniquement le fichier ordinaire attendu dans le paquet ar vérifié."""
    if library:
        # Skip the SONAME symlink and read its versioned file, e.g. .so.0.23.1.
        match = re.compile(r"usr/lib/x86_64-linux-gnu/" + re.escape(name) + r"(?:\.[0-9]+)*")
    else:
        match = re.compile(r"usr/bin/" + re.escape(name))
    with package.open("rb") as deb:
        if deb.read(8) != b"!<arch>\n":
            raise ValueError(f"Paquet Debian invalide pour {name}")
        while header := deb.read(60):
            if header[58:] != b"`\n":
                raise ValueError(f"En-tête ar invalide pour {name}")
            length = int(header[48:58])
            member = header[:16].rstrip(b" /")
            if member in (b"data.tar.xz", b"data.tar.gz", b"data.tar"):
                data = deb.read(length)
                break
            deb.seek(length + length % 2, 1)
        else:
            raise ValueError(f"Archive data.tar absente pour {name}")
    if member == b"data.tar.xz":
        try:
            import lzma
        except ImportError:
            # Some Buildroot images ship BusyBox's xzcat without Python's lzma.
            for command in (["xz", "-dc"], ["xzcat"], ["unxz", "-c"], ["busybox", "xzcat"]):
                try:
                    data = subprocess.run(command, input=data, stdout=subprocess.PIPE,
                                          check=True, timeout=15).stdout
                    break
                except FileNotFoundError:
                    continue
            else:
                raise RuntimeError("Décompression XZ indisponible sur cette image Batocera.")
        else:
            try:
                data = lzma.decompress(data)
            except lzma.LZMAError as exc:
                raise ValueError(f"Décompression XZ impossible pour {name}") from exc
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        for entry in archive:
            if entry.isfile() and match.fullmatch(entry.name.removeprefix("./")):
                return archive.extractfile(entry).read()
    raise ValueError(f"Binaire {name} absent du paquet Debian")


def _package(directory, old, relative, url_path, digest):
    package = directory / relative
    package.parent.mkdir(exist_ok=True)
    if old and (old / relative).is_file():
        shutil.copyfile(old / relative, package)
    if package.exists() and sha(package) != digest:
        package.unlink()
    if not package.exists():
        fetch(f"{_DEBIAN}/{url_path}", package, sha256=digest)
    return package


def install_library(directory, old, name):
    """Copy one verified shared object into the candidate release only."""
    url_path, digest = _LIBRARIES[name]
    package = _package(directory, old, f"packages/{name}.deb", url_path, digest)
    try:
        data = _extract(package, name, library=True)
    except (OSError, EOFError, subprocess.SubprocessError, tarfile.TarError) as exc:
        raise RuntimeError(f"Extraction impossible de {name} ({exc})") from exc
    if data[:6] != b"\x7fELF\x02\x01" or data[16:20] != b"\x03\x00\x3e\x00":
        raise ValueError(f"Bibliothèque ELF x86_64 invalide : {name}")
    target = directory / "lib" / name
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(data)
    return sha(target)


def tools(directory, old):
    """Privilégier les commandes natives. Garder les paquets vérifiables hors ligne."""
    target = directory / "bin"
    for name, (version, digest) in _PACKAGES.items():
        found = shutil.which(name)
        if found and (not old or Path(found).resolve() != (old / "bin" / name).resolve()):
            continue
        package = _package(directory, old, f"bin/.{name}.deb",
                           f"w/{name}/{name}_{version}_amd64.deb", digest)
        exe = target / name
        try:
            exe.write_bytes(_extract(package, name))
            exe.chmod(0o755)
            if shutil.which("ldd"):
                result = subprocess.run(["ldd", exe], capture_output=True, timeout=10,
                                        env={**os.environ, "LC_ALL": "C"})
                output = (result.stdout + result.stderr).decode(errors="replace")
                if result.returncode or "not found" in output:
                    raise RuntimeError(f"Bibliothèques incompatibles pour {name}\n{output}")
        except (OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
            raise RuntimeError(f"Installation impossible de {name} ({exc})") from exc
