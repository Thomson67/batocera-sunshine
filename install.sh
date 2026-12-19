#!/bin/bash
# Installer entry point. The same code downloads the next integration on update.
set -euo pipefail

case ${1:-} in
  -h|--help)
    echo "Usage: bash install.sh [--local] [--no-auto] [--xorg-60] [/chemin/vers/Sunshine.AppImage]"
    echo "--local en premier pour installer les scripts depuis une copie du dépôt."
    echo "La gestion de l’affichage sans écran est automatique sous Xorg et labwc."
    echo "Les ports TCP et UDP sont vérifiés à l’installation et à chaque démarrage."
    echo "Pour voir les ports retenus, lance /userdata/system/services/SUNSHINE status."
    echo "--xorg-60 ajoute -fakescreenfps 60 au démarrage de Xorg via /boot/postshare.sh."
    echo "Redémarrage de Batocera nécessaire pour appliquer cette option."
    exit 0 ;;
esac
(( EUID == 0 )) || { echo "Lancer en root sur Batocera." >&2; exit 1; }
for cmd in python3 curl batocera-services; do
  command -v "$cmd" >/dev/null || { echo "Composant Batocera absent : $cmd" >&2; exit 1; }
done
if [[ ${1:-} == --local ]]; then
  shift
  exec python3 -IBu "$(dirname "$0")/manager.py" install "$@"
fi

# Always use one HTTPS snapshot of main. Do not mix individual CDN revisions,
# follow archive links, extract arbitrary paths or run a partially received file.
exec python3 -IBu - "$@" <<'PY'
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

url = "https://codeload.github.com/Thomson67/batocera-sunshine/tar.gz/refs/heads/main"
files = ("manager.py", "assets.py", "worker.sh", "SUNSHINE", "sunshine.conf.example", "install.sh",
         "tools/headless_x11.py", "tools/drm_outputs.py", "tools/fallback_edid.py", "tools/local_pads.py",
         "tools/x11_screenshot.py", "tools/ports.py", "tools/mdns.py")
args = sys.argv[1:]
action = "install"
if args and args[0] in ("--update", "--auto-update", "--check"):
    action = "_" + args.pop(0)[2:]

try:
    with tempfile.TemporaryDirectory(prefix="sunshine-src-") as work:
        root = Path(work)
        archive = root / "main.tar.gz"
        subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                        "--connect-timeout", "5", "--max-time", "25", "--max-filesize", "4194304",
                        "-o", str(archive), url], check=True)
        with tarfile.open(archive, "r:gz") as package:
            for name in files:
                item = package.getmember("batocera-sunshine-main/" + name)
                if not item.isfile() or not 0 < item.size <= 262144:
                    raise ValueError(f"Fichier invalide dans le dépôt : {name}")
                (root / name).parent.mkdir(exist_ok=True)
                with package.extractfile(item) as src, (root / name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        sys.exit(subprocess.call([sys.executable, "-IBu", root / "manager.py", action, *args]))
except (OSError, EOFError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError) as exc:
    sys.exit(f"Impossible de récupérer batocera-sunshine : {exc}")
PY
