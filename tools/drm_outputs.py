"""Read-only DRM inventory and matching for a disconnected Xorg desktop."""
from dataclasses import dataclass
from pathlib import Path
import re


@dataclass(frozen=True)
class Output:
    path: Path
    connector: str
    bdf: str
    driver: str
    connected: bool
    edid: bytes
    enabled: bool
    connector_id: int | None


def outputs(root=Path("/sys/class/drm")) -> list[Output]:
    """Return external, non-MST ports on supported PCI graphics devices."""
    result = []
    for path in sorted(root.glob("card*-*")):
        port = re.fullmatch(r"(card\d+)-((?:HDMI-A|DP)-[1-9]\d*)", path.name)
        if not port:
            continue
        gpu = (root / port[1] / "device").resolve()
        driver = (gpu / "driver").resolve().name
        if driver not in ("amdgpu", "i915", "xe", "nouveau") or not re.fullmatch(
                r"[a-f0-9]{4}:[a-f0-9]{2}:[a-f0-9]{2}\.[0-7]", gpu.name):
            continue
        status = (path / "status").read_text().strip()
        enabled = (path / "enabled").read_text().strip()
        if status not in ("connected", "disconnected") or enabled not in ("enabled", "disabled"):
            raise RuntimeError(f"État DRM indéterminé pour {path.name}.")
        try:
            identifier = (path / "connector_id").read_text().strip()
        except FileNotFoundError:
            identifier = None
        if identifier is not None and not re.fullmatch(r"[1-9][0-9]{0,9}", identifier):
            raise RuntimeError(f"Identifiant DRM invalide pour {path.name}.")
        result.append(Output(path, port[2], gpu.name, driver, status == "connected",
                             (path / "edid").read_bytes(), enabled == "enabled",
                             int(identifier) if identifier else None))
    return result


@dataclass
class _XOutput:
    name: str
    primary: bool
    retained: bool
    connector_id: int | None = None
    has_path: bool = False


def _disconnected(report):
    """Parse LC_ALL=C xrandr --query or --prop, including non-candidate ports."""
    lines = report.splitlines()
    screen = lines and re.match(r"Screen 0: .*current ([1-9]\d*) x ([1-9]\d*),", lines[0])
    if not screen:
        raise RuntimeError("Écran Xorg indéterminé.")
    desktop = f"{screen[1]}x{screen[2]}"
    ports = {}
    current = None
    for line in lines[1:]:
        if not line.strip():
            continue
        if line[0].isspace():
            if line.lstrip().startswith("CONNECTOR_ID:"):
                prop = re.fullmatch(r"\s+CONNECTOR_ID:\s*([1-9][0-9]{0,9})\s*", line)
                if not prop or current is None or current.connector_id is not None:
                    raise RuntimeError("Identifiant Xorg indéterminé.")
                current.connector_id = int(prop[1])
            elif current and line.lstrip().startswith("PATH:"):
                # The DRM PATH property identifies DP MST branches, even
                # when the X driver happens to assign a plain DP-N name.
                current.has_path = True
            continue
        # A switch can drop the EDID while Xorg keeps the last CRTC active.
        match = re.fullmatch(
            r"(\S+) disconnected( primary)?(?: (\d+x\d+)\+0\+0"
            r" \(normal left inverted right x axis y axis\) 0mm x 0mm|(?: \([^)]*\))?)\s*", line)
        if not match or match[1] in ports or (match[3] and match[3] != desktop):
            raise RuntimeError(f"Sortie active ou état Xorg inattendu. {line}")
        current = _XOutput(match[1], bool(match[2]), bool(match[3]))
        ports[current.name] = current
    return ports


def choose(outputs: list[Output], xrandr_report: str,
           preferred: tuple[str, str] | None = None) -> tuple[Output, str]:
    """Pick a unique pair or raise RuntimeError. A saved preference is binding."""
    if any(p.connected or p.edid for p in outputs):
        raise RuntimeError("Écran détecté par le pilote. Affichage préservé.")
    ports = _disconnected(xrandr_report)
    multi_gpu = len({p.bdf for p in outputs}) > 1
    retained = sum(x.retained for x in ports.values())
    if retained > 1 or retained != sum(p.enabled for p in outputs):
        raise RuntimeError("Sorties conservées incohérentes entre Xorg et DRM.")

    choices = []
    for x in ports.values():
        name = re.fullmatch(r"(HDMI-A|HDMI|DP|DisplayPort)-?(\d+)", x.name)
        if not name or x.has_path or (retained and not x.retained):
            continue
        family = "HDMI-A" if name[1].startswith("HDMI") else "DP"
        candidates = [p for p in outputs if re.fullmatch(family + r"-[1-9]\d*", p.connector)]
        # IDs are local to each GPU. Never guess between identical IDs or
        # disregard an explicit ID mismatch by falling back to name matching.
        if x.connector_id is not None and any(p.connector_id is not None for p in candidates):
            if len({p.bdf for p in candidates}) > 1 and any(p.connector_id is None for p in candidates):
                # Another GPU may have the same ID. Missing data cannot rule it out.
                continue
            candidates = [p for p in candidates if p.connector_id == x.connector_id]
        else:
            if multi_gpu and preferred is None:
                continue
            # Some DDX drivers number from zero, e.g. HDMI-A-0 and DP-0.
            base = int(name[1] + "-0" in ports or name[1] + "0" in ports)
            connector = f"{family}-{int(name[2]) + base}"
            candidates = [p for p in candidates if p.connector == connector]
        if len(candidates) != 1:
            continue
        port = candidates[0]
        if x.retained != port.enabled or (preferred is not None and preferred != (port.bdf, port.connector)):
            continue
        if any(other == port for _, other, _ in choices):
            raise RuntimeError("Plusieurs sorties Xorg pour un même connecteur DRM.")
        rank = (not x.primary, family != "HDMI-A", port.bdf, int(port.connector.rsplit("-", 1)[1]))
        choices.append((rank, port, x.name))
    if not choices:
        raise RuntimeError("Aucune correspondance fiable entre les sorties DRM et Xorg.")
    _, port, name = min(choices, key=lambda item: item[0])
    return port, name
