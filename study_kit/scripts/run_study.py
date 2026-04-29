#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

import yaml
from zigpy.device import Device
from zigpy_znp.zigbee.application import ControllerApplication

from _common import (
    build_logger,
    build_zigpy_config,
    ensure_initialized,
    find_device_by_ieee,
    format_device,
    probe_onoff,
    read_inventory,
    request_nwk_address_refresh,
    resolve_serial_port,
    set_onoff,
)


async def pick_reachable_bulb(
    *,
    app: ControllerApplication,
    bulbs: list[dict[str, str]],
    probe_timeout_seconds: float,
    logger,
) -> Device:
    reachable: list[tuple[dict[str, str], Device]] = []

    for bulb in bulbs:
        label = bulb.get("label", "")
        ieee = bulb.get("ieee", "")
        if not ieee:
            logger.warning("Skipping bulb with missing IEEE: %s", bulb)
            continue

        device = find_device_by_ieee(app, ieee)
        if device is None:
            logger.info("Bulb %s (%s) not present in zigpy device table.", label, ieee)
            continue

        ok = False
        first_error: Exception | None = None
        try:
            await ensure_initialized(device, timeout_seconds=probe_timeout_seconds)
            ok = await probe_onoff(device, timeout_seconds=probe_timeout_seconds)
        except Exception as exc:
            first_error = exc

        if not ok:
            refreshed = await request_nwk_address_refresh(
                app,
                ieee,
                attempts=2,
                wait_per_attempt_seconds=1.5,
            )
            if refreshed is not None:
                device = refreshed
                try:
                    await ensure_initialized(device, timeout_seconds=probe_timeout_seconds)
                    ok = await probe_onoff(device, timeout_seconds=probe_timeout_seconds)
                except Exception as exc:
                    first_error = exc

        if ok:
            logger.info("Reachable bulb: %s (%s)", label, ieee)
            reachable.append((bulb, device))
        elif first_error is not None:
            logger.info("Probe failed for %s (%s): %s", label, ieee, first_error)
        else:
            logger.info("Probe failed for %s (%s): no response", label, ieee)

    if len(reachable) == 1:
        bulb, device = reachable[0]
        logger.info(
            "Selected bulb: label=%s ieee=%s details=%s",
            bulb.get("label"),
            bulb.get("ieee"),
            format_device(device),
        )
        return device

    if len(reachable) == 0:
        raise RuntimeError("No reachable bulbs found. Ensure exactly one study bulb is powered.")

    labels = ", ".join(item[0].get("label", "(unknown)") for item in reachable)
    raise RuntimeError(
        "Multiple reachable bulbs detected. Power off extra study bulbs. "
        f"Reachable labels: {labels}"
    )


async def execute_schedule(device: Device, schedule: list[dict[str, Any]], logger) -> None:
    if not schedule:
        logger.info("No schedule steps configured. Exiting after successful probe.")
        return

    for index, step in enumerate(schedule, start=1):
        action = str(step.get("action", "")).strip().lower()
        logger.info("Step %d action=%s payload=%s", index, action, json.dumps(step, sort_keys=True))

        if action == "sleep":
            seconds = float(step.get("seconds", 0))
            if seconds < 0:
                raise RuntimeError(f"Invalid sleep duration at step {index}: {seconds}")
            await asyncio.sleep(seconds)
            continue

        if action == "turn_on":
            await set_onoff(
                device,
                on=True,
                transition_seconds=_optional_float(step.get("transition_seconds")),
                brightness=_optional_int(step.get("brightness")),
                hue=_optional_int(step.get("hue")),
                saturation=_optional_int(step.get("saturation")),
                fast=bool(step.get("fast", True)),
            )
            continue

        if action == "turn_off":
            await set_onoff(
                device,
                on=False,
                transition_seconds=_optional_float(step.get("transition_seconds")),
                fast=bool(step.get("fast", True)),
            )
            continue

        if action == "set_brightness":
            await set_onoff(
                device,
                on=True,
                brightness=_required_int(step, "level", index),
                transition_seconds=_optional_float(step.get("transition_seconds")),
                fast=bool(step.get("fast", True)),
            )
            continue

        if action == "set_color":
            await set_onoff(
                device,
                on=True,
                hue=_required_int(step, "hue", index),
                saturation=_required_int(step, "saturation", index),
                transition_seconds=_optional_float(step.get("transition_seconds")),
                fast=bool(step.get("fast", True)),
            )
            continue

        raise RuntimeError(f"Unsupported action at step {index}: {action!r}")


