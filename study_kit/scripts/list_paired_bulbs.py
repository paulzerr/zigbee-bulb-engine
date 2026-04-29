#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio

from zigpy_znp.zigbee.application import ControllerApplication

from _common import add_common_radio_args, build_zigpy_config, format_device, resolve_serial_port


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="List paired light-like devices from zigpy.db.")
    add_common_radio_args(parser)
    parser.add_argument("--serial-glob", default=None)
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    serial_port = resolve_serial_port(args.serial_port, serial_glob=args.serial_glob)
    app = await ControllerApplication.new(
        build_zigpy_config(
            serial_port=serial_port,
            database_path=args.database_path,
            baudrate=args.baudrate,
            ota_enabled=args.ota_enabled,
        )
    )
    try:
        coordinator_ieee = app.state.node_info.ieee
        devices = [
            item for item in app.devices.values() if item.ieee != coordinator_ieee
        ]
        if not devices:
            print("No non-coordinator devices in zigpy device table.")
            return 1

        print(f"Found {len(devices)} non-coordinator devices:")
        for device in devices:
            print(f"- {format_device(device)}")
        return 0
    finally:
        await app.shutdown()


def main() -> int:
    args = parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
