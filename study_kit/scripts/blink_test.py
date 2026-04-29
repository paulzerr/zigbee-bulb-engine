#!/usr/bin/env python3
from __future__ import annotations

import asyncio

from zigpy.exceptions import DeliveryError
from zigpy.device import Device
from zigpy_znp.zigbee.application import ControllerApplication

from _common import (
    build_zigpy_config,
    ensure_initialized,
    find_device_by_ieee,
    format_device,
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

# Pick exactly one targeting method:
# 1) Set TARGET_LABEL (recommended), OR
# 2) Set TARGET_IEEE, OR
# 3) Leave both None and script will auto-select exactly one reachable bulb.
TARGET_LABEL = "BULB-L12"
TARGET_IEEE = None

BAUDRATE = 115200
OTA_ENABLED = False
REPEATS = 2
ON_SECONDS = 2
OFF_SECONDS = 2
TRANSITION_SECONDS = 0.5
PROBE_TIMEOUT_SECONDS = 15.0
# If True, stop when probe fails. If False, still attempt blink for explicit target.
REQUIRE_REACHABLE_PROBE_FOR_EXPLICIT_TARGET = False
COMMAND_RETRIES = 8
RETRY_DELAY_SECONDS = 2.0


async def _select_target_device(
    app: ControllerApplication,
    *,
    inventory_path: str,
    label: str | None,
    ieee: str | None,
    probe_timeout: float,
) -> tuple[str, str, Device]:
    inventory = read_inventory(inventory_path)
    bulbs = inventory.get("bulbs", [])
    if not bulbs:
        raise RuntimeError("No bulbs found in inventory.")

    if ieee:
        device = find_device_by_ieee(app, ieee)
        if device is None:
            raise RuntimeError(f"Bulb IEEE {ieee} not found in zigpy database.")
        await ensure_initialized(device, timeout_seconds=probe_timeout)
        if not await probe_onoff(device, timeout_seconds=probe_timeout):
            if not REQUIRE_REACHABLE_PROBE_FOR_EXPLICIT_TARGET:
                print(
                    "Warning: probe failed for explicit IEEE target; "
                    "attempting blink command anyway."
                )
                return f"IEEE:{ieee}", ieee, device
            raise RuntimeError(f"Bulb IEEE {ieee} is not currently reachable.")
        return f"IEEE:{ieee}", ieee, device

    if label:
        match = next((item for item in bulbs if item.get("label") == label), None)
        if match is None:
            raise RuntimeError(f"Label {label!r} not found in {inventory_path}")
        target_ieee = match.get("ieee")
        if not target_ieee:
            raise RuntimeError(f"Label {label!r} has no IEEE in inventory.")

        device = find_device_by_ieee(app, target_ieee)
        if device is None:
            raise RuntimeError(f"Bulb {label!r} ({target_ieee}) not found in zigpy database.")
        await ensure_initialized(device, timeout_seconds=probe_timeout)
        if not await probe_onoff(device, timeout_seconds=probe_timeout):
            if not REQUIRE_REACHABLE_PROBE_FOR_EXPLICIT_TARGET:
                print(
                    "Warning: probe failed for explicit label target; "
                    "attempting blink command anyway."
                )
                return f"{label} ({target_ieee})", target_ieee, device
            raise RuntimeError(f"Bulb {label!r} ({target_ieee}) is not currently reachable.")
        return f"{label} ({target_ieee})", target_ieee, device

    reachable: list[tuple[str, Device]] = []
    for bulb in bulbs:
        bulb_label = bulb.get("label") or "(unlabeled)"
        bulb_ieee = bulb.get("ieee")
        if not bulb_ieee:
            continue

        device = find_device_by_ieee(app, bulb_ieee)
        if device is None:
            continue

        await ensure_initialized(device, timeout_seconds=probe_timeout)
        if await probe_onoff(device, timeout_seconds=probe_timeout):
            reachable.append((f"{bulb_label} ({bulb_ieee})", device))

    if len(reachable) == 1:
        selected_name, selected_device = reachable[0]
        selected_ieee = selected_name.rsplit("(", 1)[-1].rstrip(")")
        return selected_name, selected_ieee, selected_device
    if len(reachable) == 0:
        raise RuntimeError(
            "No reachable bulbs found. Power one study bulb and retry, or set TARGET_LABEL/TARGET_IEEE."
        )

    labels = ", ".join(item[0] for item in reachable)
    raise RuntimeError(
        "Multiple reachable bulbs found. Power only one bulb or set TARGET_LABEL/TARGET_IEEE. "
        f"Reachable: {labels}"
    )


def _is_nwk_no_route(exc: Exception) -> bool:
    message = str(exc).upper()
    if "NWK_NO_ROUTE" in message:
        return True
    status = getattr(exc, "status", None)
    return status is not None and "NWK_NO_ROUTE" in str(status).upper()


async def _send_with_route_retries(
    app: ControllerApplication,
    *,
    target_ieee: str,
    action_name: str,
    on: bool,
) -> None:
    for attempt in range(1, COMMAND_RETRIES + 1):
        device = find_device_by_ieee(app, target_ieee)
        if device is None:
            raise RuntimeError(
                f"Target IEEE {target_ieee} is missing from zigpy database."
            )

        try:
            await set_onoff(
                device,
                on=on,
                transition_seconds=TRANSITION_SECONDS,
                fast=False,
            )
            return
        except DeliveryError as exc:
            if not _is_nwk_no_route(exc) or attempt >= COMMAND_RETRIES:
                raise

            if attempt == 1:
                print(
                    "Warning: coordinator has no route to this bulb (NWK_NO_ROUTE). "
                    "Power-cycle bulb once now (off 5s, then on)."
                )
            print(
                f"{action_name} retry {attempt}/{COMMAND_RETRIES}; "
                f"waiting {RETRY_DELAY_SECONDS:.1f}s for route recovery..."
            )
            await asyncio.sleep(RETRY_DELAY_SECONDS)
        except Exception:  # noqa: BLE001
            if attempt >= COMMAND_RETRIES:
                raise
            await asyncio.sleep(RETRY_DELAY_SECONDS)

    raise RuntimeError(f"{action_name} failed after {COMMAND_RETRIES} retries.")


async def run() -> int:
    if REPEATS < 1:
        raise RuntimeError("REPEATS must be at least 1")
    if ON_SECONDS < 0 or OFF_SECONDS < 0:
        raise RuntimeError("ON_SECONDS and OFF_SECONDS must be >= 0")

    serial_port = resolve_serial_port(SERIAL_PORT, serial_glob=SERIAL_GLOB)
    print(f"Using serial port: {serial_port}")

    app = await ControllerApplication.new(
        build_zigpy_config(
            serial_port=serial_port,
            database_path=DATABASE_PATH,
            baudrate=BAUDRATE,
            ota_enabled=OTA_ENABLED,
        )
    )

    try:
        selected_name, selected_ieee, device = await _select_target_device(
            app,
            inventory_path=INVENTORY_PATH,
            label=TARGET_LABEL,
            ieee=TARGET_IEEE,
            probe_timeout=PROBE_TIMEOUT_SECONDS,
        )
        print(f"Selected bulb: {selected_name} -> {format_device(device)}")

        for index in range(1, REPEATS + 1):
            print(f"Blink {index}/{REPEATS}: ON")
            await _send_with_route_retries(
                app,
                target_ieee=selected_ieee,
                action_name="ON command",
                on=True,
            )
            if ON_SECONDS > 0:
                await asyncio.sleep(ON_SECONDS)

            print(f"Blink {index}/{REPEATS}: OFF")
            await _send_with_route_retries(
                app,
                target_ieee=selected_ieee,
                action_name="OFF command",
                on=False,
            )
            if index < REPEATS and OFF_SECONDS > 0:
                await asyncio.sleep(OFF_SECONDS)

        print("Blink test succeeded.")
        return 0
    finally:
        await app.shutdown()


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
