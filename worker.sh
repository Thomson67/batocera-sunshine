#!/bin/bash
# The manager sets the environment and redirects this worker's log.
set -eu
APP="$(dirname "$0")/sunshine.AppImage"
CONF=/userdata/system/sunshine-test/sunshine.conf
RC="$XDG_CONFIG_HOME/labwc/rc.xml"

log() { printf '[%(%Y-%m-%dT%H:%M:%S%z)T] %s\n' -1 "$*"; }
fail() { log "$*" >&2; exit 1; }

log "Starting worker HOME=$HOME XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
if [[ ${1:-} == x11 ]]; then
  CONF=/userdata/system/sunshine-test/sunshine-x11.conf
  [[ -x $APP && -f $CONF ]] || fail "Missing executable $APP or configuration $CONF"
  log "Launching Sunshine (Xorg, DISPLAY=$DISPLAY)"
  exec "$APP" "$CONF"
fi

[[ -x $APP && -f $CONF ]] || fail "Missing executable $APP or configuration $CONF"
for ((i=0; i<90; i++)); do
  if [[ -S $XDG_RUNTIME_DIR/$WAYLAND_DISPLAY ]] && pgrep -x labwc >/dev/null &&
      wlr-randr >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
((i < 90)) || fail "Wayland compositor not ready"

# Linux truncates the process name to 15 characters. Match the command instead.
for ((i=0; i<60; i++)); do
  pgrep -f '(^|/)emulationstation( |$)' >/dev/null && break
  sleep 2
done
log "EmulationStation check finished, inspecting labwc keybinds"

# Batocera copies a fresh rc.xml at boot. Validate both keys before any edit.
changed=$(python3 - "$RC" <<'PY'
import os, pathlib, shutil, sys, tempfile, xml.etree.ElementTree as ET

path = pathlib.Path(sys.argv[1])
original = path.read_bytes()
root = ET.fromstring(original)
if root.tag != 'labwc_config' or len(root.findall('keyboard')) != 1:
    raise SystemExit('Expected one labwc keyboard section, rc.xml unchanged')

missing = []
for key, name in [('C-A-F11', 'VirtualOutputAdd'), ('C-A-F12', 'VirtualOutputRemove')]:
    found = False
    for binding in root.findall('keyboard/keybind'):
        combo = binding.get('key') or binding.findtext('key', '')
        if set(combo.strip().upper().split('-')) != set(key.split('-')):
            continue
        actions = binding.findall('action')
        if (len(actions) != 1 or actions[0].get('name') != name
                or actions[0].get('output_name') != 'SUNSHINE'):
            raise SystemExit(f'Conflicting {key} shortcut in {path}, rc.xml unchanged')
        found = True
    if not found:
        missing.append(f'  <keybind key="{key}"><action name="{name}" output_name="SUNSHINE" /></keybind>\n  ')

if missing:
    if original.count(b'</keyboard>') != 1:
        raise SystemExit('Ambiguous labwc keyboard section, rc.xml unchanged')
    updated = original.replace(b'</keyboard>', ''.join(missing).encode() + b'</keyboard>')
    ET.fromstring(updated)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(updated)
    try:
        if path.read_bytes() != original:
            raise SystemExit('rc.xml changed during startup, retry the service')
        shutil.copymode(path, tmp.name)
        shutil.copy2(path, str(path) + '.bak-sunshine-service')
        os.replace(tmp.name, path)
    finally:
        pathlib.Path(tmp.name).unlink(missing_ok=True)
    print('changed')
PY
)
if [[ $changed == changed ]]; then
  log "Restored SUNSHINE shortcuts, reloading labwc"
  labwc_pid=$(pgrep -o -x labwc) || fail "labwc stopped"
  kill -HUP "$labwc_pid"
  sleep 2
fi

# Only the enabled SUNSHINE block counts, even if HDMI is also at 1080p60.
output_state() {
  local outputs
  outputs=$(LC_ALL=C wlr-randr 2>/dev/null) || { echo unavailable; return; }
  awk '
    /^[^[:space:]]/ {
        target = ($1 == "SUNSHINE")
        if (target) { seen = 1; headless = ($0 ~ /^SUNSHINE[[:space:]]+"Headless output/) }
    }
    target && $1 == "Enabled:" && $2 == "yes" { enabled = 1 }
    target && $1 == "1920x1080" && $2 == "px," && $3 == 60 && $4 == "Hz" && /current/ { mode = 1 }
    END {
        if (!seen) print "absent"
        else if (!headless) print "conflict"
        else if (enabled && mode) print "ready"
        else print "configure"
    }' <<< "$outputs"
}

stable=0
requested=0
for ((i=0; i<45; i++)); do
  state=$(output_state)
  if [[ $state == ready ]]; then
    stable=$((stable + 1))
    ((stable < 4)) || break
  else
    stable=0
    case $state in
      absent)
        if ((requested == 0)); then
          log "Creating headless output"
          wtype -M ctrl -M alt -k F11 -m alt -m ctrl
          requested=1
        fi ;;
      configure) wlr-randr --output SUNSHINE --on --custom-mode 1920x1080@60Hz || true ;;
      conflict) fail "SUNSHINE already names a different display" ;;
    esac
  fi
  sleep 1
done
if ((stable < 4)); then
  wlr-randr || true
  fail "SUNSHINE output unavailable or unstable"
fi
sleep 5
[[ $(output_state) == ready ]] || fail "SUNSHINE output lost during startup"
log "Wayland output ready"
wlr-randr
log "Launching Sunshine"
exec "$APP" "$CONF"
