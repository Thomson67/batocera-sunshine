#!/bin/bash
# Keep pairing state, configuration, backups and AppImages.
set -euo pipefail
(( EUID == 0 )) || { echo "Lancer en root sur Batocera." >&2; exit 1; }
service=/userdata/system/services/SUNSHINE
if [[ -f $service && ! -L $service ]]; then
  if grep -Eq '^exec python3 -IBu /userdata/system/sunshine(-test)?/current/manager\.py "\$@"$' "$service"; then
    exec bash "$service" uninstall
  fi
elif [[ ! -e $service && ! -L $service ]]; then
  echo "Service déjà absent."
  exit 0
fi
echo "Lanceur SUNSHINE non reconnu. Fichier conservé." >&2
exit 1
