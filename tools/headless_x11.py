#!/usr/bin/env python3
"""Learn a local EDID and provide one reversible, verified output on native Xorg."""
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
DRM = Path("/sys/class/drm")
PORT = re.compile(r"(/sys/class/drm/(card\d+)-((?:HDMI-A|DP)-[1-9]\d*))")
FIRMWARE = Path("/sys/module/drm/parameters/edid_firmware")
PROFILE = Path("/userdata/system/sunshine/hdmi-profile.json")
SOURCE = PROFILE.parent / "hdmi-source"
FORMAT = "batocera-sunshine-hdmi-v1"

if __package__:
    from . import drm_outputs, fallback_edid
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import drm_outputs
    import fallback_edid


def valid_edid(data):
    return (128 <= len(data) <= 512 and data[:8] == b"\x00\xff\xff\xff\xff\xff\xff\x00"
            and len(data) == 128 * (1 + data[126])
            and all(sum(data[i:i+128]) % 256 == 0 for i in range(0, len(data), 128)))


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


def inspect_screen(name):
    if not active_1080(query(), name):
        raise RuntimeError(f"Xorg n'a pas confirmé la sortie {name} en 1080p60.")
    if run("batocera-resolution", "currentResolution") != "1920x1080":
        raise RuntimeError("Batocera n'a pas confirmé la résolution 1920x1080.")


@contextmanager
def debugfs():
    # Keep DRM overrides private and unmount only our own mount.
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
    if (card / "device/driver").resolve(strict=True).name not in ("amdgpu", "i915", "xe", "nouveau"):
        raise RuntimeError("Pilote DRM non pris en charge.")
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


