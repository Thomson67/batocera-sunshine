# Batocera Sunshine — Wayland/labwc virtual display

Unofficial Sunshine service for **Batocera 43/44 Wayland (labwc)**, adapted from a working Sunshine-v3 installation with an AMD Radeon RX 9070 XT. Provides a virtual `SUNSHINE` output and allows Moonlight to stream EmulationStation even when an HDMI switch disconnects the physical display.

> Community integration, not affiliated with Sunshine or Batocera. **Validated on one specific AMD machine; another PC or GPU is not yet tested.** This service currently assumes AMD VA-API.

## What works

- Persistent Batocera service (`SUNSHINE`), survives reboot.
- Waits for Wayland/labwc and EmulationStation.
- Restores missing labwc Ctrl+Alt+F11 / Ctrl+Alt+F12 shortcuts after Batocera recreates `rc.xml`.
- Creates a virtual 1920x1080@60 Hz display, captures via Wayland WLR and uses AMD VA-API.
- Keeps Sunshine state in `/userdata/system/.config/sunshine/`.

## Requirements

- Batocera x86_64 using **Wayland / labwc** (not Xorg).
- AMD GPU with the appropriate VA-API driver at `/usr/lib64/dri/radeonsi_drv_video.so`.
- Batocera commands: `wlr-randr`, `wtype`, `python3`, `pgrep`, `batocera-services`.
- Official x86_64 Sunshine AppImage compatible with your Batocera.
- Moonlight on the receiving device and local network access.

Obtain your build from [Sunshine releases](https://github.com/SunshineStream/Sunshine/releases). Release filenames may include a version; the installer does not guess the latest AppImage filename or silently upgrade Sunshine.

## Install on another PC

Copy or clone this repository under `/userdata/system/batocera-sunshine`. On Batocera over SSH as root:

```bash
cd /userdata/system
git clone https://github.com/Thomson67/batocera-sunshine.git
cd batocera-sunshine
bash install.sh /path/to/your/Sunshine_x86_64.AppImage
```

Replace the example AppImage path with the actual downloaded file. If an AppImage is already at `/userdata/system/sunshine-test/sunshine.AppImage`, run `bash install.sh` without arguments.

The installer backs up any existing service under `/userdata/system/sunshine-test/service-backups/`, preserves `sunshine.conf`, and never overwrites pairing/credentials JSON. The service is installed as `/userdata/system/services/SUNSHINE`.

## Verify

```bash
batocera-services list | grep SUNSHINE
/userdata/system/services/SUNSHINE status
XDG_RUNTIME_DIR=/run WAYLAND_DISPLAY=wayland-0 wlr-randr
tail -60 /userdata/system/sunshine-test/sunshine-service.log
```

Startup is asynchronous. Once ready, open `https://BATOCERA_IP:47990` and pair Moonlight by PIN. If pairing fails after changing the Sunshine state directory, Sunshine Troubleshooting > Unpair All followed by pairing may resolve it; this also unpairs every other client.

## Limitations

- AMD VA-API specific; no NVIDIA/Intel compatibility claimed.
- Fixed 1080p60 virtual mode. Real HDMI output can still disconnect when the switch changes source.
- Streaming fluidity depends on compositor, GPU, network, Moonlight and encoding.
- **Automatic physical-controller priority is NOT implemented**. Use EmulationStation's manual controller order for now.
- Labwc shortcuts are added to `/userdata/system/.config/labwc/rc.xml`; a backup is created. Avoid conflicting shortcuts.
- `system_tray = disabled` avoids AppImage Qt tray issues on the tested system.
- Never commit `sunshine_state.json` or personal `sunshine.conf`.

## Update / uninstall

```bash
cd /userdata/system/batocera-sunshine
git pull
bash install.sh
```

```bash
bash uninstall.sh
```

Uninstallation leaves credentials, config, AppImage and labwc settings intact. Service backups live outside `services/` to prevent Batocera invalid-name warnings.

## Credits

Sunshine: https://github.com/SunshineStream/Sunshine

Batocera: https://batocera.org/
