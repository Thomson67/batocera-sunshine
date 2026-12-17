"""Route the native Batocera capture and its hotkeys to the streamed Xorg desktop."""
import os
from pathlib import Path
import re
import shlex
import subprocess as sp
import tempfile


TARGET = Path("/usr/bin/batocera-screenshot")
MOUNTS = Path("/proc/self/mountinfo")
SELECTOR = b"export DISPLAY=$(getLocalXDisplay)\n"
MARK = b"# batocera-sunshine Xorg capture "
DISPLAY = re.compile(rb":[0-9]+(?:\.[0-9]+)?")


def render(script, env):
    """Adjust only the known X11 selector. Keep Batocera's arguments and flash."""
    display = os.fsencode(env.get("DISPLAY", ""))
    if (not DISPLAY.fullmatch(display) or not script.startswith((b"#!/bin/sh\n", b"#!/bin/bash\n"))
            or b"\0" in script or MARK in script or b"x11grab" not in script
            or script.splitlines(keepends=True).count(SELECTOR) != 1
            or SELECTOR not in script[:512] or script.count(b"getLocalXDisplay") != 1):
        return None
    lines = [MARK + display, b"export DISPLAY=" + display]
    auth = env.get("XAUTHORITY")
    if auth and os.path.isabs(auth) and Path(auth).is_file():
        lines.append(b"export XAUTHORITY=" + os.fsencode(shlex.quote(auth)))
    return script.replace(SELECTOR, b"\n".join(lines) + b"\n", 1)


def mounted():
    # ismount() does not reliably identify a bind on an individual file.
    with MOUNTS.open("rb") as stream:
        return any(row.split()[4:5] == [bytes(TARGET)] for row in stream)


def owned(runtime):
    """Return the bound display only for this service's own private file."""
    copy = runtime / TARGET.name
    if (copy.is_symlink() or not copy.is_file() or TARGET.is_symlink()
            or not TARGET.is_file() or not copy.samefile(TARGET) or not mounted()):
        return None
    with copy.open("rb") as stream:
        for line in stream.read(1024).splitlines():
            if line.startswith(MARK) and DISPLAY.fullmatch(line[len(MARK):]):
                return line[len(MARK):].decode()
    return None


def command(*args):
    sp.run(args, stdin=sp.DEVNULL, capture_output=True, timeout=5, check=True)


def detach(runtime):
    if not owned(runtime):
        return
    try:
        command("umount", TARGET)
    except sp.CalledProcessError:
        # A timed capture may still have the private copy open.
        if owned(runtime):
            command("umount", "-l", TARGET)
    if owned(runtime):
        raise RuntimeError("La capture Xorg est encore montée.")


def configure(runtime, env=None):
    """An empty session removes our mount. Never modify /usr or another mount."""
    if (runtime.is_symlink() or runtime.stat().st_uid != os.geteuid()
            or runtime.stat().st_mode & 0o077):
        return
    copy = runtime / TARGET.name
    if copy.is_symlink() or TARGET.is_symlink() or not TARGET.is_file():
        return
    if mounted():
        detach(runtime)
        if mounted():
            return
    if copy.exists():
        if not copy.is_file() or copy.stat().st_size > 131072 or MARK not in copy.read_bytes()[:1024]:
            return
        copy.unlink()
    if env is None or os.statvfs(runtime).f_flag & getattr(os, "ST_NOEXEC", 8):
        return
    if not os.access(TARGET, os.X_OK) or TARGET.stat().st_size > 65536:
        return
    script = render(TARGET.read_bytes(), env)
    if script is None:
        return
    with tempfile.TemporaryDirectory(dir=runtime) as work:
        staged = Path(work) / TARGET.name
        staged.write_bytes(script)
        staged.chmod(TARGET.stat().st_mode & 0o755)
        command("bash" if script.startswith(b"#!/bin/bash\n") else "sh", "-n", staged)
        if TARGET.is_symlink() or mounted():
            return
        staged.replace(copy)
    try:
        command("mount", "--bind", copy, TARGET)
        if not owned(runtime) or not os.access(TARGET, os.X_OK):
            raise RuntimeError("Montage de la capture Xorg non confirmé.")
    except (OSError, sp.SubprocessError, RuntimeError):
        detach(runtime)
        if not mounted():
            copy.unlink(missing_ok=True)
        raise
