#!/usr/bin/env python3
"""Batocera Sunshine. Versioned code and binaries, shared config and credentials."""
import argparse
import contextlib
import errno
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tarfile
import tempfile
import time

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import assets

VERSION = "4.5.1"
X11_TOOL = "tools/headless_x11.py"
DISPLAY_TOOLS = (X11_TOOL, "tools/drm_outputs.py", "tools/fallback_edid.py")
TOOLS = (*DISPLAY_TOOLS, "tools/local_pads.py", "tools/x11_screenshot.py", "tools/ports.py", "tools/mdns.py")
FILES = ("assets.py", "manager.py", "install.sh", "SUNSHINE", "sunshine.conf.example", "worker.sh", *TOOLS)
HOME = Path("/userdata/system")
BASE = HOME / "sunshine"
LEGACY = HOME / "sunshine-test"
RUNTIME = Path("/run/batocera-sunshine")
PORT_STATUS = RUNTIME / "ports"
OUTPUT = Path(os.devnull)
LOCAL_PADS = BASE / "pads-local.on"
HDMI_PROFILE = BASE / "hdmi-profile.json"
HDMI_OFF = BASE / "hdmi-auto.off"
DRM = Path("/sys/class/drm")
HDMI_STATE = Path("/run/sunshine-hdmi/active.json")
SERVICE = HOME / "services/SUNSHINE"
CURRENT, PREVIOUS = BASE / "current", BASE / "previous"
RELEASES = BASE / "releases"
CONF = BASE / "sunshine.conf"
X11_CONF = BASE / "sunshine-x11.conf"
PID = Path("/run/batocera-sunshine.pid")
WEB = Path("/run/batocera-sunshine.urls")
LAN_OFF = BASE / "lan-origins.off"
MDNS_OFF = BASE / "mdns.off"
OFF, LAST = BASE / "auto.off", BASE / "last-check"
APP = "sunshine.AppImage"
VA_DIRS = ("/usr/lib64/dri", "/usr/lib/dri", "/usr/lib/va")
LAN_NETWORKS = tuple(ipaddress.IPv4Network(cidr) for cidr in
                     ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def backend(folder):
    # v4.0 installations only supported labwc.
    return metadata(folder).get("backend", "wlr")


def config_path(folder):
    return X11_CONF if backend(folder) == "x11" else CONF


def lan_addresses():
    """Only assigned private IPv4 addresses of active Ethernet/Wi-Fi interfaces."""
    try:
        result = sp.run(["ip", "-4", "addr", "show"], capture_output=True, timeout=2,
                        text=True, errors="replace", check=True)
    except (OSError, sp.SubprocessError):
        return []
    addresses = []
    active = False
    for line in result.stdout.splitlines():
        if line and not line[0].isspace():
            active = False
            header = re.match(r"^\d+:\s+([^:@\s]+)(?:@[^:]+)?:\s+<([^>]*)>", line)
            if header:
                interface, flags = header.groups()
                active = ("UP" in flags.split(",") and "state DOWN" not in line
                          and re.fullmatch(r"(?:eth|en|wl|usb|lan|bond|br\d)[\w.-]*", interface) is not None)
            continue
        ip = re.match(r"\s+inet\s+([0-9.]+)/", line)
        if not active or not ip or "scope global" not in line:
            continue
        try:
            addr = ipaddress.IPv4Address(ip[1])
        except ValueError:
            continue
        if any(addr in subnet for subnet in LAN_NETWORKS):
            addresses.append(str(addr))
    return list(dict.fromkeys(addresses))


def sunshine_settings(config):
    values = {}
    for line in config.read_text().splitlines():
        key, sep, value = line.partition("#")[0].partition("=")
        if sep and value.strip():
            values.setdefault(key.strip(), value.strip())  # Sunshine uses the first occurrence
    return values


def select_ports(config, launch=False):
    # Older installers extract the helper from the downloaded archive in prepare().
    sys.path.insert(0, str(SRC / "tools"))
    import ports

    cache = config.with_name(config.name + ".port")
    settings = sunshine_settings(config)
    for attempt in range(4):
        try:
            selected = ports.select(settings, cache)
            break
        except OSError as exc:
            if exc.errno != errno.EADDRNOTAVAIL or attempt == 3:
                raise
            # A static bind_address can be waiting for DHCP during early boot.
            if not launch:
                print("Adresse Sunshine en attente. Vérification des ports au lancement.")
                return
            time.sleep(1)
    print(selected.summary())
    if launch and selected.conflict and "port" not in settings:
        try:
            ports.remember(cache, selected.base)
        except OSError as exc:
            print(f"Impossible de mémoriser le port ({exc}).")
    return selected


def web_origins(config, wait=False, effective_port=None):
    """Return local UI URLs and the merged, single AppImage option if needed."""
    if LAN_OFF.exists():
        return [], None
    values = sunshine_settings(config)
    port = str(effective_port) if effective_port is not None else values.get("port", "47989")
    if (values.get("origin_web_ui_allowed", "lan") == "pc"
            or not re.fullmatch(r"[0-9]{1,5}", port) or not 1029 <= int(port) <= 65514):
        return [], None
    manual = [s.strip() for s in values.get("csrf_allowed_origins", "").split(",") if s.strip()]
    # AppRun forwards unquoted arguments. Leave unusual settings entirely to Sunshine.
    if any(not re.fullmatch(r"https://(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?/?", s)
           for s in manual):
        print("Origines CSRF personnalisées non reconnues, configuration conservée.", file=sys.stderr)
        return [], None
    bind = values.get("bind_address", "0.0.0.0")
    if bind in ("::1", "localhost") or bind.startswith("127."):
        return [], None
    addresses = lan_addresses()
    # At boot DHCP can finish after ES. Keep offline startup bounded.
    if wait and not addresses and shutil.which("ip"):
        for _ in range(3):
            time.sleep(1)
            addresses = lan_addresses()
            if addresses:
                break
    if bind not in ("0.0.0.0", "::"):
        if bind not in addresses:
            return [], None
        addresses = [bind]
    label = os.uname().nodename.lower().removesuffix(".").removesuffix(".local")
    if (re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            and not re.fullmatch(r"localhost|[0-9]+|0x[0-9a-f]+", label)):
        addresses.extend((label, label + ".local"))
    local = [f"https://{host}:{int(port) + 1}" for host in addresses]
    if all(origin in manual for origin in local):
        return local, None
    return local, "csrf_allowed_origins=" + ",".join(dict.fromkeys(manual + local))


def start_discovery(port, bind):
    """Keep local discovery optional, independent of the web UI and capture backend."""
    if MDNS_OFF.exists() or not all(shutil.which(cmd) for cmd in ("ip", "avahi-browse", "avahi-publish")):
        return
    try:
        sp.Popen([sys.executable, "-IBu", SRC / "manager.py", "_mdns", str(os.getpid()), str(port), bind],
                 cwd=BASE, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    except OSError as exc:
        print(f"Annonce IPv4 complémentaire indisponible ({exc}).")


def start_pads(pid):
    if not pid or not LOCAL_PADS.is_file():
        return
    try:
        with OUTPUT.open("ab") as output:
            sp.Popen([sys.executable, "-IBu", SRC / "manager.py", "_pads", str(pid), birth(pid)],
                     stdin=sp.DEVNULL, stdout=output, stderr=sp.STDOUT, cwd=BASE,
                     start_new_session=pid != os.getpid())
    except OSError as exc:
        print(f"Priorité locale indisponible ({exc}).")


def pads_command(action, *args):
    sys.path.insert(0, str(SRC / "tools"))
    import local_pads

    if action == "_pads":
        owner, started = args

        def active():
            try:
                return LOCAL_PADS.is_file() and birth(int(owner)) == started
            except (OSError, ValueError, IndexError):
                return False

        if active():
            local_pads.watch(active, wait_seconds=3)
        return
    if action == "on":
        LOCAL_PADS.touch()
        start_pads(running())
    elif action == "off":
        LOCAL_PADS.unlink(missing_ok=True)
    print("Priorité aux manettes locales ·", "on" if LOCAL_PADS.is_file() else "off")
    if action == "status":
        local_pads.status()


def serve():
    """Resolve the current LAN only once the Xorg or Wayland screen is ready."""
    config = config_path(SRC)
    argv = [SRC / APP, config]
    try:
        if (HOME / ".config/sunshine/apps.json").is_file() and not hdmi_disabled():
            repair_batocera(legacy_only=True)
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        print(f"Vignette BATOCERA conservée ({exc}).")
    try:
        selected = select_ports(config, launch=True)
    except (OSError, ValueError, RuntimeError) as exc:
        PORT_STATUS.write_text(f"Erreur de sélection des ports · {exc}\n")
        raise
    PORT_STATUS.write_text(selected.summary() + "\n")
    if selected.override:
        argv.append(f"port={selected.base}")
    try:
        urls, option = web_origins(config, wait=True, effective_port=selected.base)
        if option:
            argv.append(option)
        if urls:
            print("Interface locale :", " ".join(urls))
            WEB.write_text("\n".join(urls) + "\n")
    except (OSError, UnicodeError) as exc:
        print(f"Adresses locales indisponibles ({exc}).")
    # Sunshine rotates its own files. Keep them in RAM unless the owner
    # explicitly configured a log path. Never point a rotating log at a device.
    settings = sunshine_settings(config)
    if "log_path" not in settings:
        argv.append(f"log_path={RUNTIME / 'sunshine.log'}")
    display = f"Xorg, DISPLAY={os.environ['DISPLAY']}" if config == X11_CONF else "Wayland"
    start_pads(os.getpid())
    start_discovery(selected.base, settings.get("bind_address", "0.0.0.0"))
    print(f"Launching Sunshine ({display})")
    os.execv(SRC / APP, argv)


def is_running(pattern):
    return sp.run(["pgrep", "-x", pattern], stdout=sp.DEVNULL).returncode == 0


def detect_backend():
    if is_running("labwc"):
        if not (Path("/run/wayland-0").is_socket() and (HOME / ".config/labwc/rc.xml").is_file()):
            raise RuntimeError("Attends que la session Wayland/labwc soit prête.")
        return "wlr"
    # An Xwayland compatibility server is not a native Xorg session.
    if is_running("Xorg|X"):
        return "x11"
    raise RuntimeError("Aucune session Xorg ou labwc détectée. Attends le menu EmulationStation.")


def environment(mode):
    env = dict(os.environ, HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"),
               XDG_RUNTIME_DIR="/run")
    drivers = [p for p in VA_DIRS if any(Path(p).glob("*_drv_video.so"))]
    if drivers:
        env.setdefault("LIBVA_DRIVERS_PATH", os.pathsep.join(drivers))
    if mode == "x11":
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("DISPLAY", None)  # never use an SSH-forwarded display
        env.pop("XAUTHORITY", None)
        env["XDG_SESSION_TYPE"] = "x11"
        return env
    # Keep the working AMD path on AMD-only hosts. Let Sunshine probe other GPUs.
    names = {p.name for d in drivers for p in Path(d).glob("*_drv_video.so")}
    if names == {"radeonsi_drv_video.so"}:
        env.setdefault("LIBVA_DRIVER_NAME", "radeonsi")
    return dict(env, WAYLAND_DISPLAY="wayland-0", XDG_SESSION_TYPE="wayland")


def native_xorg_display():
    """Prefer a single native X server over stale or nested X11 sockets."""
    try:
        pids = sp.run(["pgrep", "-x", "Xorg|X"], capture_output=True,
                      text=True, timeout=5, check=True).stdout.split()
        if len(pids) != 1 or not pids[0].isdecimal():
            return None
        argv = Path(f"/proc/{pids[0]}/cmdline").read_bytes().split(b"\0")
    except (OSError, sp.SubprocessError):
        return None
    if argv[0].rsplit(b"/", 1)[-1] not in (b"X", b"Xorg"):
        return None
    displays = [arg for arg in argv[1:] if re.fullmatch(rb":[0-9]+(?:\.[0-9]+)?", arg)]
    return displays[0].decode() if len(displays) == 1 else None


def x11_environment(env, pid):
    """Use only the two display variables from ES, never its entire environment."""
    session = env.copy()
    try:
        entries = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        entries = ()
    for entry in entries:
        if entry.startswith(b"DISPLAY=") and re.fullmatch(rb":[0-9]+(?:\.[0-9]+)?", entry[8:]):
            session["DISPLAY"] = entry[8:].decode()
        if entry.startswith(b"XAUTHORITY=/"):
            session["XAUTHORITY"] = os.fsdecode(entry.split(b"=", 1)[1])
    if "DISPLAY" not in session:
        display = native_xorg_display()
        if display:
            session["DISPLAY"] = display
    if "DISPLAY" not in session and shutil.which("getLocalXDisplay"):
        name = sp.run(["getLocalXDisplay"], capture_output=True, text=True,
                      timeout=5).stdout.strip()
        if re.fullmatch(r":[0-9]+(?:\.[0-9]+)?", name):
            session["DISPLAY"] = name
    session.setdefault("DISPLAY", ":0")
    for path in (Path("/var/lib/.Xauthority"), HOME / ".Xauthority"):
        if path.is_file():
            session.setdefault("XAUTHORITY", str(path))
            break
    return session


def xrandr(env, *args):
    return sp.run(["xrandr", *args], env=dict(env, LC_ALL="C"), capture_output=True,
                  timeout=5, text=True, errors="replace")


def x11_session(env, wait=False):
    """Find the local ES session and check access without changing the X server."""
    deadline = time.monotonic() + (180 if wait else 0)
    reason = "EmulationStation n'est pas encore lancé"
    while True:
        pid = sp.run(["pgrep", "-o", "-f", r"(^|/)emulationstation( |$)"],
                     capture_output=True, text=True).stdout.strip()
        if is_running("Xorg|X") and not is_running("labwc"):
            # Some headless boots have a ready X server before ES can open a window.
            session = x11_environment(env, pid if pid.isdecimal() else "0")
            try:
                query = xrandr(session, "--query")
                if query.returncode == 0:
                    print(f"Xorg accessible sur {session['DISPLAY']}. Capture X11.")
                    return session, query.stdout
                reason = f"xrandr sur {session['DISPLAY']} : {query.stderr.strip()[:300]}"
            except sp.TimeoutExpired:
                reason = "xrandr ne répond pas"
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Session Xorg inaccessible. {reason}")
        time.sleep(2)


def x11_needs_resize(report):
    """Only recover Xorg's 320x200 minimum when every connector is inactive."""
    lines = [line for line in report.splitlines() if line and not line[0].isspace()]
    if len(lines) < 2:
        return False
    screen = re.fullmatch(r"Screen \d+: minimum 320 x 200, current 320 x 200, "
                          r"maximum (\d+) x (\d+)", lines[0])
    if not screen or int(screen[1]) < 1920 or int(screen[2]) < 1080:
        return False
    # A disconnected connector can still have an active mode and geometry.
    return all(re.fullmatch(r"\S+ disconnected(?: primary)?(?: \([^)]*\))?\s*", line)
               for line in lines[1:])


def x11_headless(env, report):
    """Best effort at service start, never as a blocking Sunshine prep command."""
    if (BASE / "x11-headless.off").exists() or not x11_needs_resize(report):
        return
    try:
        time.sleep(2)  # let ES and any late HDMI detection settle
        fresh = xrandr(env, "--query")
        if fresh.returncode or not x11_needs_resize(fresh.stdout):
            return
        print("Xorg sans écran à 320x200. Tentative xrandr --fb 1920x1080.")
        resize = xrandr(env, "--fb", "1920x1080")
        if resize.returncode:
            print(f"Redimensionnement refusé ({resize.returncode}) : {resize.stderr.strip()[:300]}")
            return
        check = xrandr(env, "--query")
        if check.returncode or not re.search(r"^Screen \d+: .*current 1920 x 1080,", check.stdout, re.M):
            print("Xorg n'a pas confirmé la taille du bureau. Poursuite du démarrage.")
        else:
            print("Bureau Xorg vérifié en 1920x1080.")
    except (OSError, sp.SubprocessError) as exc:
        print(f"Redimensionnement Xorg indisponible ({exc}). Poursuite du démarrage.")


def active_display():
    try:
        info = json.loads(HDMI_STATE.read_bytes())
        digest = info["digest"]
        port = Path(info["port"])
        if (port.parent == DRM and re.fullmatch(r"card\d+-(?:HDMI-A|DP)-\d+", port.name)
                and re.fullmatch(r"[a-f0-9]{64}", digest)
                and info.get("managed") == "batocera-sunshine-hdmi-v1"
                and (port / "status").read_text().strip() == "connected"
                and (port / "enabled").read_text().strip() == "enabled"):
            return info
    except (OSError, TypeError, KeyError, ValueError):
        pass
    return None


def hdmi_call(action, env):
    sp.run([sys.executable, "-IBu", SRC / X11_TOOL, action], env=env, check=True)


def hdmi_disabled():
    return HDMI_OFF.exists() or (BASE / "x11-headless.off").exists()


def hdmi_status():
    active = active_display()
    if active:
        detail = "EDID appliqué" + (" (secours)" if active.get("source") == "fallback" else "")
        detail += f" | {active.get('name', '')}"
    elif hdmi_disabled():
        detail = "Désactivé"
    elif HDMI_PROFILE.exists():
        detail = "Profil enregistré | EDID non appliqué"
    else:
        detail = "En attente ou indisponible"
    print(f"Écran virtuel Xorg | Auto {'off' if hdmi_disabled() else 'on'} | {detail}")


def hdmi_configure(enable, remember=True):
    if not enable:
        if remember:
            HDMI_OFF.touch()
        if HDMI_PROFILE.exists() or HDMI_STATE.exists():
            env = environment("x11")
            if HDMI_STATE.exists():
                if detect_backend() != "x11":
                    raise RuntimeError("Réessaie la désactivation depuis Xorg ou après un redémarrage.")
                env, _ = x11_session(env)
            hdmi_call("disable", env)
    else:
        if backend(CURRENT) != "x11" or detect_backend() != "x11":
            raise RuntimeError("L'option HDMI nécessite le service Xorg natif.")
        env, _ = x11_session(environment("x11"))
        HDMI_OFF.unlink(missing_ok=True)
        if hdmi_disabled():
            raise RuntimeError("Le fichier x11-headless.off désactive l'affichage sans écran.")
        hdmi_call("auto", env)
    hdmi_status()


def drm_snapshot():
    """Observe plug and modeset changes without querying Xorg on a timer."""
    try:
        return tuple((str(p), (p / "status").read_text().strip(), (p / "enabled").read_text().strip())
                     for p in sorted(DRM.glob("card*-*")) if "-Writeback-" not in p.name
                     and (p / "status").is_file())
    except OSError:
        return None  # a device may disappear in the middle of a scan


def game_running():
    return sp.run(["pgrep", "-f", r"(^|/)emulatorlauncher( |$)"],
                  stdout=sp.DEVNULL).returncode == 0


def hdmi_try(env):
    try:
        hdmi_call("auto", env)
    except (OSError, RuntimeError, sp.SubprocessError) as exc:
        print(f"Écran virtuel Xorg indisponible ({exc}). Démarrage de Sunshine maintenu.")


def hdmi_watch(parent, previous, env):
    # React once to each stable change, never retry modesets in a loop.
    while os.getppid() == parent:
        time.sleep(3)
        current = drm_snapshot()
        if current is None or current == previous:
            continue
        if hdmi_disabled():
            previous = current
            continue
        time.sleep(4)  # let Batocera finish its hotplug handler
        if (os.getppid() != parent or hdmi_disabled()
                or current != drm_snapshot() or game_running()):
            continue
        hdmi_try(env)
        if not HDMI_STATE.exists():
            try:
                fresh = xrandr(env, "--query")
                if not fresh.returncode:
                    x11_headless(env, fresh.stdout)
            except (OSError, sp.SubprocessError) as exc:
                print(f"Écran Xorg indisponible ({exc}).")
        previous = current


def screenshot_session(env=None, status=False):
    """Keep capture optional. A read-only /run or unsupported script cannot block streaming."""
    try:
        sys.path.insert(0, str(SRC / "tools"))
        import x11_screenshot
        if status:
            return x11_screenshot.owned(RUNTIME)
        if (BASE / "x11-screenshot.off").exists():
            env = None
        if env is not None or (RUNTIME / x11_screenshot.TARGET.name).is_file():
            x11_screenshot.configure(RUNTIME, env)
    except (ImportError, OSError, RuntimeError, ValueError, sp.SubprocessError) as exc:
        print(f"Capture Xorg indisponible ({exc}).", file=sys.stderr)


def hdmi_start(env):
    snapshot = drm_snapshot()
    if not hdmi_disabled() and (snapshot or HDMI_STATE.exists()):
        if game_running():
            snapshot = None  # defer until the launcher exits
        else:
            hdmi_try(env)
    try:
        parent = os.getpid()
        if os.fork() == 0:
            try:
                hdmi_watch(parent, snapshot, env)
            finally:
                # If Sunshine crashed on its own, release the capture override.
                # Never remove the mount of a replacement service.
                if os.getppid() != parent:
                    with contextlib.suppress(OSError, RuntimeError):
                        with lock("service.lock"):
                            if not running():
                                screenshot_session()
                os._exit(0)
    except OSError as exc:
        print(f"Surveillance Xorg indisponible ({exc}).")


# S12populateshare runs before S31emulationstation starts Xorg. The regular
# SUNSHINE service runs too late to change the server's command line.
BOOT = Path("/boot")
SERVER_RC = Path("/etc/X11/xinit/xserverrc")
XORG_RC = b'''#!/bin/sh
# batocera-sunshine xorg-60
for arg in "$@"; do
    if [ "$arg" = -fakescreenfps ]; then exec /usr/bin/X "$@"; fi
done
exec /usr/bin/X "$@" -fakescreenfps 60
'''
HOOK_START = b"# BEGIN batocera-sunshine xorg-60\n"
HOOK_END = b"# END batocera-sunshine xorg-60\n"
# Keep the hook self-contained. No user-provided scripts or AppImage are
# executed here. A hard link publishes the complete file without clobbering.
XORG_HOOK = HOOK_START + br'''if [ "${1:-}" = start ]; then
    (
        rc=/etc/X11/xinit/xserverrc
        [ ! -e "$rc" ] && [ ! -L "$rc" ] || exit 0
        [ -f /userdata/system/services/SUNSHINE ] || exit 0
        grep -Eq '"backend"[[:space:]]*:[[:space:]]*"x11"' /userdata/system/sunshine/current/version.json || exit 0
        grep -Eq '^[[:space:]]*(/usr/bin/)?startx[[:space:]]*&?[[:space:]]*$' /etc/init.d/S31emulationstation || exit 0
        /usr/bin/X -help 2>&1 | grep -Eq '^[[:space:]]*-fakescreenfps[[:space:]]' || exit 0
        tmp=$(mktemp "$rc.XXXXXX") || exit 0
        trap 'rm -f "$tmp"' EXIT
        cat > "$tmp" <<'SUNSHINE_XSERVER' || exit 0
''' + XORG_RC + br'''SUNSHINE_XSERVER
        chmod 755 "$tmp" && ln "$tmp" "$rc"
    ) || echo "Sunshine: standard Xorg startup." >&2
fi
''' + HOOK_END
OLD_HOOK = XORG_HOOK.replace(bytes(BASE) + b"/current/", bytes(LEGACY) + b"/current/")
NEW_POSTSHARE = b"#!/bin/bash\n# Created by batocera-sunshine\n" + XORG_HOOK


def check_xorg_60():
    if detect_backend() != "x11":
        raise RuntimeError("L'option --xorg-60 nécessite une session Xorg native.")
    if not (b"/boot/postshare.sh start" in Path("/etc/init.d/S12populateshare").read_bytes()
            and re.search(rb"^[ \t]*(/usr/bin/)?startx[ \t]*&?[ \t]*$",
                          Path("/etc/init.d/S31emulationstation").read_bytes(), re.M)):
        raise RuntimeError("Démarrage postshare/startx non reconnu.")
    startx = Path("/usr/bin/startx").read_bytes()
    if (b"sysserverrc=/etc/X11/xinit/xserverrc" not in startx.splitlines()
            or b"defaultserver=/usr/bin/X" not in startx.splitlines()
            or b"-fakescreenfps" in startx):
        raise RuntimeError("Configuration startx personnalisée. Aucun changement.")
    for path in (Path("/.xserverrc"), HOME / ".xserverrc", SERVER_RC):
        if path.is_symlink() or (path.exists() and not (
                path == SERVER_RC and path.is_file() and path.read_bytes() == XORG_RC)):
            raise RuntimeError(f"Configuration Xorg existante préservée : {path}")
    help_text = sp.run(["/usr/bin/X", "-help"], stdout=sp.PIPE, stderr=sp.STDOUT, timeout=5).stdout
    if not re.search(rb"^\s*-fakescreenfps\s", help_text, re.M):
        raise RuntimeError("Le serveur X ne propose pas -fakescreenfps.")


def edit_postshare(original, enable):
    """Return updated bytes, or None for a file created solely by this tool."""
    data = (original or b"").replace(OLD_HOOK, XORG_HOOK, 1)
    if HOOK_START.strip() in data or HOOK_END.strip() in data:
        if data.count(HOOK_START.strip()) != 1 or data.count(HOOK_END.strip()) != 1 or XORG_HOOK not in data:
            raise RuntimeError("Bloc xorg-60 modifié ou en double dans postshare.sh. Fichier préservé.")
        if enable:
            return data
        return None if data == NEW_POSTSHARE else data.replace(XORG_HOOK, b"", 1)
    if not enable:
        return original
    if original is None:
        return NEW_POSTSHARE
    # Insert before any early exit, retaining the original shebang and bytes.
    if b"\x00" in data or b"\r" in data or b"-fakescreenfps" in data or b"xserverrc" in data:
        raise RuntimeError("Format ou réglage Xorg personnalisé dans postshare.sh. Fichier préservé.")
    offset = data.find(b"\n") + 1 if data.startswith(b"#!") else 0
    return data[:offset] + XORG_HOOK + data[offset:]


@contextlib.contextmanager
def writable_boot():
    if not os.path.ismount(BOOT):
        raise RuntimeError("Partition /boot non montée.")
    readonly = os.statvfs(BOOT).f_flag & os.ST_RDONLY
    if readonly:
        sp.run(["mount", "-o", "remount,rw", BOOT], check=True)
    try:
        yield
    finally:
        if readonly:
            try:
                sp.run(["mount", "-o", "remount,ro", BOOT], check=True)
            except (OSError, sp.SubprocessError) as exc:
                raise RuntimeError("Impossible de remettre /boot en lecture seule. "
                                   "Vérifie avec mount puis lance mount -o remount,ro /boot.") from exc


def postshare_change(enable):
    path = BOOT / "postshare.sh"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError("Type de fichier postshare.sh non pris en charge. Aucun changement.")
    original = path.read_bytes() if path.exists() else None
    updated = edit_postshare(original, enable)
    if updated is not None and updated != original:
        sp.run(["bash", "-n"], input=updated, check=True)
    return path, original, updated


def write_postshare(path, original, updated):
    if updated != original:
        if original is not None and original != NEW_POSTSHARE:
            backups = BASE / "boot-backups"
            backups.mkdir(mode=0o700, exist_ok=True)
            backup = backups / f"postshare-{time.time_ns()}.sh"
            with backup.open("xb") as saved:
                saved.write(original)
            print(f"Sauvegarde : {backup}")
        with writable_boot(), tempfile.TemporaryDirectory(dir=BOOT, prefix=".sunshine-") as work:
            stage = Path(work) / path.name
            if updated is not None:
                with stage.open("xb") as output:
                    output.write(updated)
                    output.flush()
                    os.fsync(output.fileno())
                if original is not None and stage.stat().st_mode != path.stat().st_mode:
                    shutil.copymode(path, stage)
            if path.is_symlink() or (path.read_bytes() if path.exists() else None) != original:
                raise RuntimeError("postshare.sh a changé pendant l'opération. Réessaie.")
            if updated is None:
                path.unlink()
            else:
                os.replace(stage, path)


def configure_xorg_60(enable):
    write_postshare(*postshare_change(enable))
    if (not enable and not SERVER_RC.is_symlink() and SERVER_RC.is_file()
            and SERVER_RC.read_bytes() == XORG_RC):
        SERVER_RC.unlink()
    print("Xorg sans écran : " + ("-fakescreenfps 60 configuré." if enable else "option désactivée.")
          + " Redémarre Batocera pour appliquer le changement.")


def xorg_60_installed():
    path = BOOT / "postshare.sh"
    return path.is_file() and not path.is_symlink() and HOOK_START.strip() in path.read_bytes()


def xorg_60_status():
    path = BOOT / "postshare.sh"
    configured = path.is_file() and not path.is_symlink() and XORG_HOOK in path.read_bytes()
    pid = sp.run(["pgrep", "-o", "-x", "Xorg|X"], capture_output=True, text=True).stdout.strip()
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if pid.isdecimal() else []
    except OSError:
        argv = []
    active = any(a == b"-fakescreenfps" and b == b"60" for a, b in zip(argv, argv[1:]))
    print(f"Xorg -fakescreenfps 60 | Configuré {'oui' if configured else 'non'} | "
          f"Actif {'oui' if active else 'non'}")


def ensure_devices():
    # Batocera owns the kernel modules. Load them only when their nodes are missing.
    for module in ("uinput", "uhid", "fuse"):
        if not (Path("/dev") / module).exists() and shutil.which("modprobe"):
            sp.run(["modprobe", module], timeout=10)


def preflight(boot, root=BASE):
    if os.uname().machine != "x86_64":
        raise RuntimeError("Batocera x86_64 requis.")
    required = ("bash", "awk", "sleep", "dirname", "curl", "python3", "pgrep", "batocera-services")
    missing = [cmd for cmd in required if not shutil.which(cmd)]
    if missing:
        raise RuntimeError("Composants système absents : " + ", ".join(missing))
    # S99userservices may start before either display server or ES is ready.
    mode = backend(root / "current") if boot else detect_backend()
    if mode == "x11" and not shutil.which("xrandr"):
        raise RuntimeError("xrandr est absent de cette image Xorg de Batocera.")
    env = environment(mode)
    if mode == "x11" and not boot:
        env, _ = x11_session(env)
    ensure_devices()
    if not Path("/dev/uinput").exists():
        raise RuntimeError("Périphérique /dev/uinput manquant.")
    if not Path("/dev/uhid").exists():
        print("Attention, /dev/uhid absent. La manette virtuelle peut être indisponible.")
    if mode == "x11":
        # Sunshine probes the installed encoders. X11 also works with software encoding.
        return mode, env
    devices = sorted(Path("/dev/dri").glob("renderD*"))
    if not devices:
        raise RuntimeError("Aucun périphérique de rendu DRM.")
    if shutil.which("vainfo"):
        for device in devices:
            try:
                result = sp.run(["vainfo", "--display", "drm", "--device", device], env=env,
                                capture_output=True, timeout=12)
            except (OSError, sp.TimeoutExpired):
                continue
            if result.returncode == 0 and re.search(rb"VAProfileH264[^\n]*VAEntrypointEncSlice",
                                                    result.stdout + result.stderr):
                break
        else:
            print("H.264 VA-API non détecté. Sunshine cherchera un encodeur disponible.")
    return mode, env


def library_env(directory, env):
    """Use the same absolute search path during the probe and after activation."""
    lib = directory / "lib"
    if not lib.is_dir():
        return env
    paths = [str(lib.resolve())]
    if env.get("LD_LIBRARY_PATH"):
        paths.append(env["LD_LIBRARY_PATH"])
    return dict(env, LD_LIBRARY_PATH=os.pathsep.join(paths))


def validate_app(app, tmp, env, old=None):
    with app.open("rb") as f:
        header = f.read(20)
    if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\x3e\x00":
        raise ValueError("AppImage ELF x86_64 invalide.")
    app.chmod(0o755)
    sandbox = tmp / "validation"
    sandbox.mkdir()
    probe = dict(env, HOME=str(sandbox), XDG_CONFIG_HOME=str(sandbox / ".config"), LC_ALL="C")
    installed = {}
    while True:
        result = sp.run([app, "--version"], env=library_env(app.parent, probe), cwd=sandbox,
                        stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT, timeout=25)
        if result.returncode == 0:
            return installed
        message = result.stdout.decode(errors="replace")
        # A combined X11/Wayland build can require Wayland libraries even on Xorg.
        # Retry once per known missing object, including transitive dependencies.
        missing = re.search(r"error while loading shared libraries: ([A-Za-z0-9._+-]+): "
                            r"cannot open shared object file: No such file or directory", message)
        if not missing:
            raise RuntimeError("Sunshine --version a échoué.\n" + message[-800:])
        name = missing[1]
        if name not in assets._LIBRARIES:
            raise RuntimeError(f"Bibliothèque manquante non prise en charge : {name}\n{message[-800:]}")
        if name in installed:
            raise RuntimeError(f"Sunshine ne charge pas la copie privée de {name}.\n{message[-800:]}")
        print(f"Installation privée de {name} et vérification SHA-256…")
        installed[name] = assets.install_library(app.parent, old, name)


def version(value):
    return tuple(map(int, value.lstrip("v").split(".")))


def metadata(folder):
    return json.loads((folder / "version.json").read_bytes()) if folder else {}


def include_tools():
    # Older installers extract a fixed set of six files. Read the new helper
    # from that same archive so updates never mix revisions or need a second fetch.
    for name in TOOLS:
        include_tool(name)


def include_tool(name):
    helper = SRC / name
    if not helper.is_file():
        try:
            with tarfile.open(SRC / "main.tar.gz", "r:gz") as archive:
                member = archive.getmember("batocera-sunshine-main/" + name)
                if not member.isfile() or not 0 < member.size <= 262144:
                    raise ValueError(f"Module invalide ({name}).")
                helper.parent.mkdir(exist_ok=True)
                with archive.extractfile(member) as source, helper.open("xb") as target:
                    shutil.copyfileobj(source, target)
        except (tarfile.TarError, EOFError, KeyError) as exc:
            raise RuntimeError(f"Module manquant dans la mise à jour ({name}).") from exc
    try:
        compile(helper.read_bytes(), str(helper), "exec")
    except SyntaxError as exc:
        raise ValueError(f"Module invalide ({name}, {exc}).") from exc


def prepare(tmp, old, local, mode, env, check=False, root=BASE):
    """Build a complete candidate on the same filesystem without touching the service."""
    previous = metadata(old)
    libraries = previous.pop("libraries", {})
    if previous and version(previous["integration"]) > version(VERSION):
        raise ValueError("Révision de l'intégration plus ancienne que celle installée.")
    include_tools()
    if local:
        source = Path(local).resolve(strict=True)
        remote = {"tag": "local", "sha256": assets.sha(source)}
    else:
        source = (old or root) / APP
        remote = assets.latest(tmp)
        tag = previous.get("tag", "local")
        if tag != "local" and version(remote["tag"]) < version(tag):
            raise ValueError("Version de Sunshine plus ancienne que celle installée.")
    info = {"integration": VERSION, "tag": remote["tag"], "sha256": remote["sha256"], "backend": mode}
    print(f"Version proposée : service {VERSION}, Sunshine {info['tag']}.")
    reusable = source.is_file() and assets.sha(source) == info["sha256"]
    unchanged = (old and reusable and info == previous and os.access(old / APP, os.X_OK)
                 and all(name in assets._LIBRARIES and (old / "lib" / name).is_file()
                         and assets.sha(old / "lib" / name) == digest
                         for name, digest in libraries.items())
                 and all((old / f).is_file() and (old / f).read_bytes() == (SRC / f).read_bytes()
                         for f in FILES))
    if check:
        print("Déjà à jour." if unchanged else "Mise à jour disponible.")
        return
    new = tmp / "candidate"
    new.mkdir()
    tools = ("wtype", "wlr-randr") if mode == "wlr" else ()
    if tools:
        assets.tools(new, old)
    if unchanged and all(shutil.which(f) or (
            (old / "bin" / f).is_file() and os.access(old / "bin" / f, os.X_OK)
            and assets.sha(old / "bin" / f) == assets.sha(new / "bin" / f))
            for f in tools):
        print("Déjà à jour.")
        return
    for name in FILES:
        (new / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(SRC / name, new / name)
        if name.endswith(".sh") or name == "SUNSHINE":
            sp.run(["bash", "-n", new / name], check=True)
    target = new / APP
    if reusable:
        shutil.copyfile(source, target)
        if assets.sha(target) != info["sha256"]:
            raise ValueError("L'AppImage locale a changé pendant la copie.")
    else:
        if local:
            raise ValueError("AppImage locale modifiée ou absente.")
        print("Téléchargement de l'AppImage officielle et vérification SHA-256…")
        assets.fetch(remote["url"], target, sha256=info["sha256"], size=remote["size"])
    info["libraries"] = validate_app(target, tmp, env, old)
    (new / "version.json").write_text(json.dumps(info) + "\n")
    return new


@contextlib.contextmanager
def lock(name, folder=RUNTIME):
    if folder == RUNTIME:
        RUNTIME.mkdir(mode=0o700, exist_ok=True)
        if RUNTIME.is_symlink() or RUNTIME.stat().st_uid != os.geteuid() or RUNTIME.stat().st_mode & 0o077:
            raise RuntimeError("Répertoire temporaire Sunshine non sécurisé.")
    fd = os.open(folder / name, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Une autre opération est en cours, réessaie dans un instant.")
        yield


def proc_fields(path):
    # Exclude the parenthesized comm, which may contain spaces and parentheses.
    return path.read_bytes().rsplit(b")", 1)[1].split()


def birth(pid):
    stat = proc_fields(Path(f"/proc/{pid}/stat"))
    if stat[0] == b"Z":
        raise ProcessLookupError("Processus déjà arrêté.")
    return stat[19].decode()


def running():
    try:
        pid, started = PID.read_text().split()
        pid = int(pid)
        if pid > 1 and os.getpgid(pid) == pid and birth(pid) == started:
            return pid
    except (OSError, ValueError, IndexError):
        pass
    return None


def start():
    if running():
        print("Service déjà lancé.")
        return
    config = config_path(CURRENT)
    if not config.is_file() or not (CURRENT / APP).is_file():
        raise RuntimeError("Installation incomplète. Relance install.sh.")
    WEB.unlink(missing_ok=True)
    PORT_STATUS.unlink(missing_ok=True)
    with OUTPUT.open("ab") as output:
        proc = sp.Popen([sys.executable, "-IBu", CURRENT / "manager.py", "_boot"],
                        stdout=output, stderr=sp.STDOUT, stdin=sp.DEVNULL,
                        start_new_session=True, cwd=BASE)
    PID.write_text(f"{proc.pid} {birth(proc.pid)}\n")
    print(f"Démarrage en cours (PID {proc.pid}).")


def stop():
    pid = running()
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        # AppRun can exit before the actual Sunshine child has closed its ports.
        for _ in range(100):
            if not group_alive(pid):
                break
            time.sleep(.1)
        else:
            raise RuntimeError("Sunshine ne s'est pas arrêté dans le délai prévu.")
    screenshot_session()
    PID.unlink(missing_ok=True)
    PORT_STATUS.unlink(missing_ok=True)
    if screenshot_session(status=True):
        raise RuntimeError("Impossible de libérer la capture Xorg. Réessaie après la capture en cours.")


def group_alive(pid):
    group = str(pid).encode()
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = proc_fields(path)
            if fields[2] == group and fields[0] != b"Z":
                return True
        except (OSError, IndexError):
            continue
    return False


def boot():
    print(time.strftime("[%Y-%m-%d %H:%M:%S] Démarrage SUNSHINE"))
    elapsed = time.time() - LAST.stat().st_mtime if LAST.exists() else None
    if not OFF.exists() and (elapsed is None or elapsed < 0 or elapsed >= 86400):
        print("Recherche automatique de mises à jour…")
        LAST.touch()
        try:
            sp.run(["bash", SRC / "install.sh", "--auto-update"], check=True)
        except (OSError, sp.SubprocessError) as exc:
            print(f"Contrôle impossible ({exc}). Démarrage de la version locale.")
    # Reload both the manager and worker on the selected generation.
    os.execv(sys.executable, [sys.executable, "-IBu", CURRENT / "manager.py", "_launch"])


def select(link, target):
    if not target:
        link.unlink(missing_ok=True)
        return
    staged = link.parent / ("." + link.name + ".new")
    staged.unlink(missing_ok=True)
    staged.symlink_to(target)
    os.replace(staged, link)


def auto(enabled):
    if enabled:
        OFF.unlink(missing_ok=True)
    else:
        OFF.touch()
    print("Mises à jour automatiques " + ("activées." if enabled else "désactivées."))


def generation(root, name):
    """Only operate on our own direct release directories."""
    link, builds = root / name, root / "releases"
    if builds.is_symlink() or (builds.exists() and not builds.is_dir()):
        raise RuntimeError(f"Répertoire de versions non reconnu : {builds}.")
    if not link.is_symlink() and not link.exists():
        return None
    # A power loss after a directory rename can leave a v4 absolute link.
    # Recover only a direct release with the same name inside the new tree.
    target = link.readlink() if link.is_symlink() else link
    if (root == BASE and not LEGACY.exists() and target.parent == LEGACY / "releases"
            and re.fullmatch(r"build-[0-9]+", target.name)):
        target = (builds / target.name).resolve(strict=True)
    else:
        target = link.resolve(strict=True)
    if (not link.is_symlink() or target.parent != builds.resolve()
            or not re.fullmatch(r"build-[0-9]+", target.name)
            or (target / "version.json").is_symlink() or not (target / "version.json").is_file()):
        raise RuntimeError(f"Lien de version non reconnu : {link}.")
    return builds / target.name


def install_root():
    for path in (BASE, LEGACY):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise RuntimeError(f"Chemin d'installation non reconnu : {path}.")
    if not LEGACY.exists():
        return BASE
    if BASE.exists() and any(BASE.iterdir()):
        raise RuntimeError(f"Deux dossiers existent ({BASE}, {LEGACY}). Aucun fichier fusionné.")
    if not any((LEGACY / name).is_file() for name in ("current/version.json", CONF.name, X11_CONF.name, APP)):
        raise RuntimeError(f"Ancien dossier non reconnu : {LEGACY}. Aucun fichier déplacé.")
    return LEGACY


def replace_file(tmp, undo, path, data, mode=None):
    """Publish on the same filesystem and retain the original until activation."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError(f"Fichier non géré : {path}.")
    staged = tmp / "replacement"
    staged.write_bytes(data)
    if path.exists():
        original = tmp / f"save-{time.time_ns()}"
        shutil.copy2(path, original)
        undo.callback(os.replace, original, path)
        shutil.copymode(path, staged)
    else:
        undo.callback(path.unlink, missing_ok=True)
    if mode is not None:
        staged.chmod(mode)
    os.replace(staged, path)


def relocate(tmp, undo, previous):
    # Rebase the rollback version as well. A rollback must not recreate
    # the retired installation directory, even when it runs an older manager.
    paths = [CONF, X11_CONF]
    if previous:
        if (previous / "tools").is_symlink():
            raise RuntimeError("Répertoire de modules inattendu.")
        paths.extend(previous / name for name in ("manager.py", "SUNSHINE", X11_TOOL))
    for path in paths:
        if path.is_symlink():
            raise RuntimeError(f"Lien personnalisé à vérifier avant migration : {path}.")
        if not path.is_file():
            continue
        data = path.read_bytes()
        new = data.replace(bytes(LEGACY) + b"/", bytes(BASE) + b"/")
        if path.name == "manager.py":
            new = new.replace(b'BASE = HOME / "sunshine-test"', b'BASE = HOME / "sunshine"')
            new = new.replace(b'LOG = BASE / "sunshine-service.log"', b'LOG = Path(os.devnull)')
            compile(new, str(path), "exec")
        if data != new:
            replace_file(tmp, undo, path, new)


def finish_handoff(redirect=True):
    # The outgoing boot process execs its original absolute path one last time.
    marker = BASE / ".boot-handoff"
    if (not BASE.is_symlink() and marker.is_file() and not marker.is_symlink()
            and marker.read_bytes() == bytes(LEGACY)):
        if LEGACY.is_symlink() and LEGACY.readlink() == BASE:
            LEGACY.unlink()
            if redirect:
                with OUTPUT.open("ab") as output:
                    for fd in (1, 2):
                        os.dup2(output.fileno(), fd)
        marker.unlink()


def stop_legacy(root):
    # Never let a stale v3 PID file stop a different process after reboot.
    legacy = root / "sunshine-service.pid"
    if legacy.is_file():
        value = legacy.read_text().strip()
        cmd = Path(f"/proc/{value}/cmdline") if value.isdecimal() else None
        if not cmd or not cmd.exists() or not any(
                x in cmd.read_bytes().split(b"\0") for x in (bytes(SERVICE), bytes(root / CONF.name))):
            legacy.unlink()
    sp.run(["batocera-services", "stop", "SUNSHINE"], check=True)


def install_service(tmp, undo, managed):
    SERVICE.parent.mkdir(exist_ok=True)
    launcher = (SRC / "SUNSHINE").read_bytes()
    if SERVICE.is_file() and SERVICE.read_bytes() == launcher and os.access(SERVICE, os.X_OK):
        return
    previous_launcher = launcher.replace(bytes(BASE) + b"/current/", bytes(LEGACY) + b"/current/")
    if SERVICE.is_file() and (not managed or SERVICE.read_bytes() != previous_launcher):
        backups = BASE / "service-backups"
        backups.mkdir(mode=0o700, exist_ok=True)
        backup = backups / f"SUNSHINE.{time.time_ns()}"
        shutil.copy2(SERVICE, backup)
        undo.callback(backup.unlink)
        print(f"Service sauvegardé dans {backup}")
    replace_file(tmp, undo, SERVICE, launcher, 0o755)


def retire_artifacts(migrating):
    """Only identified project outputs, never a wildcard cleanup of user logs."""
    for name in ("service.lock", "update.lock"):
        path = BASE / name
        if not path.is_symlink() and path.is_file() and path.stat().st_size == 0:
            path.unlink()
    if not migrating:
        return
    names = {"network-check.log", "diagnostic-reboot.log", "diagnostic-service.log",
             "sunshine-display-check.txt", "hdmi-batocera.txt", "hdmi-windows.txt",
             "sunshine-service.log", "diagnostic-hdmi.txt"}
    # Leave explicit log destinations to their owner.
    custom = {Path(value).name for p in (CONF, X11_CONF) if p.is_file()
              if (value := sunshine_settings(p).get("log_path"))}
    native = HOME / ".config/sunshine"
    if not custom and not native.parent.is_symlink() and not native.is_symlink() and native.is_dir():
        for path in native.iterdir():
            if (re.fullmatch(r"sunshine\.log(?:\.[0-9]+)?", path.name)
                    and not path.is_symlink() and path.is_file()):
                path.unlink()
    for path in BASE.iterdir():
        if path.name in custom or path.is_symlink() or not path.is_file():
            continue
        if path.name in names or re.fullmatch(r"sunshine-test[0-9]*\.log", path.name):
            path.unlink()
        elif path.name == "test.log":
            with path.open("rb") as stream:
                header = stream.read(8192)
            if b"Sunshine version:" in header or b"sunshine.AppImage" in header:
                path.unlink()
    for name in ("diagnostic-hdmi.sh", "diagnostic-hdmi.txt"):
        path = HOME / name
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                header = stream.read(8192)
            if b"Diagnostic HDMI Batocera" in header and b"SOURCE WINDOWS" in header:
                path.unlink()
    for name in ("SUNSHINE.bak", "SUNSHINE-v2", "SUNSHINE-v3"):
        path = SERVICE.parent / name
        if path.is_file() and not path.is_symlink() and b"sunshine" in path.read_bytes().lower():
            backups = BASE / "service-backups"
            backups.mkdir(mode=0o700, exist_ok=True)
            path.rename(backups / f"{name}.{time.time_ns()}")


def switch(undo, link, target):
    original = link.readlink() if link.is_symlink() else None
    select(link, Path(os.path.relpath(target, link.parent)) if target else None)
    undo.callback(select, link, original)


def restore_boot(path, original, updated):
    if not path.is_symlink() and path.is_file() and path.read_bytes() == updated:
        write_postshare(path, updated, original)


def activate(tmp, candidate, root, old, prior, action, no_auto, hook, migrating):
    installing = action == "install"
    background = action == "_auto-update"
    with contextlib.ExitStack() as resume, lock("service.lock"), contextlib.ExitStack() as locks:
        if root == LEGACY:
            locks.enter_context(lock("service.lock", root))
        if background and (root / OFF.name).exists():
            return
        if SERVICE.is_symlink() or (SERVICE.exists() and not SERVICE.is_file()):
            raise RuntimeError("Lanceur SUNSHINE non reconnu.")
        for path in (CONF, X11_CONF, OFF, LAST, BASE / "service-backups", BASE / "boot-backups"):
            if (root / path.name).is_symlink():
                raise RuntimeError(f"Lien personnalisé à vérifier : {root / path.name}.")
        active = not background and bool(running())
        if active and (candidate or migrating):
            stop()
            resume.callback(sp.run, ["bash", SERVICE, "start"])
        elif installing and not old and SERVICE.exists():
            stop_legacy(root)
            resume.callback(sp.run, ["batocera-services", "start", "SUNSHINE"])

        with contextlib.ExitStack() as undo:
            if root == LEGACY:
                LEGACY.rename(BASE)
                undo.callback(BASE.rename, LEGACY)
                old = RELEASES / old.name if old else None
                prior = RELEASES / prior.name if prior else None
            if migrating:
                relocate(tmp, undo, old if candidate else prior)
            BASE.mkdir(mode=0o700, exist_ok=True)
            RELEASES.mkdir(exist_ok=True)
            release = old
            if candidate:
                release = RELEASES / f"build-{time.time_ns()}"
                candidate.rename(release)
                undo.callback(shutil.rmtree, release, ignore_errors=True)
            config = config_path(release)
            if not config.exists():
                default = (b"capture = x11\nlocale = fr\nupnp = disabled\n"
                           b"min_log_level = warning\nsystem_tray = disabled\n"
                           if config == X11_CONF else (release / "sunshine.conf.example").read_bytes())
                replace_file(tmp, undo, config, default, 0o600)
            # The outgoing instance must have released its own sockets first.
            # A no-op update leaves it running. _serve rechecks at every launch.
            if not active or candidate or migrating:
                select_ports(config)
            if candidate or migrating:
                switch(undo, PREVIOUS, old if candidate else prior)
                switch(undo, CURRENT, release)
            if installing or migrating:
                install_service(tmp, undo, managed=old is not None)
            if hook and hook[1] != hook[2]:
                undo.callback(restore_boot, *hook)
                write_postshare(*hook)
            if installing:
                sp.run(["batocera-services", "enable", "SUNSHINE"], check=True)
            if no_auto and not OFF.exists():
                auto(False)
                undo.callback(OFF.unlink, missing_ok=True)
            LAST.touch()
            if root == LEGACY and background:
                marker = BASE / ".boot-handoff"
                with marker.open("xb") as file:
                    file.write(bytes(LEGACY))
                undo.callback(marker.unlink)
                LEGACY.symlink_to(BASE)
                undo.callback(LEGACY.unlink)
            if installing or (active and (candidate or migrating)):
                start()
            undo.pop_all()
            resume.pop_all()

        if candidate:
            print("Nouvelle version installée.")
            if prior and prior not in (old, release):
                shutil.rmtree(prior, ignore_errors=True)
        try:
            retire_artifacts(migrating)
        except (OSError, UnicodeError) as exc:
            print(f"Nettoyage incomplet ({exc}).")


def deploy(action, local=None, no_auto=False, xorg_60=False):
    background = action == "_auto-update"
    with lock("update.lock"), contextlib.ExitStack() as locks:
        if action == "install" and not running():
            finish_handoff(redirect=False)
        root = install_root()
        if background and (root / OFF.name).exists():
            return
        if root == LEGACY and action != "_check":
            locks.enter_context(lock("update.lock", root))
        old = generation(root, "current")
        prior = generation(root, "previous")
        if not old and action != "install":
            raise RuntimeError("Installe d'abord le service.")
        mode, env = preflight(background, root)
        if xorg_60:
            check_xorg_60()
        migrating = root == LEGACY or any(
            p.is_file() and not p.is_symlink() and bytes(LEGACY) + b"/current/manager.py" in p.read_bytes()
            for p in ([SERVICE, old / "SUNSHINE"] if old else [SERVICE]))
        hook = postshare_change(True) if xorg_60 or (migrating and xorg_60_installed()) else None
        with tempfile.TemporaryDirectory(dir=HOME, prefix=".sunshine-") as work:
            tmp = Path(work)
            try:
                (tmp / ".link").symlink_to(RELEASES)
            except OSError as exc:
                raise RuntimeError("/userdata doit accepter les liens symboliques (ex. ext4).") from exc
            candidate = prepare(tmp, old, local, mode, env, check=action == "_check", root=root)
            if action != "_check":
                activate(tmp, candidate, root, old, prior, action, no_auto, hook, migrating)
                if xorg_60:
                    print("Redémarre Batocera pour appliquer -fakescreenfps 60.")


def rollback():
    old, target = generation(BASE, "current"), generation(BASE, "previous")
    if (not old or not target or target == old or not os.access(target / APP, os.X_OK)
            or not all((target / name).is_file() for name in ("manager.py", "worker.sh", "assets.py"))
            or not config_path(target).is_file()):
        raise RuntimeError("Aucune version précédente complète.")
    info = metadata(target)
    if assets.sha(target / APP) != info["sha256"]:
        raise RuntimeError("AppImage précédente altérée. Retour annulé.")
    if (HDMI_PROFILE.exists() or HDMI_STATE.exists()) and not (target / "tools/drm_outputs.py").is_file():
        hdmi_configure(False, remember=False)
    if version(info["integration"]) < (4, 1, 4) and xorg_60_installed():
        configure_xorg_60(False)
    active = running()
    stop()  # A stopped or crashed process can leave its capture mount behind.
    with contextlib.ExitStack() as undo:
        if active:
            undo.callback(start)
        switch(undo, CURRENT, target)
        switch(undo, PREVIOUS, old)
        if not OFF.exists():
            auto(False)
            undo.callback(OFF.unlink, missing_ok=True)
        if active:
            start()
        undo.pop_all()
    print("Version précédente rétablie.")


def repair_batocera(legacy_only=False):
    """Only migrate the exact old BATOCERA tile unattended, before Sunshine starts."""
    path = HOME / ".config/sunshine/apps.json"
    if path.is_symlink():
        raise RuntimeError("Lien vers une autre liste d'applications.")
    settings = sunshine_settings(config_path(CURRENT))
    if settings.get("file_apps", str(path)) not in (str(path), "apps.json") or path.is_symlink():
        raise RuntimeError("Liste d'applications personnalisée. Aucun changement.")
    original = path.read_bytes()
    data = json.loads(original)
    if (not isinstance(data, dict) or "env" not in data or not isinstance(data.get("apps"), list)
            or any(not isinstance(app, dict) or not isinstance(app.get("name"), str)
                   for app in data["apps"])):
        raise ValueError("Format apps.json inattendu. Aucun changement.")
    tiles = [app for app in data["apps"] if app["name"] == "BATOCERA"]
    if not tiles and legacy_only:
        return
    if len(tiles) != 1:
        raise RuntimeError("Impossible d'identifier une vignette BATOCERA unique. Aucun changement.")
    app = tiles[0]
    commands = app.get("prep-cmd", [])
    if not isinstance(commands, list):
        raise ValueError("Format prep-cmd inattendu. Aucun changement.")
    legacy = "xrandr --output HDMI-1 --mode 1920x1080"
    icon = HOME / "pro/sunshine/extras/batocera.png"
    if legacy_only and (app.get("image-path") != str(icon) or len(commands) != 1
                        or app.get("cmd") or app.get("detached")):
        return
    keep = [cmd for cmd in commands if not (
        isinstance(cmd, dict) and cmd.get("do") == cmd.get("undo") == legacy
        and cmd.keys() <= {"do", "undo", "elevated"})]
    if len(keep) == len(commands):
        print("Aucune commande HDMI-1 identique à retirer. Vignette inchangée.")
        return
    if keep:
        app["prep-cmd"] = keep
    else:
        del app["prep-cmd"]
    # Sunshine already uses its default icon when this old PNG is missing.
    # Omitting it keeps the same generated app ID in Moonlight.
    if app.get("image-path") == str(icon) and not icon.exists():
        del app["image-path"]
    backups = BASE / "app-backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    backup = backups / f"apps-{time.time_ns()}.json"
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp) / "apps.json"
        candidate.write_text(json.dumps(data, ensure_ascii=False, indent=4, allow_nan=False) + "\n")
        shutil.copymode(path, candidate)
        active = not legacy_only and running()
        if active:
            stop()
        try:
            if path.read_bytes() != original:
                raise RuntimeError("apps.json a changé entre-temps. Réessaie la réparation.")
            shutil.copy2(path, backup)
            os.replace(candidate, path)
            print(f"Vignette BATOCERA réparée. Sauvegarde : {backup}")
        finally:
            if active:
                start()


def main():
    if os.geteuid() != 0:
        raise RuntimeError("Lancer en root sur Batocera.")
    cmd, *args = sys.argv[1:] or ["help"]
    if cmd == "install":
        parser = argparse.ArgumentParser()
        parser.add_argument("--no-auto", action="store_true")
        parser.add_argument("--xorg-60", action="store_true")
        parser.add_argument("appimage", nargs="?")
        opts = parser.parse_args(args)
        deploy(cmd, opts.appimage, opts.no_auto, opts.xorg_60)
        print(f"État et adresses après démarrage : {SERVICE} status")
    elif cmd in ("update", "check"):
        os.execlp("bash", "bash", SRC / "install.sh", "--" + cmd)
    elif cmd in ("_auto-update", "_update", "_check"):
        deploy(cmd)
    elif cmd == "_boot":
        boot()
    elif cmd == "_serve":
        serve()
    elif cmd == "_mdns" and len(args) == 3:
        sys.path.insert(0, str(SRC / "tools"))
        import mdns
        parent, port, bind = args
        mdns.watch(int(parent), int(port), bind, lan_addresses)
    elif cmd == "_pads" and len(args) == 2:
        pads_command(cmd, *args)
    elif cmd == "pads" and args in (["on"], ["off"], ["status"]):
        with lock("service.lock"):
            pads_command(*args)
    elif cmd == "_launch":
        finish_handoff()
        ensure_devices()
        mode = backend(SRC)
        env = environment(mode)
        if mode == "x11":
            env, report = x11_session(env, wait=True)
            hdmi_start(env)
            if not active_display() and not game_running():
                x11_headless(env, report)
            screenshot_session(env)
        else:
            screenshot_session()
            env["PATH"] += os.pathsep + str(SRC / "bin")
        os.execvpe("bash", ["bash", SRC / "worker.sh", mode], library_env(SRC, env))
    elif cmd in ("start", "stop", "restart"):
        with lock("service.lock"):
            if cmd != "start":
                stop()
            if cmd != "stop":
                start()
    elif cmd == "auto" and args in (["on"], ["off"]):
        with lock("service.lock"):
            auto(args == ["on"])
    elif cmd == "hdmi" and args in (["on"], ["off"]):
        with lock("update.lock"), lock("service.lock"):
            hdmi_configure(args == ["on"])
    elif cmd == "xorg-60" and args in (["on"], ["off"]):
        with lock("update.lock"), lock("service.lock"):
            if args == ["on"]:
                if backend(CURRENT) != "x11":
                    raise RuntimeError("Profil Xorg requis. Relance install.sh dans la session Xorg.")
                check_xorg_60()
            configure_xorg_60(args == ["on"])
    elif cmd == "status":
        info = metadata(CURRENT)
        pid = running()
        print(f"Service {info['integration']} | Sunshine {info['tag']} | "
              f"Auto {'off' if OFF.exists() else 'on'} | Capture {backend(CURRENT)} | PID {pid or 'inactif'}")
        with contextlib.suppress(FileNotFoundError):
            ports = PORT_STATUS.read_text().strip()
            if pid or ports.startswith("Erreur"):
                print(ports)
        if backend(CURRENT) == "x11":
            xorg_60_status()
            hdmi_status()
            display = screenshot_session(status=True)
            print("Captures Batocera | " + (f"Xorg {display}" if display else "Sélection native"))
        if LOCAL_PADS.is_file():
            pads_command("status")
        if pid and WEB.is_file():
            for index, url in enumerate(WEB.read_text().splitlines()):
                host, _, web_port = url.removeprefix("https://").rpartition(":")
                if index == 0 and web_port.isdecimal() and web_port != "47990":
                    print(f"Ajouter un PC dans Moonlight · {host}:{int(web_port) - 1}")
                print(f"Appairage Moonlight : {url}/pin")
    elif cmd == "repair-batocera":
        with lock("update.lock"), lock("service.lock"):
            repair_batocera()
    elif cmd == "rollback":
        with lock("update.lock"), lock("service.lock"):
            rollback()
    elif cmd == "uninstall":
        with lock("update.lock"), lock("service.lock"):
            if HDMI_PROFILE.exists() or HDMI_STATE.exists():
                hdmi_configure(False, remember=False)
            if xorg_60_installed():
                configure_xorg_60(False)
            stop()
            sp.run(["batocera-services", "disable", "SUNSHINE"], check=True)
            SERVICE.unlink(missing_ok=True)
            print("Service supprimé. Configuration, appairages et versions conservés.")
    else:
        sys.exit(f"Usage : {SERVICE} start|stop|restart|status|check|update|auto on|auto off|"
                 "pads on|off|status|hdmi on|hdmi off|xorg-60 on|xorg-60 off|repair-batocera|rollback|uninstall")


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        # A caller such as 'status | head -1' already received what it wanted.
        sys.exit(0)
    except (OSError, ValueError, RuntimeError, sp.SubprocessError, KeyError) as error:
        sys.exit(f"Erreur : {error}")
