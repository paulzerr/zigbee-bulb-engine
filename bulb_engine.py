from __future__ import annotations

import colorsys
import json
import os
import time
import asyncio
from collections.abc import Callable
import sys
from pathlib import Path
from typing import Any

from .retrying import RetryConfig, resolve_retry_config
from .port_discovery import resolve_serial_port
from .study_paths import (
    BULB_ENGINE_DEFAULTS_PATH,
    DEFAULT_BULBS_JSON_PATH,
    DEFAULT_ZIGPY_DB_PATH,
)
from .transport import LampTransport


class BulbEngineUserError(RuntimeError):
    """Concise, user-facing runtime error for known operational failures."""


class Bulb:
    """Pythonic sync bulb controller with safe retry behavior."""

    def __init__(
        self,
        *,
        database_path: str,
        serial_port: str = "auto",
        match_text: str = "OSRAM",
        target_ieee: str | None = None,
        baudrate: int = 115200,
        ota_enabled: bool = False,
        trace: bool = False,
        retries: int = 5,
        retry_delay: float = 2.0,
        verify_timeout: float = 1.0,
        verify_poll_interval: float = 0.2,
        verbose: bool = True,
    ) -> None:
        if not database_path:
            raise ValueError("database_path is required.")
        if verify_timeout <= 0:
            raise ValueError("verify_timeout must be greater than zero.")
        if verify_poll_interval <= 0:
            raise ValueError("verify_poll_interval must be greater than zero.")

        defaults = RetryConfig(retries=retries, retry_delay=retry_delay)
        self._default_retries = defaults.retries
        self._default_retry_delay = defaults.retry_delay
        self._verify_timeout = verify_timeout
        self._verify_poll_interval = verify_poll_interval
        self._verbose = verbose
        self._transport = LampTransport(
            serial_port=serial_port,
            database_path=database_path,
            match_text=match_text,
            target_ieee=target_ieee,
            baudrate=baudrate,
            ota_enabled=ota_enabled,
            trace=trace,
        )

    def __enter__(self) -> "Bulb":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:  # noqa: ANN001
        del exc_type, exc, traceback
        self.close()

    def connect(self) -> None:
        self._run_with_retry(
            operation="connect",
            action=self._transport.connect,
            verifier=None,
            retries=None,
            retry_delay=None,
            retry_if=self._retry_connect_error,
        )

    def close(self) -> None:
        self._transport.close()

    def inspect_state(self) -> dict[str, int | bool | None]:
        return self._transport.inspect_state()

    def turn_on(
        self,
        *,
        brightness: int | None = None,
        hue: int | None = None,
        saturation: int | None = None,
        transition_seconds: float = 0.1,
        fast: bool = False,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        self._run_with_retry(
            operation="turn_on",
            action=lambda: self._transport.turn_on(
                brightness=brightness,
                hue=hue,
                saturation=saturation,
                transition_seconds=transition_seconds,
                fast=fast,
            ),
            verifier=self._state_verifier(
                on_off=True,
                brightness=brightness,
                hue=hue,
                saturation=saturation,
            ),
            retries=retries,
            retry_delay=retry_delay,
        )

    def turn_off(
        self,
        *,
        transition_seconds: float | None = None,
        fast: bool = False,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        self._run_with_retry(
            operation="turn_off",
            action=lambda: self._transport.turn_off(
                transition_seconds=transition_seconds,
                fast=fast,
            ),
            verifier=self._state_verifier(on_off=False),
            retries=retries,
            retry_delay=retry_delay,
        )

    def set_brightness(
        self,
        level: int,
        *,
        transition_seconds: float = 0.1,
        fast: bool = False,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        self._run_with_retry(
            operation="set_brightness",
            action=lambda: self._transport.set_brightness(
                level,
                transition_seconds=transition_seconds,
                fast=fast,
            ),
            verifier=self._state_verifier(brightness=level),
            retries=retries,
            retry_delay=retry_delay,
        )

    def set_color(
        self,
        *,
        hue: int,
        saturation: int,
        transition_seconds: float = 0.1,
        fast: bool = False,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        self._run_with_retry(
            operation="set_color",
            action=lambda: self._transport.set_color(
                hue=hue,
                saturation=saturation,
                transition_seconds=transition_seconds,
                fast=fast,
            ),
            verifier=self._state_verifier(hue=hue, saturation=saturation),
            retries=retries,
            retry_delay=retry_delay,
        )

    def blink(
        self,
        *,
        duration: float = 1.0,
        repeats: int = 1,
        brightness: int | None = None,
        hue: int | None = None,
        saturation: int | None = None,
        transition_seconds: float = 0.1,
        fast: bool = False,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        if duration < 0:
            raise ValueError("duration must be greater than or equal to zero.")
        if repeats < 1:
            raise ValueError("repeats must be at least 1.")

        for _ in range(repeats):
            self.turn_on(
                brightness=brightness,
                hue=hue,
                saturation=saturation,
                transition_seconds=transition_seconds,
                fast=fast,
                retries=retries,
                retry_delay=retry_delay,
            )
            time.sleep(duration)
            self.turn_off(
                transition_seconds=transition_seconds,
                fast=fast,
                retries=retries,
                retry_delay=retry_delay,
            )

    def _run_with_retry(
        self,
        *,
        operation: str,
        action: Callable[[], None],
        verifier: Callable[[], bool] | None,
        retries: int | None,
        retry_delay: float | None,
        retry_if: Callable[[Exception], bool] | None = None,
    ) -> None:
        cfg = resolve_retry_config(
            default_retries=self._default_retries,
            default_retry_delay=self._default_retry_delay,
            retries=retries,
            retry_delay=retry_delay,
        )

        attempts = cfg.retries + 1
        failures: list[Exception] = []
        for attempt in range(1, attempts + 1):
            try:
                action()
                return
            except Exception as exc:  # noqa: BLE001
                failures.append(exc)
                if retry_if is not None and not retry_if(exc):
                    raise RuntimeError(
                        f"{operation} failed: {type(exc).__name__}: {exc}"
                    ) from exc

                # Retry only when the command raised an error. If state already
                # shows the target effect, treat it as a successful single execution.
                if verifier is not None and self._wait_for_verification(verifier):
                    return

                if attempt >= attempts:
                    last = failures[-1]
                    raise RuntimeError(
                        f"{operation} failed after {attempts} attempts. "
                        f"Last error: {type(last).__name__}: {last}"
                    ) from last

                if self._verbose:
                    print(
                        f"[bulb] {operation} attempt {attempt}/{attempts} failed: "
                        f"{type(exc).__name__}: {exc}. "
                        f"Retrying in {cfg.retry_delay:.1f}s...",
                        file=sys.stderr,
                    )
                if cfg.retry_delay > 0:
                    time.sleep(cfg.retry_delay)

    def _wait_for_verification(self, verifier: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + self._verify_timeout
        while True:
            try:
                if verifier():
                    return True
            except Exception:  # noqa: BLE001
                pass

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(self._verify_poll_interval, remaining))

    def _state_verifier(
        self,
        *,
        on_off: bool | None = None,
        brightness: int | None = None,
        hue: int | None = None,
        saturation: int | None = None,
    ) -> Callable[[], bool]:
        def verify() -> bool:
            state = self.inspect_state()
            if on_off is not None and bool(state.get("on_off")) != on_off:
                return False
            if brightness is not None and state.get("brightness") != brightness:
                return False
            if hue is not None and state.get("hue") != hue:
                return False
            if saturation is not None and state.get("saturation") != saturation:
                return False
            return True

        return verify

    @staticmethod
    def _retry_connect_error(exc: Exception) -> bool:
        message = str(exc).lower()
        if "could not choose a bulb automatically" in message:
            return False
        if "target bulb" in message and "was not found" in message:
            return False
        if "no paired light-like device was found" in message:
            return False
        return True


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


def _inventory_ieees(inventory_path: Path) -> list[str]:
    if not inventory_path.exists():
        return []
    data = json.loads(inventory_path.read_text(encoding="utf-8"))
    bulbs = data.get("bulbs", []) if isinstance(data, dict) else []
    ieees: list[str] = []
    for item in bulbs:
        if not isinstance(item, dict):
            continue
        ieee = item.get("ieee")
        if isinstance(ieee, str) and ieee.strip():
            ieees.append(ieee.strip())
    return ieees


def _resolve_ieee_from_label(inventory_path: Path, label: str) -> str | None:
    if not inventory_path.exists():
        return None
    data = json.loads(inventory_path.read_text(encoding="utf-8"))
    bulbs = data.get("bulbs", []) if isinstance(data, dict) else []
    normalized = label.strip().lower()
    for item in bulbs:
        if not isinstance(item, dict):
            continue
        item_label = item.get("label")
        item_ieee = item.get("ieee")
        if (
            isinstance(item_label, str)
            and isinstance(item_ieee, str)
            and item_label.strip().lower() == normalized
            and item_ieee.strip()
        ):
            return item_ieee.strip()
    return None


def _target_to_ieee(target: str, inventory_path: Path) -> str:
    value = target.strip()
    if ":" in value:
        return value
    resolved = _resolve_ieee_from_label(inventory_path, value)
    if resolved is None:
        raise RuntimeError(
            f"Target '{target}' is not an IEEE and label was not found in {inventory_path}."
        )
    return resolved


def _load_cached_target(cache_path: Path) -> str | None:
    if not cache_path.exists():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    ieee = data.get("target_ieee")
    if not isinstance(ieee, str) or not ieee.strip():
        return None
    return ieee.strip()


def _save_cached_target(cache_path: Path, ieee: str) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "target_ieee": ieee,
        "updated_at_epoch": int(time.time()),
    }
    cache_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _auto_select_reachable_ieee(
    inventory_path: Path,
    bulb_kwargs: dict[str, Any],
    *,
    preferred_ieee: str | None,
    init_timeout_seconds: float,
    probe_timeout_seconds: float,
    log: Callable[[str], None] | None = None,
) -> str:
    def _log(message: str) -> None:
        if log is not None:
            log(message)

    candidates = _inventory_ieees(inventory_path)
    if not candidates:
        _log(f"discovery: no candidates found in inventory {inventory_path}")
        raise RuntimeError(
            "No reachable bulbs detected; inventory has no candidate IEEE entries."
        )
    _log(
        f"discovery: {len(candidates)} candidate bulbs, "
        f"init_timeout={init_timeout_seconds}s probe_timeout={probe_timeout_seconds}s"
    )
    if preferred_ieee:
        normalized = preferred_ieee.strip().lower()
        candidates = sorted(
            candidates,
            key=lambda item: 0 if item.strip().lower() == normalized else 1,
        )
        _log(f"discovery: preferred candidate first from cache: {preferred_ieee}")
    from zigpy.zcl.clusters.general import OnOff
    from zigpy_znp.zigbee.application import ControllerApplication
    from .controller import build_zigpy_config, ensure_initialized

    async def _probe_once() -> list[str]:
        app = await ControllerApplication.new(
            build_zigpy_config(
                serial_port=str(bulb_kwargs["serial_port"]),
                database_path=str(bulb_kwargs["database_path"]),
                baudrate=int(bulb_kwargs["baudrate"]),
                ota_enabled=bool(bulb_kwargs["ota_enabled"]),
            )
        )
        try:
            reachable: list[str] = []
            by_ieee = {
                str(device.ieee).lower(): device
                for device in app.devices.values()
                if device.ieee != app.state.node_info.ieee
            }
            for ieee in candidates:
                device = by_ieee.get(ieee.lower())
                if device is None:
                    _log(f"discovery: skip {ieee} (not present in zigpy device table)")
                    continue
                try:
                    _log(f"discovery: probing {ieee}")
                    await asyncio.wait_for(
                        ensure_initialized(device),
                        timeout=max(0.1, init_timeout_seconds),
                    )
                    success, _ = await asyncio.wait_for(
                        device.find_cluster(OnOff.cluster_id).read_attributes(
                            ["on_off"],
                            allow_cache=False,
                        ),
                        timeout=max(0.1, probe_timeout_seconds),
                    )
                    if "on_off" in success:
                        _log(f"discovery: reachable {ieee}")
                        reachable.append(ieee)
                except Exception:  # noqa: BLE001
                    _log(f"discovery: no response {ieee}")
                    continue
            return reachable
        finally:
            await app.shutdown()

    reachable_ieees = asyncio.run(_probe_once())
    if len(reachable_ieees) == 1:
        return reachable_ieees[0]
    if len(reachable_ieees) > 1:
        raise RuntimeError(
            "Multiple reachable bulbs detected; power off extra study bulbs or set "
            f"target_id/target_ieee explicitly. Reachable IEEE: {', '.join(reachable_ieees)}"
        )
    raise RuntimeError("No reachable bulbs detected; specify target_id/target_ieee explicitly.")


class BulbEngine:
    """High-level engine API.

    Commands open a connection, execute, then disconnect.
    `blink()` always issues a final forced OFF before disconnecting.
    """

    def __init__(
        self,
        *,
        target_ieee: str | None = None,
        target_id: str | None = None,
        settings_path: Path | None = None,
    ) -> None:
        self._settings_path = settings_path or BULB_ENGINE_DEFAULTS_PATH
        self._settings = _load_json(self._settings_path)

        engine_cfg = self._section("engine")
        self._verbose = bool(engine_cfg.get("verbose", False))
        self._trace = bool(engine_cfg.get("trace", False))
        self._debug_errors = self._verbose or self._trace
        db_default = str(engine_cfg.get("database_path", "")).strip()
        database_path = os.environ.get("BULB_ENGINE_DB_PATH", db_default or str(DEFAULT_ZIGPY_DB_PATH))

        inventory_path = Path(
            os.environ.get("BULB_ENGINE_BULBS_PATH", str(DEFAULT_BULBS_JSON_PATH))
        ).expanduser().resolve()
        discovery_cfg = self._settings.get("discovery", {})
        if not isinstance(discovery_cfg, dict):
            raise RuntimeError("Defaults section 'discovery' must be an object.")

        use_cache = bool(discovery_cfg.get("use_cache", True))
        trust_cache_without_probe = bool(discovery_cfg.get("trust_cache_without_probe", True))
        cache_path_value = str(discovery_cfg.get("cache_path", "")).strip()
        cache_path = (
            Path(cache_path_value).expanduser().resolve()
            if cache_path_value
            else inventory_path.parent / ".bulb_engine_target_cache.json"
        )
        self._cache_path = cache_path
        self._selection_source: str | None = None
        self._selected_ieee: str | None = None
        init_timeout_seconds = float(discovery_cfg.get("init_timeout_seconds", 0.25))
        probe_timeout_seconds = float(discovery_cfg.get("probe_timeout_seconds", 0.2))

        cfg_target = str(engine_cfg.get("target_ieee", "")).strip()
        explicit_target = (
            target_id.strip()
            if isinstance(target_id, str) and target_id.strip()
            else (
                target_ieee.strip()
                if isinstance(target_ieee, str) and target_ieee.strip()
                else cfg_target
            )
        )

        try:
            resolved_serial_port, _ = resolve_serial_port(str(engine_cfg.get("serial_port", "auto")))
            self._log(f"Serial port resolved: {resolved_serial_port}")

            base_bulb_kwargs = {
                "database_path": database_path,
                "serial_port": resolved_serial_port,
                "match_text": str(engine_cfg.get("match_text", "")),
                "target_ieee": None,
                "baudrate": int(engine_cfg.get("baudrate", 115200)),
                "ota_enabled": bool(engine_cfg.get("ota_enabled", False)),
                "trace": self._trace,
                "verbose": self._verbose,
            }

            if explicit_target:
                selected_ieee = _target_to_ieee(explicit_target, inventory_path)
                selection_source = "explicit"
                self._log(f"discovery: explicit target requested: {explicit_target}")
            else:
                self._log(
                    f"discovery: cache enabled={use_cache}, trust_cache_without_probe={trust_cache_without_probe}, "
                    f"cache_path={cache_path}"
                )
                cached_ieee = _load_cached_target(cache_path) if use_cache else None
                if cached_ieee:
                    self._log(f"discovery: cache hit target_ieee={cached_ieee}")
                elif use_cache:
                    self._log("discovery: cache miss")
                if cached_ieee and trust_cache_without_probe:
                    selected_ieee = cached_ieee
                    selection_source = "cache"
                    self._log("discovery: using cached target without probe")
                else:
                    self._log("discovery: running live probe scan")
                    selected_ieee = _auto_select_reachable_ieee(
                        inventory_path=inventory_path,
                        bulb_kwargs=base_bulb_kwargs,
                        preferred_ieee=cached_ieee,
                        init_timeout_seconds=init_timeout_seconds,
                        probe_timeout_seconds=probe_timeout_seconds,
                        log=self._log,
                    )
                    selection_source = "discovery"
            if selected_ieee and use_cache:
                _save_cached_target(cache_path, selected_ieee)
                self._log(f"discovery: cache updated target_ieee={selected_ieee}")

            self._selection_source = selection_source
            self._selected_ieee = selected_ieee
            self._bulb_kwargs = {
                "database_path": database_path,
                "serial_port": resolved_serial_port,
                "match_text": str(engine_cfg.get("match_text", "")),
                "target_ieee": selected_ieee or None,
                "baudrate": int(engine_cfg.get("baudrate", 115200)),
                "ota_enabled": bool(engine_cfg.get("ota_enabled", False)),
                "trace": self._trace,
                "verbose": self._verbose,
            }
            self._log(
                f"Bulb selected: ieee={selected_ieee} source={selection_source} "
                f"inventory={inventory_path}"
            )
        except Exception as exc:  # noqa: BLE001
            self._raise_known_failure(exc)

    def close(self) -> None:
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
        def _execute() -> None:
            cfg = self._section("on")
            hue, saturation = _hex_to_hue_sat(str(color if color is not None else cfg["color"]))
            self._log("on: connecting")
            with Bulb(**self._bulb_kwargs) as bulb:
                self._log("on: connected, sending command")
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
                self._log("on: command completed")

        self._run_with_user_facing_errors(_execute)

    def off(
        self,
        *,
        transition_seconds: float | None = None,
        fast: bool | None = None,
        retries: int | None = None,
        retry_delay: float | None = None,
    ) -> None:
        def _execute() -> None:
            cfg = self._section("off")
            self._log("off: connecting")
            with Bulb(**self._bulb_kwargs) as bulb:
                self._log("off: connected, sending command")
                bulb.turn_off(
                    transition_seconds=float(
                        transition_seconds if transition_seconds is not None else cfg["transition_seconds"]
                    ),
                    fast=bool(fast if fast is not None else cfg["fast"]),
                    retries=int(retries if retries is not None else cfg["retries"]),
                    retry_delay=float(retry_delay if retry_delay is not None else cfg["retry_delay"]),
                )
                self._log("off: command completed")

        self._run_with_user_facing_errors(_execute)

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
        def _execute() -> None:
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

            self._log(
                f"blink: connecting (repeats={resolved_repeats}, on={resolved_ontime}s, off={resolved_offtime}s)"
            )
            blink_error: Exception | None = None
            with Bulb(**self._bulb_kwargs) as bulb:
                self._log("blink: connected, starting sequence")
                try:
                    for index in range(resolved_repeats):
                        self._log(f"blink: cycle {index + 1}/{resolved_repeats} on")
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
                        self._log(f"blink: cycle {index + 1}/{resolved_repeats} off")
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
                    self._log("blink: forcing final off")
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
            self._log("blink: sequence completed")

        self._run_with_user_facing_errors(_execute)

    def _section(self, name: str) -> dict[str, Any]:
        section = self._settings.get(name, {})
        if not isinstance(section, dict):
            raise RuntimeError(f"Defaults section '{name}' must be an object.")
        return section

    def _log(self, message: str) -> None:
        if self._verbose:
            print(f"[bulb_engine] {message}")

    def _run_with_user_facing_errors(self, action: Callable[[], None]) -> None:
        try:
            action()
        except BulbEngineUserError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_known_failure(exc)

    def _raise_known_failure(self, exc: Exception) -> None:
        mapped = self._map_known_failure(exc)
        if mapped is None:
            raise exc
        if self._debug_errors:
            raise BulbEngineUserError(
                f"{mapped} [debug: {type(exc).__name__}: {exc}]"
            ) from exc
        raise BulbEngineUserError(mapped) from None

    def _map_known_failure(self, exc: Exception) -> str | None:
        message = str(exc)
        lower = message.lower()

        if "multiple trusted candidates were found" in lower:
            return (
                "Multiple trusted Zigbee USB dongles were detected. "
                "Unplug extra dongles or set engine.serial_port explicitly."
            )

        if (
            "could not auto-detect a zigbee serial port." in lower
            or "could not auto-detect a trusted zigbee serial port." in lower
        ):
            return (
                "No Zigbee USB dongle was detected. "
                "Connect the dongle and retry, or set engine.serial_port explicitly."
            )

        if "no reachable bulbs detected" in lower:
            return (
                "No reachable study bulbs were detected. "
                "Power on exactly one study bulb, then retry or pass target_id/target_ieee explicitly."
            )

        if "multiple reachable bulbs detected" in lower:
            return message

        stale_cache_patterns = (
            "target bulb",
            "no paired light-like device was found",
            "could not choose a bulb automatically",
        )
        if self._selection_source == "cache" and any(item in lower for item in stale_cache_patterns):
            return (
                "Cached target appears stale and is no longer valid in the current environment. "
                f"Delete cache file {self._cache_path} or set target_id/target_ieee explicitly."
            )

        return None


def bulb_engine(
    *,
    target_ieee: str | None = None,
    target_id: str | None = None,
    settings_path: str | Path | None = None,
) -> BulbEngine:
    resolved_settings = Path(settings_path).expanduser().resolve() if settings_path else None
    return BulbEngine(
        target_ieee=target_ieee,
        target_id=target_id,
        settings_path=resolved_settings,
    )
