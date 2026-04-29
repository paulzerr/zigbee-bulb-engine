#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from _common import resolve_serial_port
from _znp_tools import (
    build_tool_command,
    choose_tool_module,
    list_tool_modules,
    run_tool_and_save_metadata,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export a coordinator backup from a CC2652P dongle using zigpy-znp tools."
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
        "--print-tools-only",
        action="store_true",
        help="Only print available zigpy_znp.tools modules.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.print_tools_only:
        modules = list_tool_modules()
        print("Available zigpy_znp.tools modules:")
        for module in modules:
            print(f"- {module}")
        return 0

    serial_port = resolve_serial_port(args.serial_port, serial_glob=args.serial_glob)
    backup_path = Path(args.backup_path).expanduser().resolve()
    backup_path.parent.mkdir(parents=True, exist_ok=True)

    module = choose_tool_module("backup", args.tool_module)
    command = build_tool_command(
        module=module,
        mode="backup",
        serial_port=serial_port,
        backup_path=str(backup_path),
        extra_args=args.extra_arg,
    )

    print(f"Using serial port: {serial_port}")
    print(f"Using tool module: {module}")
    print(f"Running: {' '.join(command)}")

    metadata_path = str(backup_path) + ".command_log.json"
    run_tool_and_save_metadata(
        mode="backup",
        module=module,
        command=command,
        metadata_path=metadata_path,
    )

    print(f"Backup written: {backup_path}")
    print(f"Command metadata: {metadata_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
