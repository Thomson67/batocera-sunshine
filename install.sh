#!/bin/bash
# Install or update this Batocera Sunshine service from a checked-out project.
set -euo pipefail

BASE=/userdata/system/sunshine-test
SERVICES=/userdata/system/services
SERVICE="$SERVICES/SUNSHINE"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$BASE/sunshine.AppImage"

usage() {
  cat <<'HELP'
Usage:
  bash install.sh /path/to/Sunshine_x86_64.AppImage
  bash install.sh                 # if /userdata/system/sunshine-test/sunshine.AppImage already exists

This installs the tested Batocera 43/44 labwc virtual-output service.
It does NOT download a Sunshine build automatically, overwrite credentials,
or install upstream Sunshine into the Batocera root filesystem.
HELP
}

if [ "${1:-}" = --help ] || [ "${1:-}" = -h ]; then usage; exit 0; fi
if [ "$(id -u)" -ne 0 ]; then echo 'Run as root on Batocera.' >&2; exit 1; fi
if [ ! -f "$SOURCE_DIR/SUNSHINE" ]; then echo 'Missing service source.' >&2; exit 1; fi
for cmd in wlr-randr wtype python3 pgrep batocera-services; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "Missing required Batocera command: $cmd" >&2; exit 1; }
done
if [ ! -e /userdata/system/.config/labwc/rc.xml ]; then
  echo 'Missing labwc/rc.xml. This script currently supports Batocera Wayland/labwc, not Xorg.' >&2
  exit 1
fi

mkdir -p "$BASE" "$SERVICES" "$BASE/service-backups"
if [ -n "${1:-}" ]; then
  [ -f "$1" ] || { echo "No AppImage at: $1" >&2; exit 1; }
  if [ "$(readlink -f "$1")" != "$(readlink -f "$APP")" ]; then
    cp -- "$1" "$APP"
  fi
fi
[ -s "$APP" ] || { echo "Missing $APP. Provide an official x86_64 Sunshine AppImage path." >&2; exit 1; }
chmod +x "$APP"
if [ ! -f "$BASE/sunshine.conf" ]; then
  cp -- "$SOURCE_DIR/sunshine.conf.example" "$BASE/sunshine.conf"
  echo "Created $BASE/sunshine.conf"
else
  echo 'Keeping existing sunshine.conf unchanged.'
fi

bash -n "$SOURCE_DIR/SUNSHINE"
if [ -f "$SERVICE" ]; then
  batocera-services stop SUNSHINE || true
  backup="$BASE/service-backups/SUNSHINE.$(date +%Y%m%d-%H%M%S)"
  cp -p -- "$SERVICE" "$backup"
  echo "Saved existing service as $backup"
fi
install -m 755 "$SOURCE_DIR/SUNSHINE" "$SERVICE"

batocera-services enable SUNSHINE
batocera-services start SUNSHINE
cat <<'HELP'

Installed. Sunshine startup is asynchronous: check status and log:
  /userdata/system/services/SUNSHINE status
  tail -50 /userdata/system/sunshine-test/sunshine-service.log

Web UI: https://BATOCERA_IP:47990
Use Moonlight to pair after the service actually initializes.
When no HDMI display is attached, the SUNSHINE virtual output is 1920x1080@60.
HELP
