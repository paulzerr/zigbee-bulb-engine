from __future__ import annotations

import colorsys
import json
import os
import time
from pathlib import Path
from typing import Any

from .bulb_engine import Bulb
from .study_paths import (
    DEFAULT_BULBS_JSON_PATH,
    DEFAULT_ZIGPY_DB_PATH,
    SIMPLE_ENGINE_DEFAULTS_PATH,
)


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise RuntimeError(f"Defaults JSON not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError(f"Defaults JSON root must be an object: {path}")
    return data


def _hex_to_hue_sat(color_hex: str) -> tuple[int, int]:
    value = color_hex.strip().lower()
    if value.startswith("#"):
        value = value[1:]
    if len(value) != 6:
        raise ValueError(f"Color must be 6-digit hex like #ff0000, got: {color_hex!r}")

    r = int(value[0:2], 16) / 255.0
    g = int(value[2:4], 16) / 255.0
    b = int(value[4:6], 16) / 255.0
    h, s, _ = colorsys.rgb_to_hsv(r, g, b)

    return max(0, min(254, round(h * 254))), max(0, min(254, round(s * 254)))


def _first_inventory_ieee(inventory_path: Path) -> str | None:
    if not inventory_path.exists():
        return None
    data = json.loads(inventory_path.read_text(encoding="utf-8"))
    bulbs = data.get("bulbs", []) if isinstance(data, dict) else []
    if not bulbs:
        return None
    first = bulbs[0]
    if not isinstance(first, dict):
        return None
    ieee = first.get("ieee")
    if not isinstance(ieee, str) or not ieee.strip():
        return None
    return ieee.strip()


class SimpleBulbEngine:
    """High-level wrapper with on/off/blink convenience methods.

    Bulb selection order:
    1) explicit constructor `target_ieee`
    2) `engine.target_ieee` in defaults JSON
    3) first bulb in bulbs inventory JSON
    4) native engine auto-selection
    """

    def __init__(self, *, target_ieee: str | None = None, settings_path: Path | None = None) -> None:
        self._settings_path = settings_path or SIMPLE_ENGINE_DEFAULTS_PATH
        self._settings = _load_json(self._settings_path)

        engine_cfg = self._section("engine")
        db_default = str(engine_cfg.get("database_path", "")).strip()
        database_path = os.environ.get("BULB_ENGINE_DB_PATH", db_default or str(DEFAULT_ZIGPY_DB_PATH))

        inventory_path = Path(
            os.environ.get("BULB_ENGINE_BULBS_PATH", str(DEFAULT_BULBS_JSON_PATH))
        ).expanduser().resolve()

        cfg_target = str(engine_cfg.get("target_ieee", "")).strip()
        selected_ieee = (
            target_ieee.strip()
            if isinstance(target_ieee, str) and target_ieee.strip()
            else cfg_target or _first_inventory_ieee(inventory_path)
        )

        self._bulb_kwargs = {
            "database_path": database_path,
            "serial_port": str(engine_cfg.get("serial_port", "auto")),
            "match_text": str(engine_cfg.get("match_text", "")),
            "target_ieee": selected_ieee or None,
            "baudrate": int(engine_cfg.get("baudrate", 115200)),
            "ota_enabled": bool(engine_cfg.get("ota_enabled", False)),
            "trace": bool(engine_cfg.get("trace", False)),
            "verbose": bool(engine_cfg.get("verbose", True)),
        }

    def __enter__(self) -> SimpleBulbEngine:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:  # noqa: ANN001
        del exc_type, exc, traceback
        self.close()

    def close(self) -> None:
        # No persistent connection is kept. Methods auto-connect/disconnect.
        return

    def on(
        self,
        *,
        brightness: int | None = None,
        color: str | None = None,
        transition_seconds: float | None = None,
        fast: bool | None = None,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        """Turn bulb on.

        Params can be omitted; omitted values come from defaults JSON `on` section.
        - brightness: int [1..254]
        - color: '#rrggbb'
        - transition_seconds: float
        - fast: bool
        - retries: int >= 0
        - retry_delay: float >= 0
        """
        cfg = self._section("on")
        hue, saturation = _hex_to_hue_sat(str(color if color is not None else cfg["color"]))
        with Bulb(**self._bulb_kwargs) as bulb:
            bulb.turn_on(
                brightness=int(brightness if brightness is not None else cfg["brightness"]),
                hue=hue,
                saturation=saturation,
                transition_seconds=float(
                    transition_seconds if transition_seconds is not None else cfg["transition_seconds"]
                ),
                fast=bool(fast if fast is not None else cfg["fast"]),
                retries=int(retries if retries is not None else cfg["retries"]),
                retry_delay=float(retry_delay if retry_delay is not None else cfg["retry_delay"]),
            )

    def off(
        self,
        *,
        transition_seconds: float | None = None,
        fast: bool | None = None,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        """Turn bulb off.

        Omitted values come from defaults JSON `off` section.
        - transition_seconds: float
        - fast: bool
        - retries: int >= 0
        - retry_delay: float >= 0
        """
        cfg = self._section("off")
        with Bulb(**self._bulb_kwargs) as bulb:
            bulb.turn_off(
                transition_seconds=float(
                    transition_seconds if transition_seconds is not None else cfg["transition_seconds"]
                ),
                fast=bool(fast if fast is not None else cfg["fast"]),
                retries=int(retries if retries is not None else cfg["retries"]),
                retry_delay=float(retry_delay if retry_delay is not None else cfg["retry_delay"]),
            )

    def blink(
        self,
        *,
        brightness: int | None = None,
        color: str | None = None,
        repeats: int | None = None,
        ontime: float | None = None,
        offtime: float | None = None,
        transition_seconds: float | None = None,
        fast: bool | None = None,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        """Blink bulb with on/off timing.

        Omitted values come from defaults JSON `blink` section.
        - brightness: int [1..254]
        - color: '#rrggbb'
        - repeats: int >= 1
        - ontime: seconds on per cycle
        - offtime: seconds off per cycle
        - transition_seconds: float
        - fast: bool
        - retries: int >= 0
        - retry_delay: float >= 0
        """
        cfg = self._section("blink")

        resolved_repeats = int(repeats if repeats is not None else cfg["repeats"])
        resolved_ontime = float(ontime if ontime is not None else cfg["on_time"])
        resolved_offtime = float(offtime if offtime is not None else cfg["off_time"])

        resolved_brightness = int(brightness if brightness is not None else cfg["brightness"])
        resolved_color = str(color if color is not None else cfg["color"])
        resolved_transition = float(
            transition_seconds if transition_seconds is not None else cfg["transition_seconds"]
        )
        resolved_fast = bool(fast if fast is not None else cfg["fast"])
        resolved_retries = int(retries if retries is not None else cfg["retries"])
        resolved_retry_delay = float(
            retry_delay if retry_delay is not None else cfg["retry_delay"]
        )
        hue, saturation = _hex_to_hue_sat(resolved_color)

        blink_error: Exception | None = None
        with Bulb(**self._bulb_kwargs) as bulb:
            try:
                for _ in range(resolved_repeats):
                    bulb.turn_on(
                        brightness=resolved_brightness,
                        hue=hue,
                        saturation=saturation,
                        transition_seconds=resolved_transition,
                        fast=resolved_fast,
                        retries=resolved_retries,
                        retry_delay=resolved_retry_delay,
                    )
                    time.sleep(resolved_ontime)
                    bulb.turn_off(
                        transition_seconds=resolved_transition,
                        fast=resolved_fast,
                        retries=resolved_retries,
                        retry_delay=resolved_retry_delay,
                    )
                    time.sleep(resolved_offtime)
            except Exception as exc:  # noqa: BLE001
                blink_error = exc
            finally:
                # Force OFF at end of blink command before disconnecting.
                try:
                    bulb.turn_off(
                        transition_seconds=resolved_transition,
                        fast=resolved_fast,
                        retries=resolved_retries,
                        retry_delay=resolved_retry_delay,
                    )
                except Exception as off_exc:  # noqa: BLE001
                    if blink_error is not None:
                        raise RuntimeError(
                            "blink failed and final forced-off also failed."
                        ) from off_exc
                    raise RuntimeError("final forced-off failed after blink.") from off_exc

        if blink_error is not None:
            raise blink_error

    def _section(self, name: str) -> dict[str, Any]:
        section = self._settings.get(name, {})
        if not isinstance(section, dict):
            raise RuntimeError(f"Defaults section '{name}' must be an object.")
        return section


def bulb_engine(*, target_ieee: str | None = None, settings_path: str | Path | None = None) -> SimpleBulbEngine:
    """Factory for `SimpleBulbEngine`.

    `target_ieee` is optional; empty/None means use selection order above.
    `settings_path` is optional; default is `bulb_engine/simple_engine_defaults.json`.
    """
    resolved_settings = Path(settings_path).expanduser().resolve() if settings_path else None
    return SimpleBulbEngine(target_ieee=target_ieee, settings_path=resolved_settings)
