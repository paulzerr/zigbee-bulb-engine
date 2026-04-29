#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from _common import resolve_serial_port
from _znp_tools import build_tool_command, choose_tool_module, run_tool_and_save_metadata


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Restore a coordinator backup to a CC2652P dongle using zigpy-znp tools."
    )
    parser.add_argument("--serial-port", default="auto")
    parser.add_argument("--serial-glob", default="/dev/serial/by-id/*Sonoff*Zigbee*")
    parser.add_argument("--backup-path", required=True)
    parser.add_argument(
        "--tool-module",
        default=None,
        help="Explicit zigpy_znp.tools module name. Auto-detected when omitted.",
    )
    parser.add_argument(
        "--extra-arg",
        action="append",
        default=[],
        help="Extra argument passed through to the tool. May be set multiple times.",
    )
    parser.add_argument(
        "--snapshot-dir",
        default="./restore_logs",
        help="Directory for pre/post command logs.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    backup_path = Path(args.backup_path).expanduser().resolve()
    if not backup_path.exists():
        raise RuntimeError(f"Backup file does not exist: {backup_path}")

    serial_port = resolve_serial_port(args.serial_port, serial_glob=args.serial_glob)
    module = choose_tool_module("restore", args.tool_module)
    command = build_tool_command(
        module=module,
        mode="restore",
        serial_port=serial_port,
        backup_path=str(backup_path),
        extra_args=args.extra_arg,
    )

    snapshot_dir = Path(args.snapshot_dir).expanduser().resolve()
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    print(f"Using serial port: {serial_port}")
    print(f"Using tool module: {module}")
    print(f"Running: {' '.join(command)}")

    metadata_path = snapshot_dir / f"restore_{backup_path.stem}_{Path(serial_port).name}.json"
    run_tool_and_save_metadata(
        mode="restore",
        module=module,
        command=command,
        metadata_path=str(metadata_path),
    )

    print("Restore completed.")
    print(f"Command metadata: {metadata_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
