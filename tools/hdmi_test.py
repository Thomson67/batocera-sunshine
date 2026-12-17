#!/usr/bin/env python3
"""Reversible, single-output AMD HDMI override for Batocera Xorg."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess as sp
import sys
import tempfile
import time


WORK = Path("/run/sunshine-hdmi")
STATE = WORK / "active.json"
HELPER = WORK / "hdmi_test.py"
DRM = Path("/sys/class/drm")
PORT = re.compile(r"(/sys/class/drm/(card\d+)-(HDMI-A-\d+))")
FIRMWARE = Path("/sys/module/drm/parameters/edid_firmware")
PROFILE = Path("/userdata/system/sunshine-test/hdmi-profile.json")
SOURCE = PROFILE.parent / "hdmi-source"
FORMAT = "batocera-sunshine-hdmi-v1"


def valid_edid(data):
    return (128 <= len(data) <= 512 and data[:8] == b"\x00\xff\xff\xff\xff\xff\xff\x00"
            and len(data) == 128 * (1 + data[126])
            and all(sum(data[i:i+128]) % 256 == 0 for i in range(0, len(data), 128)))


def hdmi_name(report, retained=None):
    lines = [line for line in report.splitlines() if line and not line[0].isspace()]
    if not lines or not re.match(r"Screen 0: .*current (320 x 200|1920 x 1080),", lines[0]):
        raise RuntimeError("Taille de bureau inattendue.")
    names = []
    for line in lines[1:]:
        idle = re.fullmatch(r"\S+ disconnected(?: primary)?(?: \([^)]*\))?\s*", line)
        # A switch can drop the EDID but leave the CRTC on. Only accept this
        # exact origin, mode and zero physical size on the captured connector.
        stale = (retained and "current 1920 x 1080," in lines[0] and re.fullmatch(
            re.escape(retained) + r" disconnected(?: primary)? 1920x1080\+0\+0"
            r" \(normal left inverted right x axis y axis\) 0mm x 0mm\s*", line))
        if not (idle or stale):
            raise RuntimeError(f"Sortie active ou état inattendu. {line}")
        if re.fullmatch(r"HDMI-(?:A-)?\d+", line.split()[0]):
            names.append(line.split()[0])
    if len(names) != 1:
        raise RuntimeError("Une seule sortie HDMI attendue dans Xorg.")
    return names[0]


def rates(report, name, active=False):
    selected = False
    for line in report.splitlines():
        if line and not line[0].isspace():
            selected = line.startswith(name + " connected ")
            if active:
                selected &= " 1920x1080+0+0 " in line + " "
        elif selected and line.split()[:1] == ["1920x1080"]:
            for token in line.split()[1:]:
                if re.fullmatch(r"\d+(?:\.\d+)?[+*]*", token) and (not active or "*" in token):
                    yield float(token.rstrip("+*"))


def active_1080(report, name):
    return bool(re.match(r"Screen 0: .*current 1920 x 1080,", report)
                and any(59 <= n <= 61 for n in rates(report, name, True)))


def run(*args):
    result = sp.run(args, text=True, capture_output=True, timeout=10, errors="replace")
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)} a échoué. {result.stderr.strip()[:300]}")
    return result.stdout.strip()


def query():
    return run("xrandr", "--query")


def check_output(status, port):
    report = query()
    if status.read_text().strip() != "disconnected" or (Path(port) / "edid").read_bytes():
        raise RuntimeError("Le pilote détecte encore un écran. Reviens sur Windows avant le test.")
    retained = None
    expected = Path(port).name.split("-", 1)[1].replace("HDMI-A-", "HDMI-")
    if re.search(r"^" + re.escape(expected) + r" disconnected(?: primary)? 1920x1080\+0\+0 ", report, re.M):
        monitors = run("xrandr", "--listactivemonitors").splitlines()
        if (len(monitors) != 2 or monitors[0] != "Monitors: 1"
                or monitors[1].split()[-1:] != [expected]
                or (Path(port) / "enabled").read_text().strip() != "enabled"):
            raise RuntimeError("Le moniteur conservé par Xorg ne correspond pas au port capturé.")
        retained = expected
    return hdmi_name(report, retained), bool(retained)


def inspect_screen(name):
    report = query()
    print("\n".join(line for line in report.splitlines()
                    if line.startswith(("Screen ", name + " ")) or "*" in line))
    print(run("xrandr", "--listactivemonitors"))
    resolution = run("batocera-resolution", "currentResolution")
    print(f"Résolution Batocera = {resolution!r}")
    if not active_1080(report, name) or resolution != "1920x1080":
        raise RuntimeError("La sortie 1080p60 n'est pas confirmée.")


@contextmanager
def debugfs():
    # Keep the diagnostic interface private and unmount only our own mount.
    for line in Path("/proc/mounts").read_text().splitlines():
        _, directory, kind, *_ = line.split()
        if kind == "debugfs" and directory == "/sys/kernel/debug":
            yield Path(directory)
            return
    private = WORK / "debug"
    private.mkdir(mode=0o700, exist_ok=True)
    if private.is_symlink() or os.path.ismount(private):
        raise RuntimeError("Point de montage déjà occupé.")
    sp.run(["mount", "-t", "debugfs", "-o", "nosuid,nodev,noexec", "debugfs", private], check=True)
    try:
        yield private
    finally:
        sp.run(["umount", private], check=True)


def nodes(root, port):
    match = PORT.fullmatch(port)
    if not match:
        raise RuntimeError("Chemin HDMI invalide.")
    card = DRM / match[2]
    if (card / "device/driver").resolve(strict=True).name != "amdgpu":
        raise RuntimeError("Le test nécessite le pilote amdgpu.")
    minor = str(int((card / "dev").read_text().split(":")[1]))
    directory = root / "dri" / minor / match[3]
    return Path(port) / "status", directory / "edid_override", directory / "force"


def write(path, data):
    # debugfs expects a single binary write. 'reset' must be exactly 5 bytes.
    fd = os.open(path, os.O_WRONLY)
    try:
        if os.write(fd, data) != len(data):
            raise RuntimeError(f"Écriture incomplète dans {path}.")
    finally:
        os.close(fd)


@contextmanager
def finish_writes():
    """Deliver a pending stop only after the pair of dependent writes."""
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGHUP, signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def capture():
    print("Bascule sur Batocera pendant 15 secondes puis reviens sur Windows.", flush=True)
    for _ in range(90):
        for port in DRM.glob("card*-HDMI-A-*"):
            if (port / "status").read_text().strip() != "connected":
                continue
            data = (port / "edid").read_bytes()
            if not valid_edid(data):
                continue
            for _ in range(90):
                time.sleep(1)
                if (port / "status").read_text().strip() == "disconnected":
                    time.sleep(6)
                    return str(port), data
            raise RuntimeError("L'écran est resté connecté.")
        time.sleep(1)
    raise RuntimeError("Aucune capture HDMI valide dans les 90 secondes.")


def read_capture(folder):
    if not re.fullmatch(r"/run/bato-hdmi\.[A-Za-z0-9]{6}", folder):
        raise RuntimeError("Dossier de capture inattendu.")
    path = Path(folder)
    if path.is_symlink() or path.stat().st_uid or path.stat().st_mode & 0o077:
        raise RuntimeError("Capture non privée.")
    return (path / "port").read_text().strip(), (path / "edid.bin").read_bytes()


def private(path, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise RuntimeError(f"Chemin HDMI non privé ou lien inattendu. {path}")
    return path


def identity(port):
    match = PORT.fullmatch(port)
    if not match or list(DRM.glob("card*-HDMI-A-*")) != [Path(port)]:
        raise RuntimeError("Connecteur HDMI absent ou ambigu.")
    gpu = (DRM / match[2] / "device").resolve(strict=True)
    if ((gpu / "driver").resolve(strict=True).name != "amdgpu"
            or not re.fullmatch(r"[a-f0-9]{4}:[a-f0-9]{2}:[a-f0-9]{2}\.[0-7]", gpu.name)):
        raise RuntimeError("Carte AMD PCI non reconnue.")
    return gpu.name, match[3]


def profile():
    info = json.loads(private(PROFILE).read_text())
    if not isinstance(info, dict) or info.get("format") != FORMAT:
        raise RuntimeError("Profil HDMI étranger. Fichier préservé.")
    try:
        data = bytes.fromhex(info["edid"])
        if (valid_edid(data) and hashlib.sha256(data).hexdigest() == info["digest"]
                and re.fullmatch(r"HDMI-A-\d+", info["connector"])
                and isinstance(info["bdf"], str)):
            return info, data
    except (KeyError, TypeError, ValueError):
        pass
    raise RuntimeError("Profil HDMI incomplet ou modifié.")


def save():
    if PROFILE.exists() or PROFILE.is_symlink():
        profile()  # Never replace an unrelated file.
    if STATE.exists():
        info = json.loads(private(STATE).read_text())
        port = info["port"]
        with debugfs() as root:
            status, override, force = nodes(root, port)
            data = override.read_bytes()
            if (force.read_text().strip() != "on" or status.read_text().strip() != "connected"
                    or hashlib.sha256(data).hexdigest() != info["digest"]):
                raise RuntimeError("Le forçage HDMI actif ne correspond plus au test.")
    elif SOURCE.is_symlink() or (SOURCE / "port").exists() or (SOURCE / "edid.bin").exists():
        private(SOURCE, directory=True)
        port = private(SOURCE / "port").read_text().strip()
        data = private(SOURCE / "edid.bin").read_bytes()
    else:
        print("Aucun EDID local. Attente du branchement HDMI, 90 secondes maximum.", flush=True)
        port, data = capture()
    bdf, connector = identity(port)
    if not valid_edid(data):
        raise RuntimeError("EDID non valide. Aucun profil enregistré.")
    saved = dict(format=FORMAT, bdf=bdf, connector=connector, edid=data.hex(),
                 digest=hashlib.sha256(data).hexdigest())
    with tempfile.TemporaryDirectory(dir=PROFILE.parent, prefix=".hdmi-") as work:
        staged = Path(work) / PROFILE.name
        with staged.open("x") as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump(saved, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(private(staged), PROFILE)
    print(f"Profil HDMI enregistré pour {connector} sur {bdf}.")


def restore():
    if STATE.exists() or not PROFILE.exists():
        return
    saved, data = profile()
    ports = list(DRM.glob("card*-HDMI-A-*"))
    if len(ports) != 1 or identity(str(ports[0])) != (saved["bdf"], saved["connector"]):
        raise RuntimeError("Carte ou connecteur différent du profil HDMI. Affichage préservé.")
    port = ports[0]
    if ((port / "status").read_text().strip() != "disconnected" or (port / "edid").read_bytes()
            or re.search(r"^\S+ (connected|unknown)\b", query(), re.M)):
        print("Écran détecté. Affichage préservé.")
        return
    # apply rechecks the display and any external overrides before touching DRM.
    with debugfs() as root:
        apply(root, str(port), data)


def disable():
    if not PROFILE.exists():
        print("Aucun profil HDMI enregistré.")
        return
    saved, _ = profile()
    if STATE.exists():
        info = json.loads(private(STATE).read_text())
        if (info["digest"] == saved["digest"]
                and identity(info["port"]) == (saved["bdf"], saved["connector"])):
            with debugfs() as root:
                undo(root)
        else:
            print("Test HDMI distinct conservé.")
    PROFILE.unlink()
    print("Profil HDMI désactivé.")


def undo(root):
    info = json.loads(STATE.read_text())
    status, override, force = nodes(root, info["port"])
    current = override.read_bytes()
    forced = force.read_text().strip()
    if current and hashlib.sha256(current).hexdigest() != info["digest"]:
        raise RuntimeError("Une autre surcharge EDID est présente. Annulation manuelle requise.")
    if forced not in ("unspecified", "on") or (not current and forced == "on"):
        raise RuntimeError("Forçage modifié entre-temps. Redémarre Batocera.")
    with finish_writes():
        if current:
            write(override, b"reset")
            write(status, b"detect")
        if override.read_bytes() or force.read_text().strip() != "unspecified":
            raise RuntimeError("Impossible de confirmer la remise à zéro. Redémarre Batocera.")
        STATE.unlink()
    print("Surcharge retirée, détection HDMI automatique rétablie.")
    report = query()
    name = info["name"]
    if (not info.get("retained") and status.read_text().strip() == "disconnected" and re.search(
            "^" + re.escape(name) + r" disconnected\b", report, re.M
    ) and not re.search(r"^\S+ (connected|unknown)\b", report, re.M)):
        run("xrandr", "--output", name, "--off", "--fb", "1920x1080")
    else:
        print("Si la détection tarde, rebascule sur l'écran HDMI ou redémarre Batocera.")


def apply(root, port, data):
    if not valid_edid(data):
        raise RuntimeError("EDID incomplet ou somme de contrôle invalide.")
    if list(DRM.glob("card*-HDMI-A-*")) != [Path(port)]:
        raise RuntimeError("Correspondance HDMI ambiguë ou connecteur différent.")
    status, override, force = nodes(root, port)
    if ((FIRMWARE.exists() and FIRMWARE.read_text().strip())
            or force.read_text().strip() != "unspecified" or override.read_bytes()):
        raise RuntimeError("Un forçage ou un EDID personnalisé existe déjà. Aucun changement.")
    name, retained = check_output(status, port)
    print(f"EDID validé ({len(data)} octets). Essai de {name} en 1080p60.", flush=True)
    created = False
    try:
        with finish_writes():
            with STATE.open("x") as f:
                json.dump(dict(port=port, name=name, retained=retained, digest=hashlib.sha256(data).hexdigest()), f)
            created = True
            write(override, data)
            if override.read_bytes() != data or status.read_text().strip() != "disconnected":
                raise RuntimeError("L'EDID n'est pas confirmé ou la sortie a changé.")
            write(status, b"on")
        if force.read_text().strip() != "on":
            raise RuntimeError("Forçage HDMI refusé.")
        for _ in range(6):
            report = query()
            if any(59 <= n <= 61 for n in rates(report, name)):
                break
            time.sleep(1)
        else:
            summary = [line for line in report.splitlines()
                       if line.startswith(name + " ") or line.lstrip().startswith("1920x1080 ")]
            raise RuntimeError(f"Aucun mode 1080p60 annoncé par Xorg. {' '.join(summary)[:350]}")
        run("xrandr", "--output", name, "--mode", "1920x1080", "--rate", "60", "--primary")
        time.sleep(6)  # let the Batocera hotplug handler and ES settle
        inspect_screen(name)
    except BaseException:
        if created:
            undo(root)
        raise
    print("Sortie HDMI active en 1080p60.")


def main(args):
    if os.geteuid() or not (args in (["off"], ["save"], ["restore"], ["disable"])
                           or (len(args) in (1, 2) and args[0] == "test")):
        sys.exit("En root : python3 -I hdmi_test.py test [dossier] | off | save | restore | disable")
    if args in (["save"], ["restore"]) and os.environ.get("DISPLAY", ":0") not in (":0", ":0.0"):
        raise RuntimeError("Profil HDMI réservé à l'écran Xorg :0.")
    os.environ.update(DISPLAY=":0", LC_ALL="C")
    os.umask(0o077)
    WORK.mkdir(mode=0o700, exist_ok=True)
    if WORK.is_symlink() or WORK.stat().st_uid or WORK.stat().st_mode & 0o077:
        raise RuntimeError("Dossier de test non sécurisé.")
    with (WORK / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args == ["disable"] and not STATE.exists():
            return disable()
        if sp.run(["pgrep", "-f", r"(^|/)emulatorlauncher( |$)"], stdout=sp.DEVNULL).returncode != 1:
            raise RuntimeError("Reviens au menu EmulationStation avant de modifier l'affichage.")
        if args == ["off"]:
            if STATE.exists():
                with debugfs() as root:
                    undo(root)
            else:
                print("Aucun test actif.")
            return
        if (os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY")
                or sp.run(["pgrep", "-x", "Xorg|X"], stdout=sp.DEVNULL).returncode
                or sp.run(["pgrep", "-x", "labwc"], stdout=sp.DEVNULL).returncode != 1):
            raise RuntimeError("Session Xorg native requise.")
        if args == ["save"]:
            return save()
        if args == ["restore"]:
            return restore()
        if args == ["disable"]:
            return disable()
        if STATE.exists():
            raise RuntimeError(f"Test déjà actif. Pour annuler, lance python3 -I {HELPER} off")
        port, data = read_capture(args[1]) if len(args) == 2 else capture()
        HELPER.write_bytes(Path(__file__).read_bytes())
        print(f"Annulation depuis ES : python3 -I {HELPER} off", flush=True)
        with debugfs() as root:
            apply(root, port, data)


if __name__ == "__main__":
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, signal.default_int_handler)
    try:
        main(sys.argv[1:])
    except (OSError, RuntimeError, sp.SubprocessError, KeyboardInterrupt, KeyError, TypeError, ValueError) as exc:
        sys.exit(f"Essai interrompu. {exc}")
