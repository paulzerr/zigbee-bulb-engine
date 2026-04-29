#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio

from zigpy_znp.zigbee.application import ControllerApplication

from _common import (
    add_common_radio_args,
    build_zigpy_config,
    ensure_initialized,
    find_device_by_ieee,
    format_device,
    probe_onoff,
    read_inventory,
    resolve_serial_port,
    set_onoff,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Minimal validation: pick exactly one reachable bulb and toggle on/off."
    )
    add_common_radio_args(parser)
    parser.add_argument("--inventory-path", required=True)
    parser.add_argument("--serial-glob", default="/dev/serial/by-id/*Sonoff*Zigbee*")
    parser.add_argument("--probe-timeout", type=float, default=15.0)
    parser.add_argument("--skip-toggle", action="store_true")
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    serial_port = resolve_serial_port(args.serial_port, serial_glob=args.serial_glob)
    print(f"Using serial port: {serial_port}")

    inventory = read_inventory(args.inventory_path)
    bulbs = inventory.get("bulbs", [])
    if not bulbs:
        raise RuntimeError("No bulbs found in inventory.")

    app = await ControllerApplication.new(
        build_zigpy_config(
            serial_port=serial_port,
            database_path=args.database_path,
            baudrate=args.baudrate,
            ota_enabled=args.ota_enabled,
        )
    )

    try:
        reachable = []
        for bulb in bulbs:
            label = bulb.get("label")
            ieee = bulb.get("ieee")
            if not ieee:
                continue
            device = find_device_by_ieee(app, ieee)
            if device is None:
                continue
            await ensure_initialized(device, timeout_seconds=args.probe_timeout)
            if await probe_onoff(device, timeout_seconds=args.probe_timeout):
                reachable.append((label, ieee, device))

        if len(reachable) != 1:
            labels = ", ".join(str(item[0]) for item in reachable)
            raise RuntimeError(
                "Expected exactly one reachable bulb. "
                f"Reachable count={len(reachable)} labels=[{labels}]"
            )

        label, ieee, device = reachable[0]
        print(f"Selected bulb {label} ({ieee}) -> {format_device(device)}")

        if args.skip_toggle:
            print("Probe-only validation succeeded.")
            return 0

        await set_onoff(device, on=True, transition_seconds=0.2, fast=False)
        await asyncio.sleep(1.0)
        await set_onoff(device, on=False, transition_seconds=0.2, fast=False)
        print("Toggle validation succeeded.")
        return 0
    finally:
        await app.shutdown()


def main() -> int:
    args = parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
