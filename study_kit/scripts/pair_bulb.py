#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import logging

from zigpy_znp.zigbee.application import ControllerApplication

from _common import (
    PairListener,
    add_common_radio_args,
    build_zigpy_config,
    find_device_by_ieee,
    format_device,
    normalize_ieee,
    probe_onoff,
    read_inventory,
    resolve_serial_port,
    write_inventory,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Permit join and add one paired bulb to bulbs.json inventory."
    )
    add_common_radio_args(parser)
    parser.add_argument("--inventory-path", required=True)
    parser.add_argument("--label", required=True, help="Inventory label, e.g. BULB-001")
    parser.add_argument("--permit-seconds", type=int, default=90)
    parser.add_argument(
        "--serial-glob",
        default=None,
        help="Optional glob for /dev/serial/by-id matching.",
    )
    parser.add_argument(
        "--existing-ieee",
        default=None,
        help="Skip pairing and just register this IEEE already in zigpy.db.",
    )
    parser.add_argument(
        "--accept-known-rejoin",
        action="store_true",
        help=(
            "Treat a bulb rejoin with an already-known IEEE as success. "
            "Useful for verifying whether a bulb is still paired."
        ),
    )
    parser.add_argument(
        "--shutdown-grace-seconds",
        type=float,
        default=1.5,
        help=(
            "Wait briefly before shutdown after successful pairing to reduce "
            "expected OTA query cancellation noise."
        ),
    )
    return parser.parse_args()


async def _shutdown_after_pairing(
    app: ControllerApplication,
    *,
    grace_seconds: float,
) -> None:
    # Some bulbs immediately ask OTA questions after joining. If shutdown happens
    # at the same time, zigpy can log noisy CancelledError tracebacks even though
    # pairing already succeeded. We close join, wait briefly, and quiet cluster
    # logs only during shutdown.
    loggers = [
        logging.getLogger("zigpy.zcl"),
        logging.getLogger("zigpy.zcl.clusters"),
        logging.getLogger("zigpy.zcl.clusters.general"),
    ]
    previous_levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.CRITICAL)

    try:
        try:
            await app.permit(0)
        except Exception:
            pass
        if grace_seconds > 0:
            await asyncio.sleep(grace_seconds)
        await app.shutdown()
    finally:
        for logger, level in zip(loggers, previous_levels):
            logger.setLevel(level)


async def run(args: argparse.Namespace) -> str:
    serial_port = resolve_serial_port(args.serial_port, serial_glob=args.serial_glob)
    print(f"Using coordinator port: {serial_port}")

    inventory = read_inventory(args.inventory_path)
    bulbs: list[dict[str, str]] = inventory["bulbs"]

    if any(item.get("label") == args.label for item in bulbs):
        raise RuntimeError(f"Label {args.label!r} already exists in inventory.")

    app = await ControllerApplication.new(
        build_zigpy_config(
            serial_port=serial_port,
            database_path=args.database_path,
            baudrate=args.baudrate,
            ota_enabled=args.ota_enabled,
        )
    )

    try:
        target_ieee: str
        if args.existing_ieee:
            target_ieee = normalize_ieee(args.existing_ieee)
            device = find_device_by_ieee(app, target_ieee)
            if device is None:
                raise RuntimeError(
                    f"IEEE {target_ieee} is not currently present in zigpy device table."
                )
            if not await probe_onoff(device):
                print(
                    "Warning: device found in DB but did not answer live On/Off probe. "
                    "Recording it anyway."
                )
        else:
            known_ieee = {
                normalize_ieee(str(device.ieee))
                for device in app.devices.values()
                if device.ieee != app.state.node_info.ieee
            }
            listener = PairListener()
            app.add_listener(listener)
            try:
                print(
                    "Permit-join open. Factory-reset the bulb now. "
                    f"Timeout: {args.permit_seconds}s"
                )
                await app.permit(args.permit_seconds)
                deadline = asyncio.get_running_loop().time() + args.permit_seconds
                selected = None
                while True:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    try:
                        candidate = await asyncio.wait_for(listener.queue.get(), remaining)
                    except asyncio.TimeoutError:
                        break

                    candidate_ieee = normalize_ieee(str(candidate.ieee))
                    if candidate_ieee in known_ieee:
                        if args.accept_known_rejoin:
                            print(
                                "Known bulb rejoined and was accepted: "
                                f"{format_device(candidate)}"
                            )
                            selected = candidate
                            break
                        print(
                            "Known bulb rejoined (already in zigpy.db), "
                            "waiting for a new bulb IEEE..."
                        )
                        continue
                    if not await probe_onoff(candidate):
                        continue
                    selected = candidate
                    break

                if selected is None:
                    raise RuntimeError(
                        "No newly joined On/Off bulb was detected before timeout."
                    )
                target_ieee = normalize_ieee(str(selected.ieee))
                print(f"Paired bulb: {format_device(selected)}")
            finally:
                app.remove_listener(listener)

        bulbs.append({"label": args.label, "ieee": target_ieee})
        write_inventory(args.inventory_path, inventory)
        print(f"Added {args.label} -> {target_ieee}")
        print(f"Updated inventory: {args.inventory_path}")
        return target_ieee
    finally:
        await _shutdown_after_pairing(
            app,
            grace_seconds=args.shutdown_grace_seconds,
        )


def main() -> int:
    args = parse_args()
    asyncio.run(run(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
