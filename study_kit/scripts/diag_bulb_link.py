#!/usr/bin/env python3
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from zigpy.exceptions import DeliveryError
from zigpy.device import Device
from zigpy_znp.zigbee.application import ControllerApplication

from _common import (
    build_zigpy_config,
    ensure_initialized,
    find_device_by_ieee,
    format_device,
    normalize_ieee,
    probe_onoff,
    read_inventory,
    resolve_serial_port,
    set_onoff,
)

# =========================
# User Parameters (edit me)
# =========================
SERIAL_PORT = "auto"
SERIAL_GLOB = "/dev/serial/by-id/*Sonoff*Zigbee*"
DATABASE_PATH = "~/zigbee_sleep_study/golden/zigpy.db"
INVENTORY_PATH = "~/zigbee_sleep_study/golden/bulbs.json"

# Pick target by label or IEEE.
TARGET_LABEL = "BULB-L16"
TARGET_IEEE = None

BAUDRATE = 115200
OTA_ENABLED = False

# Diagnostic behavior
OBSERVE_SECONDS = 45
PROMPT_POWER_CYCLE_DURING_OBSERVE = True
COMMAND_ATTEMPTS = 6
COMMAND_ATTEMPT_DELAY_SECONDS = 2.0
TRANSITION_SECONDS = 0.2
PROBE_TIMEOUT_SECONDS = 12.0


class DiagListener:
    def __init__(self, target_ieee: str) -> None:
        self.target_ieee = normalize_ieee(target_ieee)
        self.join_events: list[tuple[str, int]] = []
        self.leave_events: list[tuple[str, int]] = []
        self.msg_events: int = 0

    def _stamp(self) -> str:
        return datetime.now(UTC).strftime("%H:%M:%S")

    def _is_target(self, device: Device) -> bool:
        return normalize_ieee(str(device.ieee)) == self.target_ieee

    def device_joined(self, device: Device) -> None:
        if not self._is_target(device):
            return
        self.join_events.append((self._stamp(), int(device.nwk)))
        print(f"[event] {self._stamp()} device_joined nwk=0x{int(device.nwk):04x}")

    def device_left(self, device: Device) -> None:
        if not self._is_target(device):
            return
        self.leave_events.append((self._stamp(), int(device.nwk)))
        print(f"[event] {self._stamp()} device_left nwk=0x{int(device.nwk):04x}")

    def raw_device_initialized(self, device: Device) -> None:
        if not self._is_target(device):
            return
        print(f"[event] {self._stamp()} raw_device_initialized nwk=0x{int(device.nwk):04x}")

    def device_initialized(self, device: Device) -> None:
        if not self._is_target(device):
            return
        print(f"[event] {self._stamp()} device_initialized nwk=0x{int(device.nwk):04x}")

    def handle_message(
        self,
        device: Device,
        profile_id: int,
        cluster_id: int,
        src_ep: int,
        dst_ep: int,
        data: bytes,
    ) -> None:
        if not self._is_target(device):
            return
        self.msg_events += 1
        if self.msg_events <= 10:
            print(
                "[event] "
                f"{self._stamp()} message nwk=0x{int(device.nwk):04x} "
                f"profile=0x{int(profile_id):04x} cluster=0x{int(cluster_id):04x} "
                f"src_ep={src_ep} dst_ep={dst_ep} bytes={len(data)}"
            )


def _epoch_to_iso(value: float | None) -> str:
    if value is None:
        return "None"
    dt = datetime.fromtimestamp(value, UTC)
    age = datetime.now(UTC).timestamp() - value
    return f"{dt.isoformat()} (age={age:.1f}s)"


def _device_report(device: Device) -> str:
    lines = [
        f"ieee={device.ieee}",
        f"nwk=0x{int(device.nwk):04x}",
        f"manufacturer={device.manufacturer!r}",
        f"model={device.model!r}",
        f"initialized={device.is_initialized}",
        f"last_seen={_epoch_to_iso(device.last_seen)}",
        f"lqi={device.lqi}",
        f"rssi={device.rssi}",
        f"relays={device.relays}",
    ]

    endpoint_lines: list[str] = []
    for endpoint_id, endpoint in sorted(device.endpoints.items()):
        if endpoint_id == 0:
            continue
        in_clusters = sorted(int(cid) for cid in endpoint.in_clusters.keys())
        out_clusters = sorted(int(cid) for cid in endpoint.out_clusters.keys())
        endpoint_lines.append(
            f"ep{endpoint_id}: in={[hex(cid) for cid in in_clusters]} out={[hex(cid) for cid in out_clusters]}"
        )

    if endpoint_lines:
        lines.append("endpoints:")
        lines.extend(endpoint_lines)

    return "\n".join(lines)


def _resolve_target_ieee(inventory_path: str) -> str:
    if TARGET_IEEE:
        return normalize_ieee(TARGET_IEEE)

    if not TARGET_LABEL:
        raise RuntimeError("Set TARGET_LABEL or TARGET_IEEE in script parameters.")

    inventory = read_inventory(inventory_path)
    bulbs = inventory.get("bulbs", [])
    match = next((item for item in bulbs if item.get("label") == TARGET_LABEL), None)
    if match is None:
        raise RuntimeError(f"Label {TARGET_LABEL!r} not found in inventory {inventory_path}")

    ieee = match.get("ieee")
    if not ieee:
        raise RuntimeError(f"Label {TARGET_LABEL!r} has no IEEE value.")
    return normalize_ieee(ieee)