def private(path, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise RuntimeError(f"Chemin HDMI non privé ou lien inattendu. {path}")
    return path


def profile():
    info = json.loads(private(PROFILE).read_text())
    if not isinstance(info, dict) or info.get("format") != FORMAT:
        raise RuntimeError("Profil HDMI étranger. Fichier préservé.")
    try:
        data = bytes.fromhex(info["edid"])
        if (valid_edid(data) and hashlib.sha256(data).hexdigest() == info["digest"]
                and re.fullmatch(r"(?:HDMI-A|DP)-[1-9]\d*", info["connector"])
                and isinstance(info["bdf"], str)):
            return info, data
    except (KeyError, TypeError, ValueError):
        pass
    raise RuntimeError("Profil HDMI incomplet ou modifié.")


def read_state():
    info = json.loads(private(STATE).read_bytes())
    # Older versions did not write an owner tag. Never claim a different owner's override.
    if (not isinstance(info, dict) or info.get("managed", FORMAT) != FORMAT
            or not isinstance(info.get("port"), str) or Path(info["port"]).parent != DRM
            or not isinstance(info.get("name"), str)
            or not re.fullmatch(r"(?:HDMI-A|HDMI|DP|DisplayPort)-?\d+", info["name"])
            or not isinstance(info.get("digest"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", info["digest"])
            or ("managed" in info and not isinstance(info.get("bdf"), str))):
        raise RuntimeError("État HDMI non reconnu. Affichage préservé.")
    return info


def adopt_legacy():
    if PROFILE.exists() or PROFILE.is_symlink():
        profile()  # Never replace an unrelated file.
    if STATE.exists():
        info = read_state()
        port = info["port"]
        with debugfs() as root:
            status, override, force = nodes(root, port)
            data = override.read_bytes()
            if (force.read_text().strip() != "on" or status.read_text().strip() != "connected"
                    or hashlib.sha256(data).hexdigest() != info["digest"]):
                raise RuntimeError("La sortie HDMI active ne correspond plus à la configuration enregistrée.")
    elif SOURCE.is_symlink() or (SOURCE / "port").exists() or (SOURCE / "edid.bin").exists():
        private(SOURCE, directory=True)
        port = private(SOURCE / "port").read_text().strip()
        data = private(SOURCE / "edid.bin").read_bytes()
    else:
        return
    candidates = [p for p in drm_outputs.outputs(DRM) if str(p.path) == port]
    if len(candidates) != 1:
        raise RuntimeError("Ancien connecteur introuvable.")
    output = candidates[0]
    store_profile(output.bdf, output.connector, data)


def store_profile(bdf, connector, data):
    if not valid_edid(data):
        raise RuntimeError("EDID non valide. Aucun profil enregistré.")
    saved = dict(format=FORMAT, bdf=bdf, connector=connector, edid=data.hex(),
                 digest=hashlib.sha256(data).hexdigest())
    if (PROFILE.exists() or PROFILE.is_symlink()) and profile()[0] == saved:
        return
    with tempfile.TemporaryDirectory(dir=PROFILE.parent, prefix=".hdmi-") as work:
        staged = Path(work) / PROFILE.name
        with staged.open("x") as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump(saved, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(private(staged), PROFILE)
    print(f"Profil HDMI enregistré pour {connector} sur {bdf}.")


def disable():
    saved = profile()[0] if PROFILE.exists() else None
    if STATE.exists():
        info = read_state()
        managed = info.get("managed") == FORMAT
        # Match the digest and PCI device before undoing an untagged override.
        if not managed and saved and info["digest"] == saved["digest"]:
            managed = any(str(p.path) == info["port"] and (p.bdf, p.connector)
                          == (saved["bdf"], saved["connector"]) for p in drm_outputs.outputs(DRM))
        if not managed:
            raise RuntimeError("Surcharge différente du profil enregistré. Affichage préservé.")
        with debugfs() as root:
            undo(root)
    if saved:
        PROFILE.unlink()
        print("Profil local supprimé.")


def undo(root):
    info = read_state()
    if "bdf" in info:
        card = Path(info["port"]).name.split("-", 1)[0]
        if (DRM / card / "device").resolve(strict=True).name != info["bdf"]:
            raise RuntimeError("La carte graphique a changé. Affichage préservé.")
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


class ModeUnavailable(RuntimeError):
    pass


def other_outputs(port):
    for path in DRM.glob("card*-*/status"):
        if "-Writeback-" in path.parent.name or path.parent == port:
            continue
        yield path.read_text().strip(), (path.parent / "enabled").read_text().strip()


def check_isolated(port):
    if any(status != "disconnected" or enabled != "disabled"
           for status, enabled in other_outputs(port)):
        raise RuntimeError("Autre sortie active ou indéterminée. Affichage préservé.")


def set_mode(port, name, report):
    if re.search(r"^(?!" + re.escape(name) + r" )\S+ (connected|unknown)\b", report, re.M):
        raise RuntimeError("Une autre sortie est apparue pendant l'activation.")
    check_isolated(port)
    run("xrandr", "--output", name, "--mode", "1920x1080", "--rate", "60", "--primary")
    time.sleep(6)  # let the Batocera hotplug handler and ES settle
    check_isolated(port)
    inspect_screen(name)


def apply(root, data, selection, source):
    output, name = selection
    port = str(output.path)
    if not valid_edid(data):
        raise RuntimeError("EDID incomplet ou somme de contrôle invalide.")
    status, override, force = nodes(root, port)
    if ((FIRMWARE.exists() and FIRMWARE.read_text().strip())
            or force.read_text().strip() != "unspecified" or override.read_bytes()):
        raise RuntimeError("Un forçage ou un EDID personnalisé existe déjà. Aucun changement.")
    # Recheck both layers after mounting debugfs. Avoid racing hotplug.
    if select_output((output.bdf, output.connector)) != selection:
        raise RuntimeError("La sortie a changé avant activation.")
    info = dict(port=port, name=name, retained=output.enabled, digest=hashlib.sha256(data).hexdigest(),
                managed=FORMAT, source=source, bdf=output.bdf)
    created = False
    try:
        with finish_writes():
            with STATE.open("x") as f:
                os.fchmod(f.fileno(), 0o600)
                json.dump(info, f)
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
            raise ModeUnavailable(f"Aucun mode 1080p60 annoncé par Xorg sur {name}.")
        set_mode(output.path, name, report)
    except BaseException:
        if created:
            undo(root)
        raise
    print(f"Sortie {name} active en 1080p60.")


def select_output(preferred=None):
    try:
        report = run("xrandr", "--prop")
    except RuntimeError:
        report = query()
    ports = drm_outputs.outputs(DRM)
    if preferred and not any((p.bdf, p.connector) == preferred for p in ports):
        preferred = None  # The installation moved to another GPU.
    # A stale CRTC identifies the last display more reliably than an old profile.
    if any(p.enabled and (p.bdf, p.connector) != preferred for p in ports):
        preferred = None
    try:
        selected, name = drm_outputs.choose(ports, report, preferred)
    except RuntimeError:
        if not preferred:
            raise
        # A saved port can be absent from this X server after changing GPU.
        selected, name = drm_outputs.choose(ports, report)
    # DRM also exposes connectors of drivers not managed by this service.
    # Don't match the wrong card by name or by a GPU-local connector ID.
    family = selected.connector.rsplit("-", 1)[0]
    for path in DRM.glob(f"card*-{family}-*"):
        if path in {p.path for p in ports} or not re.fullmatch(r"card\d+-" + family + r"-\d+", path.name):
            continue
        prop = re.search(r"^" + re.escape(name) + r" disconnected.*(?:\n[ \t].*)*", report, re.M)
        if (not prop or not selected.connector_id
                or not re.search(r"^\s+CONNECTOR_ID:\s*" + str(selected.connector_id) + r"\s*$", prop[0], re.M)
                or (path / "connector_id").read_text().strip() == str(selected.connector_id)):
            raise RuntimeError("Plusieurs cartes présentent une sortie ambiguë.")
    check_isolated(selected.path)
    if selected.enabled:
        monitors = run("xrandr", "--listactivemonitors").splitlines()
        if len(monitors) != 2 or monitors[0] != "Monitors: 1" or monitors[1].split()[-1:] != [name]:
            raise RuntimeError("La sortie conservée ne correspond pas au moniteur Xorg.")
    return selected, name


def maintain():
    """Reconcile only our own override. A real screen on another port takes priority."""
    info = read_state()
    if info.get("managed") != FORMAT:
        adopt_legacy()
        info.update(managed=FORMAT, bdf=profile()[0]["bdf"], source="screen")
        # Only label an older override after confirming ownership.
        with tempfile.TemporaryDirectory(dir=STATE.parent) as folder:
            staged = Path(folder) / STATE.name
            staged.write_text(json.dumps(info))
            staged.chmod(0o600)
            os.replace(staged, STATE)
    port = Path(info["port"])
    card = port.name.split("-", 1)[0]
    if (DRM / card / "device").resolve(strict=True).name != info["bdf"]:
        raise RuntimeError("La carte graphique a changé. Affichage préservé.")
    with debugfs() as root:
        status, override, force = nodes(root, str(port))
        data, mode = override.read_bytes(), force.read_text().strip()
        if not data and mode == "unspecified":
            STATE.unlink()  # driver was reset, rediscover the current connections
            return
        if mode != "on" or hashlib.sha256(data).hexdigest() != info["digest"]:
            raise RuntimeError("Surcharge modifiée par un autre programme. Affichage préservé.")
        if ("connected", "enabled") in other_outputs(port):
            undo(root)
            return
        report = query()
        name = info["name"]
        if (status.read_text().strip() == "connected" and not active_1080(report, name)
                and any(59 <= n <= 61 for n in rates(report, name))):
            set_mode(port, name, report)


def connected_output(ports, report):
    """Some sleeping displays retain hotplug and EDID but lose their mode."""
    connected = [p for p in ports if p.connected]
    lines = re.findall(r"^(\S+) connected\b(.*)$", report, re.M)
    if len(connected) != 1 or len(lines) != 1:
        return
    port = connected[0]
    name, details = lines[0]
    if not valid_edid(port.edid) or not re.fullmatch(r"(HDMI-A|HDMI|DP|DisplayPort)-?\d+", name):
        return
    if port.connector.startswith("DP-") != name.startswith(("DP", "DisplayPort")):
        return
    if not port.enabled:
        if (not re.match(r"Screen 0: minimum 320 x 200, current 320 x 200,", report)
                or re.search(r"\d+x\d+[+-]\d+", details)
                or re.search(r"^\S+ unknown\b", report, re.M)
                or not any(59 <= n <= 61 for n in rates(report, name))
                or run("xrandr", "--listactivemonitors") != "Monitors: 0"):
            return
        time.sleep(2)
        if report != query() or ports != drm_outputs.outputs(DRM):
            return
        check_isolated(port.path)
    with debugfs() as root:
        status, override, force = nodes(root, str(port.path))
        if (force.read_text().strip() != "unspecified" or override.read_bytes()
                or status.read_text().strip() != "connected"
                or (port.path / "edid").read_bytes() != port.edid):
            return
        store_profile(port.bdf, port.connector, port.edid)
        if not port.enabled:
            print(f"Écran détecté sans mode actif. Activation de {name} en 1080p60.")
            set_mode(port.path, name, report)


def automatic():
    """Never wait for a capture. Learn while connected, activate only when isolated."""
    if STATE.exists():
        maintain()
        if STATE.exists():
            return
    if FIRMWARE.exists() and FIRMWARE.read_text().strip():
        print("EDID du noyau personnalisé. Affichage préservé.")
        return
    ports = drm_outputs.outputs(DRM)
    if not ports:
        print("Aucune sortie HDMI ou DP compatible avec la simulation DRM.")
        return
    report = query()
    if any(p.connected for p in ports) or re.search(r"^\S+ (connected|unknown)\b", report, re.M):
        return connected_output(ports, report)
    if not PROFILE.exists() and (SOURCE / "port").is_file() and (SOURCE / "edid.bin").is_file():
        adopt_legacy()
    saved, data = profile() if PROFILE.exists() else ({}, None)
    preferred = (saved["bdf"], saved["connector"]) if saved else None
    selection = select_output(preferred)
    port, name = selection
    generic = fallback_edid.fallback_edid()
    with debugfs() as root:
        if preferred == (port.bdf, port.connector) and data != generic:
            try:
                return apply(root, data, selection, "screen")
            except ModeUnavailable as exc:
                print(exc)
                selection = select_output(preferred)
                if selection[0].path != port.path:
                    raise RuntimeError("Sortie modifiée pendant la restauration.")
        print(f"Aucun écran. EDID de secours 1080p60 sur {name}.")
        apply(root, generic, selection, "fallback")


def main(args):
    if os.geteuid() != 0 or args not in (["auto"], ["disable"]):
        sys.exit("Utiliser le service SUNSHINE.")
    display = os.environ.get("DISPLAY", ":0")
    if not re.fullmatch(r":[0-9]+(?:\.0)?", display):
        raise RuntimeError("Session Xorg locale requise.")
    os.environ.update(DISPLAY=display, LC_ALL="C")
    os.umask(0o077)
    WORK.mkdir(mode=0o700, exist_ok=True)
    if WORK.is_symlink() or WORK.stat().st_uid != os.geteuid() or WORK.stat().st_mode & 0o077:
        raise RuntimeError("Dossier de travail non sécurisé.")
    with (WORK / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args == ["disable"] and not STATE.exists():
            return disable()
        if sp.run(["pgrep", "-f", r"(^|/)emulatorlauncher( |$)"], stdout=sp.DEVNULL).returncode != 1:
            raise RuntimeError("Reviens au menu EmulationStation avant de modifier l'affichage.")
        if (os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY")
                or sp.run(["pgrep", "-x", "Xorg|X"], stdout=sp.DEVNULL).returncode
                or sp.run(["pgrep", "-x", "labwc"], stdout=sp.DEVNULL).returncode != 1):
            raise RuntimeError("Session Xorg native requise.")
        return automatic() if args == ["auto"] else disable()


if __name__ == "__main__":
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, signal.default_int_handler)
    try:
        main(sys.argv[1:])
    except (OSError, RuntimeError, sp.SubprocessError, KeyboardInterrupt, KeyError, TypeError, ValueError) as exc:
        sys.exit(f"Gestion de la sortie Xorg interrompue. {exc}")
