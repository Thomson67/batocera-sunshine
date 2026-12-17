#!/usr/bin/env python3
"""Temporary Batocera 43 Xorg game-launch test. Run in ES, with no game open."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess as sp
import sys
import time

TARGET = Path("/usr/bin/batocera-resolution")
WORK = Path("/run/sunshine-xorg-games")
COPY = WORK / "batocera-resolution"
UNDO = WORK / "xorg_games.py"
# batocera-43: package/batocera/core/batocera-resolution/scripts/resolution/batocera-resolution.xorg
DIGEST = "33e1f33680b2b48e78fe25d410c258fc4ff037064eb327391c61fcf99273ab8f"

# Query again on each call. A disconnected output may still have an active
# CRTC, in which case we must leave it to the original script.
PROBE = br'''
sunshine_size() {
    report=$(LC_ALL=C xrandr --query 2>/dev/null) || return 1
    printf '%s\n' "$report" | LC_ALL=C awk '
        NR == 1 {
            if ($0 !~ /^Screen 0: minimum 320 x 200, current (1920 x 1080|320 x 200), maximum [0-9]+ x [0-9]+$/ ||
                $12 < 1920 || $14 < 1080) exit 1
            width = $8
            next
        }
        /^[^[:space:]]+ disconnected( primary)?( \([^)]*\))?[[:space:]]*$/ { n++; next }
        { invalid = 1 }
        END { if (!width || !n || invalid) exit 1; print width }
    '
}
'''

GUARD = br'''# batocera-sunshine xorg-games, session only
case "$1" in
    currentResolution|currentMode|refreshRate|minTomaxResolution|minTomaxResolution-secure|setMode|listModes)
        if { [ "$DISPLAY" = :0 ] || [ "$DISPLAY" = :0.0 ]; } &&
           [ -z "$WAYLAND_DISPLAY" ] && [ "$XDG_SESSION_TYPE" != wayland ] && (
''' + PROBE + br'''
            [ "$(sunshine_size)" = 1920 ] || exit 1
            case "$1" in
                currentResolution) echo 1920x1080 ;;
                currentMode) echo 1920x1080.60.00 ;;
                refreshRate) echo 60.00 ;;
                listModes) echo '1920x1080.60.00:1920x1080 60.00' ;;
                minTomaxResolution|minTomaxResolution-secure) : ;;
                setMode) case "$2" in
                    max-1920x1080|1920x1080|1920x1080.60.00) : ;;
                    *) exit 1 ;;
                esac ;;
            esac
        ); then exit 0; fi ;;
esac
'''


def adapt(original: bytes) -> bytes:
    if not original.startswith(b"#!/bin/sh\n"):
        raise RuntimeError("Script de résolution non reconnu.")
    return original.replace(b"#!/bin/sh\n", b"#!/bin/sh\n" + GUARD, 1)


def mounts():
    return sum(row.split()[4] == str(TARGET)
               for row in Path("/proc/self/mountinfo").read_text().splitlines())


def active():
    if TARGET.is_symlink() or COPY.is_symlink() or UNDO.is_symlink():
        raise RuntimeError("Lien symbolique inattendu, aucun changement.")
    count = mounts()
    if not count:
        return False
    if count == 1 and COPY.is_file() and TARGET.samefile(COPY) and GUARD in COPY.read_bytes():
        return True
    raise RuntimeError("Montage étranger sur batocera-resolution, fichier préservé.")


def size():
    value = sp.run(["/bin/sh", "-c", PROBE.decode() + "\nsunshine_size"],
                   stdout=sp.PIPE, text=True, timeout=8)
    if value.returncode or value.stdout.strip() not in ("320", "1920"):
        raise RuntimeError("Écran détecté, bureau différent ou Xorg inaccessible. Test annulé.")
    return int(value.stdout)


def verify():
    if size() != 1920:
        raise RuntimeError("Le bureau Xorg n'est plus en 1080p.")
    for action, expected in (("currentMode", "1920x1080.60.00"),
                             ("currentResolution", "1920x1080"), ("refreshRate", "60.00")):
        result = sp.check_output([TARGET, action], text=True, timeout=8).strip()
        if result != expected:
            raise RuntimeError(f"Vérification impossible pour {action} ({result!r}).")
        print(f"{action} = {result}")


def disable():
    if active():
        sp.run(["umount", TARGET], check=True)
    if mounts():
        raise RuntimeError("Montage encore actif. Redémarre Batocera.")
    COPY.unlink(missing_ok=True)
    UNDO.unlink(missing_ok=True)
    print("Test désactivé. Batocera utilise son script d'origine.")


def enable():
    if active():
        verify()
        print("Test déjà actif.")
        return
    if (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"
            or sp.run(["pgrep", "-x", "Xorg|X"], stdout=sp.DEVNULL).returncode
            or sp.run(["pgrep", "-x", "labwc"], stdout=sp.DEVNULL).returncode == 0):
        raise RuntimeError("Test réservé à Xorg natif.")
    if sp.run(["pgrep", "-f", r"(^|/)emulatorlauncher( |$)"], stdout=sp.DEVNULL).returncode == 0:
        raise RuntimeError("Quitte d'abord le jeu et reviens au menu EmulationStation.")
    original = TARGET.read_bytes()
    if hashlib.sha256(original).hexdigest() != DIGEST:
        raise RuntimeError("Version différente de batocera-resolution. Test annulé sans modification.")
    if size() == 320:
        time.sleep(1)  # let a late hotplug settle before resizing
        if size() == 320:
            sp.run(["xrandr", "--fb", "1920x1080"], check=True, timeout=8)
    if size() != 1920:
        raise RuntimeError("Xorg n'a pas confirmé le bureau en 1080p.")
    COPY.write_bytes(adapt(original))
    COPY.chmod(0o755)
    UNDO.write_bytes(Path(__file__).read_bytes())
    sp.run(["/bin/sh", "-n", COPY], check=True)
    if not os.access(COPY, os.X_OK) or mounts() or TARGET.read_bytes() != original:
        raise RuntimeError("Exécution interdite dans /run ou script modifié. Test annulé.")
    sp.run(["mount", "-o", "bind", COPY, TARGET], check=True)
    try:
        if not active():
            raise RuntimeError("Montage non confirmé.")
        verify()
    except BaseException:
        disable()
        raise
    print("Test actif jusqu'au redémarrage. Tu peux lancer le jeu depuis ES.")
    print(f"Pour annuler depuis ES, lance python3 -I {UNDO} off")


def main():
    if os.geteuid() != 0 or sys.argv[1:] not in (["test"], ["off"]):
        sys.exit("En root sur Batocera 43 Xorg : python3 -I xorg_games.py test|off")
    os.environ["DISPLAY"] = ":0"
    WORK.mkdir(mode=0o700, exist_ok=True)
    if WORK.is_symlink() or WORK.stat().st_uid or WORK.stat().st_mode & 0o077:
        raise RuntimeError("Dossier de test non sécurisé.")
    with (WORK / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1] == "test":
            enable()
        else:
            disable()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"Erreur : {error}")