def _describe_delivery_error(exc: DeliveryError) -> str:
    status = getattr(exc, "status", None)
    if status is None:
        return f"DeliveryError: {exc}"
    return f"DeliveryError status={status!r} text={exc}"


async def _observe_window(seconds: int) -> None:
    if seconds <= 0:
        return
    for remaining in range(seconds, 0, -5):
        print(f"Observe window: {remaining}s remaining...")
        await asyncio.sleep(min(5, remaining))


async def run() -> int:
    serial_port = resolve_serial_port(SERIAL_PORT, serial_glob=SERIAL_GLOB)
    target_ieee = _resolve_target_ieee(INVENTORY_PATH)

    print("=== Zigbee Bulb Link Diagnostics ===")
    print(f"Using serial port: {serial_port}")
    print(f"Database path: {DATABASE_PATH}")
    print(f"Inventory path: {INVENTORY_PATH}")
    print(f"Target IEEE: {target_ieee}")

    app = await ControllerApplication.new(
        build_zigpy_config(
            serial_port=serial_port,
            database_path=DATABASE_PATH,
            baudrate=BAUDRATE,
            ota_enabled=OTA_ENABLED,
        )
    )

    listener = DiagListener(target_ieee)
    app.add_listener(listener)

    try:
        node_info = app.state.node_info
        network_info = app.state.network_info
        print("Coordinator:")
        print(f"  ieee={getattr(node_info, 'ieee', None)}")
        print(f"  nwk=0x{int(getattr(node_info, 'nwk', 0)):04x}")
        print(f"  channel={getattr(network_info, 'channel', None)}")
        print(f"  pan_id={getattr(network_info, 'pan_id', None)}")
        print(f"  extended_pan_id={getattr(network_info, 'extended_pan_id', None)}")

        device = find_device_by_ieee(app, target_ieee)
        if device is None:
            print("Target is not currently present in app.devices by IEEE.")
        else:
            print("Initial target device state:")
            print(_device_report(device))

        if PROMPT_POWER_CYCLE_DURING_OBSERVE:
            print(
                "\nAction now: power-cycle ONLY the target bulb once (off ~5s, then on)."
            )
            print("The script is watching for join/announce/message events.")
        else:
            print("\nObservation-only mode active (no power-cycle prompt).")

        await _observe_window(OBSERVE_SECONDS)

        refreshed = find_device_by_ieee(app, target_ieee)
        if refreshed is None:
            print("After observe window: target still missing from app.devices.")
        else:
            print("After observe window target state:")
            print(_device_report(refreshed))

        print("\nEvent summary:")
        print(f"  join_events={listener.join_events}")
        print(f"  leave_events={listener.leave_events}")
        print(f"  message_events_count={listener.msg_events}")

        print("\nCommand diagnostics:")
        for attempt in range(1, COMMAND_ATTEMPTS + 1):
            current = find_device_by_ieee(app, target_ieee)
            print(f"\nAttempt {attempt}/{COMMAND_ATTEMPTS}")

            if current is None:
                print("  target not found in app.devices; waiting...")
                await asyncio.sleep(COMMAND_ATTEMPT_DELAY_SECONDS)
                continue

            print(f"  current_nwk=0x{int(current.nwk):04x}")
            print(f"  last_seen={_epoch_to_iso(current.last_seen)}")

            try:
                await ensure_initialized(current, timeout_seconds=PROBE_TIMEOUT_SECONDS)
                print("  ensure_initialized: ok")
            except Exception as exc:  # noqa: BLE001
                print(f"  ensure_initialized: {type(exc).__name__}: {exc}")

            probe_ok = await probe_onoff(current, timeout_seconds=PROBE_TIMEOUT_SECONDS)
            print(f"  probe_onoff(read on_off): {probe_ok}")

            try:
                await set_onoff(
                    current,
                    on=True,
                    transition_seconds=TRANSITION_SECONDS,
                    fast=False,
                )
                print("  ON command: success")
            except DeliveryError as exc:
                print(f"  ON command: {_describe_delivery_error(exc)}")
            except Exception as exc:  # noqa: BLE001
                print(f"  ON command: {type(exc).__name__}: {exc}")

            await asyncio.sleep(0.5)

            try:
                await set_onoff(
                    current,
                    on=False,
                    transition_seconds=TRANSITION_SECONDS,
                    fast=False,
                )
                print("  OFF command: success")
            except DeliveryError as exc:
                print(f"  OFF command: {_describe_delivery_error(exc)}")
            except Exception as exc:  # noqa: BLE001
                print(f"  OFF command: {type(exc).__name__}: {exc}")

            if attempt < COMMAND_ATTEMPTS:
                await asyncio.sleep(COMMAND_ATTEMPT_DELAY_SECONDS)

        print("\nDiagnostics complete.")
        return 0
    finally:
        app.remove_listener(listener)
        await app.shutdown()


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
