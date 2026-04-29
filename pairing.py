from __future__ import annotations

import asyncio
from pathlib import Path

import zigpy.config as zigpy_conf
from zigpy.device import Device
from zigpy.zcl.clusters.general import OnOff
from zigpy_znp.zigbee.application import ControllerApplication

from .port_discovery import resolve_serial_port


def describe_device(device: Device) -> str:
    return (
        f"ieee={device.ieee} nwk=0x{int(device.nwk):04x} "
        f"manufacturer={device.manufacturer!r} model={device.model!r}"
    )


def has_onoff_cluster(device: Device) -> bool:
    try:
        device.find_cluster(OnOff.cluster_id)
    except ValueError:
        return False
    return True


def matches_filter(device: Device, *, target_ieee: str | None, match_text: str) -> bool:
    if not has_onoff_cluster(device):
        return False
    if target_ieee:
        return str(device.ieee).lower() == target_ieee.lower()
    if not match_text:
        return True
    haystack = " ".join(part for part in (device.manufacturer, device.model) if part).lower()
    return match_text.lower() in haystack


def build_config(
    *,
    serial_port: str,
    database_path: str,
    baudrate: int,
    ota_enabled: bool,
) -> dict:
    return {
        zigpy_conf.CONF_DEVICE: {
            zigpy_conf.CONF_DEVICE_PATH: serial_port,
            zigpy_conf.CONF_DEVICE_BAUDRATE: baudrate,
            zigpy_conf.CONF_DEVICE_FLOW_CONTROL: None,
        },
        zigpy_conf.CONF_DATABASE: str(Path(database_path).expanduser().resolve()),
        zigpy_conf.CONF_OTA: {
            zigpy_conf.CONF_OTA_ENABLED: ota_enabled,
        },
    }


class PairListener:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[Device] = asyncio.Queue()

    def device_initialized(self, device: Device) -> None:
        if has_onoff_cluster(device):
            self.queue.put_nowait(device)


async def _pair_bulb_async(
    *,
    serial_port: str,
    database_path: str,
    match_text: str,
    target_ieee: str | None,
    baudrate: int,
    ota_enabled: bool,
    pair_timeout: int,
) -> Device:
    app = await ControllerApplication.new(
        build_config(
            serial_port=serial_port,
            database_path=database_path,
            baudrate=baudrate,
            ota_enabled=ota_enabled,
        )
    )

    try:
        devices = [
            item
            for item in app.devices.values()
            if item.ieee != app.state.node_info.ieee and has_onoff_cluster(item)
        ]
        matched = [
            item
            for item in devices
            if matches_filter(item, target_ieee=target_ieee, match_text=match_text)
        ]
        if len(matched) == 1:
            return matched[0]

        listener = PairListener()
        app.add_listener(listener)
        try:
            await app.permit(pair_timeout)
            deadline = asyncio.get_running_loop().time() + pair_timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                try:
                    candidate = await asyncio.wait_for(listener.queue.get(), remaining)
                except asyncio.TimeoutError:
                    break
                if matches_filter(candidate, target_ieee=target_ieee, match_text=match_text):
                    return candidate
            raise RuntimeError(
                "No matching bulb paired during the join window. "
                "Factory-reset the bulb and retry."
            )
        finally:
            app.remove_listener(listener)
    finally:
        await app.shutdown()


def pair_bulb(
    *,
    database_path: str,
    serial_port: str = "auto",
    match_text: str = "OSRAM",
    target_ieee: str | None = None,
    baudrate: int = 115200,
    ota_enabled: bool = False,
    pair_timeout: int = 90,
) -> str:
    resolved_port, _ = resolve_serial_port(serial_port)
    print(f"Using coordinator port: {resolved_port}")
    print(
        "Pairing mode open. Factory-reset the bulb now. "
        f"Timeout: {pair_timeout}s"
    )

    device = asyncio.run(
        _pair_bulb_async(
            serial_port=resolved_port,
            database_path=database_path,
            match_text=match_text,
            target_ieee=target_ieee,
            baudrate=baudrate,
            ota_enabled=ota_enabled,
            pair_timeout=pair_timeout,
        )
    )
    ieee = str(device.ieee)
    print("Pairing succeeded.")
    print(f"Bulb IEEE: {ieee}")
    print(f"Bulb: {describe_device(device)}")
    return ieee
