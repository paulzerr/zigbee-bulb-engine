from __future__ import annotations

import argparse
import asyncio
import glob
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import zigpy.config as zigpy_conf
import zigpy.types as t
import zigpy.zdo
import zigpy.zdo.types as zdo_types
from zigpy.device import Device
from zigpy.zcl.clusters.general import LevelControl, OnOff
from zigpy.zcl.clusters.lighting import Color
from zigpy_znp.zigbee.application import ControllerApplication

TRUSTED_VENDOR_IDS = {
    0x0451,  # Texas Instruments
    0x10C4,  # Silicon Labs CP210x used by many Sonoff sticks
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
class PortCandidate:
    port: str
    score: int
    trusted: bool
    likely: bool
    description: str | None = None
    manufacturer: str | None = None
    product: str | None = None
    vid: int | None = None
    pid: int | None = None


class PairListener:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[Device] = asyncio.Queue()

    def device_initialized(self, device: Device) -> None:
        if has_onoff_cluster(device):
            self.queue.put_nowait(device)


def add_common_radio_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--serial-port", default="auto", help="Serial path or 'auto'.")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--database-path", required=True)
    parser.add_argument(
        "--ota-enabled",
        action="store_true",
        help="Enable OTA providers (disabled by default for provisioning stability).",
    )


def normalize_ieee(value: str) -> str:
    return value.strip().lower()


def has_onoff_cluster(device: Device) -> bool:
    try:
        device.find_cluster(OnOff.cluster_id)
    except ValueError:
        return False
    return True


def format_device(device: Device) -> str:
    return (
        f"ieee={device.ieee} nwk=0x{int(device.nwk):04x} "
        f"manufacturer={device.manufacturer!r} model={device.model!r}"
    )


def build_zigpy_config(
    *,
    serial_port: str,
    database_path: str,
    baudrate: int,
    ota_enabled: bool,
) -> dict[str, Any]:
    resolved_db_path = Path(database_path).expanduser().resolve()
    resolved_db_path.parent.mkdir(parents=True, exist_ok=True)

    return {
        zigpy_conf.CONF_DEVICE: {
            zigpy_conf.CONF_DEVICE_PATH: serial_port,
            zigpy_conf.CONF_DEVICE_BAUDRATE: baudrate,
            zigpy_conf.CONF_DEVICE_FLOW_CONTROL: None,
        },
        zigpy_conf.CONF_DATABASE: str(resolved_db_path),
        zigpy_conf.CONF_OTA: {
            zigpy_conf.CONF_OTA_ENABLED: ota_enabled,
        },
    }


def discover_ports() -> list[PortCandidate]:
    from serial.tools import list_ports

    candidates: list[PortCandidate] = []
    for port in list_ports.comports():
        parts = (
            port.device,
            getattr(port, "description", None),
            getattr(port, "manufacturer", None),
            getattr(port, "product", None),
        )
        text = " ".join(str(part).lower() for part in parts if part)
        trusted_vid = port.vid in TRUSTED_VENDOR_IDS if port.vid is not None else False
        keyword_hits = sum(1 for kw in TRUSTED_KEYWORDS if kw in text)
        trusted = trusted_vid or keyword_hits > 0
        likely = trusted or "usb" in text
        score = (1000 if trusted_vid else 0) + keyword_hits * 50
        if "/dev/serial/by-id" in (port.device or ""):
            score += 20

        candidates.append(
            PortCandidate(
                port=port.device,
                score=score,
                trusted=trusted,
                likely=likely,
                description=getattr(port, "description", None),
                manufacturer=getattr(port, "manufacturer", None),
                product=getattr(port, "product", None),
                vid=getattr(port, "vid", None),
                pid=getattr(port, "pid", None),
            )
        )

    candidates.sort(
        key=lambda item: (int(item.trusted), int(item.likely), item.score),
        reverse=True,
    )
    return candidates


def resolve_serial_port(serial_port: str, serial_glob: str | None = None) -> str:
    if serial_port and serial_port.strip().lower() != "auto":
        return serial_port.strip()

    if serial_glob:
        matches = sorted(glob.glob(serial_glob))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise RuntimeError(
                f"serial_glob matched more than one port: {', '.join(matches)}"
            )

    by_id_matches = sorted(glob.glob("/dev/serial/by-id/*"))
    filtered = [
        path
        for path in by_id_matches
        if any(keyword in path.lower() for keyword in TRUSTED_KEYWORDS)
    ]
    if len(filtered) == 1:
        return filtered[0]
    if len(filtered) > 1:
        raise RuntimeError(
            "Multiple /dev/serial/by-id matches found. "
            f"Set --serial-port explicitly. Matches: {', '.join(filtered)}"
        )

    candidates = discover_ports()
    if not candidates:
        raise RuntimeError("No serial ports found.")

    trusted = [candidate for candidate in candidates if candidate.trusted]
    if len(trusted) == 1:
        return trusted[0].port
    if len(trusted) > 1:
        raise RuntimeError(
            "Multiple trusted serial ports found. Set --serial-port explicitly. "
            f"Matches: {', '.join(item.port for item in trusted)}"
        )

    raise RuntimeError(
        "No trusted Zigbee serial port found. "
        f"Candidates: {', '.join(item.port for item in candidates)}"
    )


