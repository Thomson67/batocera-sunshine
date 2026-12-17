#!/bin/bash
# Remove only this service; keep pairing state, AppImage and user config.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo 'Run as root.' >&2; exit 1; }
if [ -f /userdata/system/services/SUNSHINE ]; then
  batocera-services stop SUNSHINE || true
  batocera-services disable SUNSHINE || true
  rm -f /userdata/system/services/SUNSHINE
fi
echo 'Service removed. Sunshine AppImage, credentials, configuration and labwc settings are preserved.'
echo 'Existing virtual output stays active until labwc restart or manual removal (Ctrl+Alt+F12).'
