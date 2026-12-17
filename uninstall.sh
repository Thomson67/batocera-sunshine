#!/bin/bash
# Keep pairing state, configuration, backups and AppImages.
set -euo pipefail
(( EUID == 0 )) || { echo "Lancer en root sur Batocera." >&2; exit 1; }
service=/userdata/system/services/SUNSHINE
if [[ -f $service ]]; then
  if grep -Fq '/sunshine-test/current/manager.py' "$service"; then
    exec bash "$service" uninstall
  fi
  batocera-services stop SUNSHINE
  batocera-services disable SUNSHINE
  rm -f "$service"
fi
echo "Service supprimé. Configuration, appairages et AppImage conservés."
