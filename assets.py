"""Téléchargements et outils Wayland privés pour Batocera x86_64."""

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
_DEBIAN = "https://deb.debian.org/debian/pool/main/w"
_PACKAGES = {
    "wtype": ("0.4-3", "242f187a2da3a910fcbf28d4f13d4f6905b1eb2c3c666597dd1e45c4d3258c32"),
    "wlr-randr": ("0.4.1-1", "fd6a462fca32c9555f11b40eaeba61c7c31ed7b56d0cbd5bb3db06f92d0ec4fb"),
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


def _extract(package, name):
    """Lire seulement usr/bin/<nom> dans le membre data.tar du paquet ar vérifié."""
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
            data = subprocess.run(["xz", "-dc"], input=data, stdout=subprocess.PIPE,
                                  check=True, timeout=15).stdout
        else:
            data = lzma.decompress(data)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        for entry in archive:
            if entry.name.removeprefix("./") == f"usr/bin/{name}" and entry.isfile():
                return archive.extractfile(entry).read()
    raise ValueError(f"Binaire {name} absent du paquet Debian")


def tools(directory, old):
    """Privilégier les commandes natives. Garder les paquets vérifiables hors ligne."""
    target = directory / "bin"
    for name, (version, digest) in _PACKAGES.items():
        found = shutil.which(name)
        if found and (not old or Path(found).resolve() != (old / "bin" / name).resolve()):
            continue
        target.mkdir(exist_ok=True)
        package = target / f".{name}.deb"
        cached = old / "bin" / package.name if old else None
        if not package.exists() and cached and cached.is_file():
            shutil.copyfile(cached, package)
        if package.exists() and sha(package) != digest:
            package.unlink()
        if not package.exists():
            fetch(f"{_DEBIAN}/{name}/{name}_{version}_amd64.deb", package, sha256=digest)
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
