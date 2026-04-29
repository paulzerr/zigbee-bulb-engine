#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from zigpy_znp.zigbee.application import ControllerApplication

from _common import add_common_radio_args, build_zigpy_config, resolve_serial_port


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Open the coordinator once with a persistent zigpy.db. "
            "Use --allow-auto-form only for initial golden setup."
        )
    )
    add_common_radio_args(parser)
    parser.add_argument("--serial-glob", default="/dev/serial/by-id/*Sonoff*Zigbee*")
    parser.add_argument(
        "--allow-auto-form",
        action="store_true",
        help="Permit first-time startup with missing/empty zigpy.db.",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    db_path = Path(args.database_path).expanduser().resolve()
    if not args.allow_auto_form and (not db_path.exists() or db_path.stat().st_size == 0):
        raise RuntimeError(
            "Database missing/empty and --allow-auto-form was not set. "
            "Refusing to create a fresh network during normal runtime."
        )

    serial_port = resolve_serial_port(args.serial_port, serial_glob=args.serial_glob)
    print(f"Using coordinator port: {serial_port}")
    print(f"Using database path: {db_path}")

    app = await ControllerApplication.new(
        build_zigpy_config(
            serial_port=serial_port,
            database_path=args.database_path,
            baudrate=args.baudrate,
            ota_enabled=args.ota_enabled,
        )
    )

    try:
        state = app.state
        node_info = getattr(state, "node_info", None)
        network_info = getattr(state, "network_info", None)
        print("Coordinator startup succeeded.")
        if node_info is not None:
            print(f"Coordinator IEEE: {getattr(node_info, 'ieee', None)}")
        if network_info is not None:
            print(f"PAN ID: {getattr(network_info, 'pan_id', None)}")
            print(f"Extended PAN ID: {getattr(network_info, 'extended_pan_id', None)}")
            print(f"Channel: {getattr(network_info, 'channel', None)}")
    finally:
        await app.shutdown()

    return 0


def main() -> int:
    args = parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