async def run(config: dict[str, Any]) -> int:
    radio_cfg = config.get("radio", {})
    zigpy_cfg = config.get("zigpy", {})
    study_cfg = config.get("study", {})
    config_dir = Path(str(config.get("__config_dir", "."))).expanduser().resolve()

    database_path = _resolve_config_path(
        _require_str(zigpy_cfg, "database_path"),
        config_dir=config_dir,
    )
    allow_auto_form = bool(zigpy_cfg.get("allow_auto_form", False))
    permit_join_on_startup = bool(zigpy_cfg.get("permit_join_on_startup", False))
    bulbs_inventory = _resolve_config_path(
        _require_str(study_cfg, "bulbs_inventory"),
        config_dir=config_dir,
    )
    log_dir = _resolve_config_path(
        _require_str(study_cfg, "log_dir"),
        config_dir=config_dir,
    )
    probe_timeout = float(study_cfg.get("probe_timeout_seconds", 30.0))

    logger = build_logger(log_dir)

    db_path = Path(database_path).expanduser().resolve()
    if not allow_auto_form and (not db_path.exists() or db_path.stat().st_size == 0):
        raise RuntimeError(
            "allow_auto_form=false but zigpy database is missing or empty. "
            "Provision with the golden coordinator first."
        )

    serial_port = resolve_serial_port(
        str(radio_cfg.get("serial_port", "auto")),
        serial_glob=radio_cfg.get("serial_glob"),
    )
    logger.info("Using serial port: %s", serial_port)

    app = await ControllerApplication.new(
        build_zigpy_config(
            serial_port=serial_port,
            database_path=database_path,
            baudrate=int(radio_cfg.get("baudrate", 115200)),
            ota_enabled=bool(radio_cfg.get("ota_enabled", False)),
        )
    )

    try:
        if permit_join_on_startup:
            logger.warning("permit_join_on_startup=true is enabled; opening join window.")
            await app.permit(int(study_cfg.get("permit_join_seconds", 60)))

        inventory = read_inventory(bulbs_inventory)
        bulbs = inventory.get("bulbs", [])
        if not bulbs:
            raise RuntimeError("bulbs_inventory contains zero bulbs.")

        device = await pick_reachable_bulb(
            app=app,
            bulbs=bulbs,
            probe_timeout_seconds=probe_timeout,
            logger=logger,
        )

        schedule = study_cfg.get("schedule", [])
        if not isinstance(schedule, list):
            raise RuntimeError("study.schedule must be a list.")

        start = time.monotonic()
        await execute_schedule(device, schedule, logger)
        elapsed = time.monotonic() - start
        logger.info("Study run completed in %.2f seconds.", elapsed)
        return 0
    finally:
        await app.shutdown()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the sleep study Zigbee runtime.")
    parser.add_argument("--config", default="./config.yaml")
    return parser.parse_args()


def load_config(path: str) -> dict[str, Any]:
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise RuntimeError(f"Config file not found: {config_path}")
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError(f"Config root must be a mapping: {config_path}")
    data["__config_dir"] = str(config_path.parent)
    return data


def _require_str(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"Missing required config value: {key}")
    return value.strip()


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _required_int(step: dict[str, Any], key: str, index: int) -> int:
    if key not in step:
        raise RuntimeError(f"Step {index} missing required field: {key}")
    return int(step[key])


def _resolve_config_path(value: str, *, config_dir: Path) -> str:
    candidate = Path(value).expanduser()
    if candidate.is_absolute():
        return str(candidate.resolve())
    return str((config_dir / candidate).resolve())


def main() -> int:
    args = parse_args()
    config = load_config(args.config)
    return asyncio.run(run(config))


if __name__ == "__main__":
    raise SystemExit(main())