def read_inventory(path: str) -> dict[str, Any]:
    inventory_path = Path(path).expanduser().resolve()
    if not inventory_path.exists():
        return {"bulbs": []}
    content = json.loads(inventory_path.read_text(encoding="utf-8"))
    if not isinstance(content, dict) or "bulbs" not in content:
        raise RuntimeError(f"Invalid inventory format in {inventory_path}")
    if not isinstance(content["bulbs"], list):
        raise RuntimeError(f"Invalid bulbs list in {inventory_path}")
    return content


def write_inventory(path: str, data: dict[str, Any]) -> None:
    inventory_path = Path(path).expanduser().resolve()
    inventory_path.parent.mkdir(parents=True, exist_ok=True)

    bulbs = data.get("bulbs", [])
    bulbs.sort(key=lambda item: item.get("label", ""))
    with inventory_path.open("w", encoding="utf-8") as handle:
        json.dump({"bulbs": bulbs}, handle, indent=2)
        handle.write("\n")


def find_device_by_ieee(app: ControllerApplication, ieee: str) -> Device | None:
    normalized = normalize_ieee(ieee)
    for device in app.devices.values():
        if device.ieee == app.state.node_info.ieee:
            continue
        if normalize_ieee(str(device.ieee)) == normalized:
            return device
    return None


async def request_nwk_address_refresh(
    app: ControllerApplication,
    ieee: str,
    *,
    attempts: int = 2,
    wait_per_attempt_seconds: float = 1.5,
) -> Device | None:
    """Ask the mesh to refresh the target device's NWK address by IEEE."""
    normalized = normalize_ieee(ieee)

    try:
        target_ieee = t.EUI64.convert(normalized)
    except Exception:
        return find_device_by_ieee(app, normalized)

    for _ in range(max(1, attempts)):
        await zigpy.zdo.broadcast(
            app=app,
            command=zdo_types.ZDOCmd.NWK_addr_req,
            grpid=None,
            radius=0,
            IEEEAddrOfInterest=target_ieee,
            RequestType=zdo_types.AddrRequestType.Single,
            StartIndex=0,
        )

        deadline = time.monotonic() + max(0.1, wait_per_attempt_seconds)
        while time.monotonic() < deadline:
            device = find_device_by_ieee(app, normalized)
            if device is not None:
                return device
            await asyncio.sleep(0.15)

    return find_device_by_ieee(app, normalized)


async def ensure_initialized(device: Device, timeout_seconds: float = 30.0) -> None:
    init_task = device.schedule_initialize()
    if init_task is not None:
        await asyncio.wait_for(init_task, timeout_seconds)
    if not device.is_initialized:
        raise RuntimeError(f"Device failed initialization: {format_device(device)}")


async def probe_onoff(device: Device, timeout_seconds: float = 10.0) -> bool:
    if not has_onoff_cluster(device):
        return False
    try:
        cluster = device.find_cluster(OnOff.cluster_id)
        await asyncio.wait_for(
            cluster.read_attributes(["on_off"], allow_cache=False),
            timeout_seconds,
        )
        return True
    except Exception:
        return False


async def set_onoff(
    device: Device,
    *,
    on: bool,
    transition_seconds: float | None = None,
    brightness: int | None = None,
    hue: int | None = None,
    saturation: int | None = None,
    fast: bool = True,
) -> None:
    expect_reply = not fast

    if on:
        await device.find_cluster(OnOff.cluster_id).on(expect_reply=expect_reply)
        if brightness is not None:
            level_cluster = device.find_cluster(LevelControl.cluster_id)
            await level_cluster.move_to_level_with_on_off(
                level=brightness,
                transition_time=_transition_tenths(transition_seconds),
                expect_reply=expect_reply,
            )
        if hue is not None and saturation is not None:
            color_cluster = device.find_cluster(Color.cluster_id)
            await color_cluster.move_to_hue_and_saturation(
                hue=hue,
                saturation=saturation,
                transition_time=_transition_tenths(transition_seconds),
                expect_reply=expect_reply,
            )
        return

    if transition_seconds is not None:
        try:
            level_cluster = device.find_cluster(LevelControl.cluster_id)
        except ValueError:
            level_cluster = None
        if level_cluster is not None:
            await level_cluster.move_to_level_with_on_off(
                level=0,
                transition_time=_transition_tenths(transition_seconds),
                expect_reply=expect_reply,
            )
            return

    await device.find_cluster(OnOff.cluster_id).off(expect_reply=expect_reply)


def _transition_tenths(seconds: float | None) -> int | None:
    if seconds is None:
        return None
    if seconds <= 0:
        return 1
    return max(1, round(seconds * 10))


def build_logger(log_dir: str) -> logging.Logger:
    directory = Path(log_dir).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    logfile = directory / f"study_{_timestamp()}.log"

    logger = logging.getLogger(f"zigbee-study-{os.getpid()}")
    logger.setLevel(logging.INFO)

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")

    file_handler = logging.FileHandler(logfile, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    logger.info("Log file: %s", logfile)
    return logger


def _timestamp() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d_%H%M%S")
