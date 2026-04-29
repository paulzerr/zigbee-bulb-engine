from __future__ import annotations

from dataclasses import dataclass

AUTO_SERIAL_PORT = "auto"

TRUSTED_VENDOR_IDS = {
    0x0451,  # Texas Instruments
    0x10C4,  # Silicon Labs CP210x (used by Sonoff dongles)
}

TRUSTED_KEYWORDS = (
    "sonoff",
    "itead",
    "cc265",
    "cc26x",
    "texas instruments",
    "zigbee",
    "dongle",
)


@dataclass(slots=True)
class PortDiscoveryResult:
    port: str
    score: int
    trusted_match: bool
    likely_match: bool
    source: str
    raw_port: str | None = None
    description: str | None = None
    manufacturer: str | None = None
    product: str | None = None
    serial_number: str | None = None
    vid: int | None = None
    pid: int | None = None


def _format(result: PortDiscoveryResult) -> str:
    parts = [
        f"port={result.port}",
        f"score={result.score}",
        f"trusted_match={result.trusted_match}",
        f"likely_match={result.likely_match}",
        f"source={result.source}",
    ]
    if result.raw_port:
        parts.append(f"raw_port={result.raw_port!r}")
    if result.description:
        parts.append(f"description={result.description!r}")
    if result.manufacturer:
        parts.append(f"manufacturer={result.manufacturer!r}")
    if result.product:
        parts.append(f"product={result.product!r}")
    if result.serial_number:
        parts.append(f"serial_number={result.serial_number!r}")
    if result.vid is not None:
        parts.append(f"vid=0x{result.vid:04x}")
    if result.pid is not None:
        parts.append(f"pid=0x{result.pid:04x}")
    return ", ".join(parts)


def discover_dongle_ports() -> list[PortDiscoveryResult]:
    try:
        from serial.tools import list_ports
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "pyserial is required for auto serial-port discovery. Install pyserial."
        ) from exc

    results: list[PortDiscoveryResult] = []
    for port in list_ports.comports():
        text = " ".join(
            str(part).lower()
            for part in (
                port.device,
                getattr(port, "description", None),
                getattr(port, "manufacturer", None),
                getattr(port, "product", None),
            )
            if part
        )

        keyword_hits = sum(1 for keyword in TRUSTED_KEYWORDS if keyword in text)
        trusted_vid = port.vid in TRUSTED_VENDOR_IDS if port.vid is not None else False
        trusted = trusted_vid or keyword_hits > 0
        likely = trusted or "usb" in text
        score = (1000 if trusted_vid else 0) + keyword_hits * 50 + (20 if "/dev/serial/by-id" in (port.device or "") else 0)

        results.append(
            PortDiscoveryResult(
                port=port.device,
                score=score,
                trusted_match=trusted,
                likely_match=likely,
                source="pyserial",
                raw_port=port.name,
                description=getattr(port, "description", None),
                manufacturer=getattr(port, "manufacturer", None),
                product=getattr(port, "product", None),
                serial_number=getattr(port, "serial_number", None),
                vid=getattr(port, "vid", None),
                pid=getattr(port, "pid", None),
            )
        )

    results.sort(key=lambda item: (int(item.trusted_match), int(item.likely_match), item.score), reverse=True)
    return results


def resolve_serial_port(serial_port: str) -> tuple[str, PortDiscoveryResult | None]:
    normalized = serial_port.strip()
    if not normalized:
        raise RuntimeError("serial_port is required.")

    if normalized.lower() != AUTO_SERIAL_PORT:
        return normalized, None

    discovered = discover_dongle_ports()
    if not discovered:
        raise RuntimeError("Could not auto-detect a Zigbee serial port.")

    trusted = [item for item in discovered if item.trusted_match]
    if len(trusted) == 1:
        selected = trusted[0]
        print(f"Auto-selected trusted Zigbee serial port: {_format(selected)}")
        return selected.port, selected

    if len(trusted) > 1:
        raise RuntimeError(
            "Could not auto-detect a Zigbee serial port because multiple trusted "
            f"candidates were found: {', '.join(item.port for item in trusted)}"
        )

    raise RuntimeError(
        "Could not auto-detect a trusted Zigbee serial port. "
        f"Candidates: {', '.join(item.port for item in discovered)}"
    )
