#!/usr/bin/env python3
"""Batocera Sunshine. Versioned code and binaries, shared config and credentials."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import assets

VERSION = "4.1.1"
FILES = ("assets.py", "manager.py", "install.sh", "SUNSHINE", "sunshine.conf.example", "worker.sh")
HOME = Path("/userdata/system")
BASE = HOME / "sunshine-test"
SERVICE = HOME / "services/SUNSHINE"
CURRENT, PREVIOUS = BASE / "current", BASE / "previous"
RELEASES = BASE / "releases"
CONF = BASE / "sunshine.conf"
X11_CONF = BASE / "sunshine-x11.conf"
LOG = BASE / "sunshine-service.log"
PID = Path("/run/batocera-sunshine.pid")
OFF, LAST = BASE / "auto.off", BASE / "last-check"
APP = "sunshine.AppImage"
VA_DIRS = ("/usr/lib64/dri", "/usr/lib/dri", "/usr/lib/va")


def backend(folder):
    # v4.0 installations only supported labwc.
    return metadata(folder).get("backend", "wlr")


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
    if mode == "x11":
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("DISPLAY", None)  # never use an SSH-forwarded display
        env.pop("XAUTHORITY", None)
        env["XDG_SESSION_TYPE"] = "x11"
        drivers = [p for p in VA_DIRS if any(Path(p).glob("*_drv_video.so"))]
        if drivers:
            env.setdefault("LIBVA_DRIVERS_PATH", os.pathsep.join(drivers))
        return env
    driver = next((p for p in VA_DIRS
                   if (Path(p) / "radeonsi_drv_video.so").is_file()), None)
    if not driver:
        raise RuntimeError("Pilote AMD VA-API radeonsi absent de Batocera.")
    return dict(env, WAYLAND_DISPLAY="wayland-0", LIBVA_DRIVER_NAME="radeonsi",
                LIBVA_DRIVERS_PATH=driver)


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


def x11_session(env, wait=False):
    """Find the local ES session and check access without changing the X server."""
    deadline = time.monotonic() + (180 if wait else 0)
    reason = "EmulationStation n'est pas encore lancé"
    while True:
        pid = sp.run(["pgrep", "-o", "-f", r"(^|/)emulationstation( |$)"],
                     capture_output=True, text=True).stdout.strip()
        if pid.isdecimal() and is_running("Xorg|X"):
            session = x11_environment(env, pid)
            try:
                query = sp.run(["xrandr", "--query"], env=session, capture_output=True,
                               timeout=5, text=True, errors="replace")
                if query.returncode == 0:
                    print(f"Xorg accessible sur {session['DISPLAY']}. Capture X11.")
                    for line in query.stdout.splitlines():
                        if " connected " in line:
                            print(line)
                    return session
                reason = f"xrandr sur {session['DISPLAY']} : {query.stderr.strip()[:300]}"
            except sp.TimeoutExpired:
                reason = "xrandr ne répond pas"
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Session Xorg inaccessible. {reason}")
        time.sleep(2)


def ensure_devices():
    # Batocera owns the kernel modules. Load them only when their nodes are missing.
    for module in ("uinput", "uhid", "fuse"):
        if not (Path("/dev") / module).exists() and shutil.which("modprobe"):
            sp.run(["modprobe", module], timeout=10)


def preflight(boot):
    if os.uname().machine != "x86_64":
        raise RuntimeError("Batocera x86_64 requis.")
    required = ("bash", "awk", "sleep", "dirname", "curl", "python3", "pgrep", "batocera-services")
    missing = [cmd for cmd in required if not shutil.which(cmd)]
    if missing:
        raise RuntimeError("Composants système absents : " + ", ".join(missing))
    # S99userservices may start before either display server or ES is ready.
    mode = backend(CURRENT) if boot else detect_backend()
    if mode == "x11" and not shutil.which("xrandr"):
        raise RuntimeError("xrandr est absent de cette image Xorg de Batocera.")
    env = environment(mode)
    if mode == "x11" and not boot:
        env = x11_session(env)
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
            result = sp.run(["vainfo", "--display", "drm", "--device", device], env=env,
                            capture_output=True, timeout=12)
            if result.returncode == 0 and re.search(rb"VAProfileH264[^\n]*VAEntrypointEncSlice",
                                                    result.stdout + result.stderr):
                break
        else:
            raise RuntimeError("vainfo ne détecte aucun encodeur H.264 AMD VA-API.")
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
    test = tmp / "probe"
    test.mkdir()
    probe = dict(env, HOME=str(test), XDG_CONFIG_HOME=str(test / ".config"), LC_ALL="C")
    installed = {}
    while True:
        result = sp.run([app, "--version"], env=library_env(app.parent, probe), cwd=test,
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


def prepare(tmp, old, local, mode, env, check=False):
    """Build a complete candidate on the same filesystem without touching the service."""
    previous = metadata(old)
    libraries = previous.pop("libraries", {})
    if previous and version(previous["integration"]) > version(VERSION):
        raise ValueError("Révision de l'intégration plus ancienne que celle installée.")
    if local:
        source = Path(local).resolve(strict=True)
        remote = {"tag": "local", "sha256": assets.sha(source)}
    else:
        source = (old or BASE) / APP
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
def lock(name):
    with (BASE / name).open("a") as f:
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
    config = X11_CONF if backend(CURRENT) == "x11" else CONF
    if not config.is_file() or not (CURRENT / APP).is_file():
        raise RuntimeError("Installation incomplète. Relance install.sh.")
    with LOG.open("ab") as log:
        proc = sp.Popen([sys.executable, "-IBu", CURRENT / "manager.py", "_boot"],
                        stdout=log, stderr=sp.STDOUT, stdin=sp.DEVNULL,
                        start_new_session=True, cwd=BASE)
    PID.write_text(f"{proc.pid} {birth(proc.pid)}\n")
    print(f"Démarrage en cours (PID {proc.pid}). Journal : {LOG}")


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
            raise RuntimeError("Sunshine ne s'est pas arrêté. Consulte le journal.")
    PID.unlink(missing_ok=True)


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
    staged = BASE / ("." + link.name + ".new")
    staged.unlink(missing_ok=True)
    staged.symlink_to(target)
    os.replace(staged, link)


def auto(enabled):
    if enabled:
        OFF.unlink(missing_ok=True)
    else:
        OFF.touch()
    print("Mises à jour automatiques " + ("activées." if enabled else "désactivées."))


def install_service(tmp, managed):
    # Only the single valid service name ever enters services/.
    SERVICE.parent.mkdir(exist_ok=True)
    if SERVICE.exists() and SERVICE.read_bytes() == (SRC / "SUNSHINE").read_bytes():
        SERVICE.chmod(0o755)
        return None
    launcher = tmp / "launcher"
    shutil.copyfile(SRC / "SUNSHINE", launcher)
    launcher.chmod(0o755)
    backup = None
    if SERVICE.exists():
        backups = BASE / "service-backups"
        backups.mkdir(exist_ok=True)
        backup = backups / f"SUNSHINE.{time.time_ns()}"
        shutil.copy2(SERVICE, backup)
        print(f"Service sauvegardé dans {backup}")
    if backup and not managed:
        # A v3 PID file in /userdata can refer to an unrelated process after reboot.
        legacy = BASE / "sunshine-service.pid"
        if legacy.is_file():
            value = legacy.read_text().strip()
            cmd = Path(f"/proc/{value}/cmdline") if value.isdecimal() else None
            if not cmd or not cmd.exists() or not any(
                    x in cmd.read_bytes().split(b"\0") for x in (bytes(SERVICE), bytes(CONF))):
                legacy.unlink()
        sp.run(["batocera-services", "stop", "SUNSHINE"], check=True)
    try:
        os.replace(launcher, SERVICE)
    except OSError:
        if backup and not managed:
            sp.run(["batocera-services", "start", "SUNSHINE"])
        raise
    return backup


def activate(tmp, candidate, old, action, no_auto):
    installing = action == "install"
    background = action == "_auto-update"
    was_running = bool(running()) and not background
    prior = PREVIOUS.resolve() if PREVIOUS.is_dir() else None
    release = old
    if candidate:
        release = RELEASES / f"build-{time.time_ns()}"
        candidate.rename(release)
    config = X11_CONF if backend(release) == "x11" else CONF
    if not config.exists():
        if config == X11_CONF:
            # Leave encoder, output and server name to Sunshine on this host.
            (tmp / "config").write_text("capture = x11\nlocale = fr\nupnp = disabled\n"
                                        "min_log_level = info\nsystem_tray = disabled\n")
        else:
            shutil.copyfile(release / "sunshine.conf.example", tmp / "config")
        os.replace(tmp / "config", config)
    if candidate and was_running:
        stop()
    backup = None
    had_service = SERVICE.exists()
    try:
        if candidate:
            select(PREVIOUS, old)
            select(CURRENT, release)
        if installing:
            backup = install_service(tmp, managed=old is not None)
            sp.run(["batocera-services", "enable", "SUNSHINE"], check=True)
        if no_auto:
            auto(False)
        LAST.touch()
        if installing or (candidate and was_running):
            start()
    except Exception:
        select(CURRENT, old)
        select(PREVIOUS, prior)
        if backup:
            shutil.copy2(backup, SERVICE)
            if not old:
                sp.run(["batocera-services", "start", "SUNSHINE"])
            elif was_running:
                start()
        elif not had_service:
            SERVICE.unlink(missing_ok=True)
        elif was_running and old:
            start()
        raise
    if candidate:
        print("Nouvelle version installée.")
        if (prior and prior.parent == RELEASES and prior not in (old, release)
                and re.fullmatch(r"build-[0-9]+", prior.name) and (prior / "version.json").is_file()):
            shutil.rmtree(prior, ignore_errors=True)


def deploy(action, local=None, no_auto=False):
    background = action == "_auto-update"
    if background and OFF.exists():
        return
    mode, env = preflight(background)
    BASE.mkdir(exist_ok=True)
    RELEASES.mkdir(exist_ok=True)
    with lock("update.lock"), tempfile.TemporaryDirectory(dir=BASE, prefix=".stage-") as work:
        try:
            (Path(work) / "link-test").symlink_to(RELEASES)
        except OSError as exc:
            raise RuntimeError("/userdata doit accepter les liens symboliques (ex. ext4).") from exc
        old = CURRENT.resolve() if CURRENT.is_dir() else None
        if not old and action != "install":
            raise RuntimeError("Installe d'abord le service.")
        candidate = prepare(Path(work), old, local, mode, env, check=action == "_check")
        if action == "_check":
            return
        with lock("service.lock"):
            if not background or not OFF.exists():
                activate(Path(work), candidate, old, action, no_auto)


def rollback():
    if not PREVIOUS.is_dir():
        raise RuntimeError("Aucune version précédente gérée.")
    old, target = CURRENT.resolve(), PREVIOUS.resolve()
    active = running()
    if active:
        stop()
    select(CURRENT, target)
    select(PREVIOUS, old)
    auto(False)
    if active:
        start()
    print("Version précédente rétablie.")


def main():
    if os.geteuid() != 0:
        raise RuntimeError("Lancer en root sur Batocera.")
    cmd, *args = sys.argv[1:] or ["help"]
    if cmd == "install":
        parser = argparse.ArgumentParser()
        parser.add_argument("--no-auto", action="store_true")
        parser.add_argument("appimage", nargs="?")
        opts = parser.parse_args(args)
        deploy(cmd, opts.appimage, opts.no_auto)
        print(f"Interface après démarrage : https://<IP-BATOCERA>:47990\nÉtat : {SERVICE} status")
    elif cmd in ("update", "check"):
        os.execlp("bash", "bash", SRC / "install.sh", "--" + cmd)
    elif cmd in ("_auto-update", "_update", "_check"):
        deploy(cmd)
    elif cmd == "_boot":
        boot()
    elif cmd == "_launch":
        ensure_devices()
        mode = backend(SRC)
        env = environment(mode)
        if mode == "x11":
            env = x11_session(env, wait=True)
        else:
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
    elif cmd == "status":
        info = metadata(CURRENT)
        print(f"Service {info['integration']} | Sunshine {info['tag']} | "
              f"Auto {'off' if OFF.exists() else 'on'} | Capture {backend(CURRENT)} | PID {running() or 'inactif'}")
        print(f"Journal : {LOG}")
    elif cmd == "rollback":
        with lock("update.lock"), lock("service.lock"):
            rollback()
    elif cmd == "uninstall":
        with lock("update.lock"), lock("service.lock"):
            stop()
            sp.run(["batocera-services", "disable", "SUNSHINE"], check=True)
            SERVICE.unlink(missing_ok=True)
            print("Service supprimé. Configuration, appairages et versions conservés.")
    else:
        sys.exit(f"Usage : {SERVICE} start|stop|restart|status|check|update|auto on|auto off|rollback|uninstall")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, sp.SubprocessError, KeyError) as error:
        sys.exit(f"Erreur : {error}")
