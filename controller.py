#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import zigpy.config as zigpy_conf
from zigpy.device import Device
from zigpy.zcl.clusters.general import LevelControl, OnOff
from zigpy.zcl.clusters.lighting import Color
from zigpy_znp.zigbee.application import ControllerApplication

from .port_discovery import resolve_serial_port
from .timing import TraceRecorder


def has_onoff_cluster(device: Device) -> bool:
    try:
        device.find_cluster(OnOff.cluster_id)
    except ValueError:
        return False
    return True


def has_color_cluster(device: Device) -> bool:
    try:
        device.find_cluster(Color.cluster_id)
    except ValueError:
        return False
    return True


def describe_device(device: Device) -> str:
    return (
        f"ieee={device.ieee} nwk=0x{int(device.nwk):04x} "
        f"manufacturer={device.manufacturer!r} model={device.model!r}"
    )


def matches_filter(
    device: Device,
    *,
    target_ieee: str | None,
    match_text: str,
) -> bool:
    if not has_onoff_cluster(device):
        return False

    if target_ieee:
        return str(device.ieee).lower() == target_ieee.lower()

    if not match_text:
        return True

    haystack = " ".join(
        part for part in (device.manufacturer, device.model) if part
    ).lower()
    return match_text.lower() in haystack


def choose_device(
    devices: list[Device],
    *,
    target_ieee: str | None,
    match_text: str,
) -> Device:
    candidates = [device for device in devices if has_onoff_cluster(device)]

    if target_ieee:
        matches = [
            device
            for device in candidates
            if str(device.ieee).lower() == target_ieee.lower()
        ]
        if len(matches) == 1:
            return matches[0]
        raise RuntimeError(f"Target bulb {target_ieee} was not found in the Zigbee database.")

    strict = [
        device
        for device in candidates
        if matches_filter(device, target_ieee=None, match_text=match_text)
    ]
    if len(strict) == 1:
        return strict[0]
    if len(strict) > 1:
        raise RuntimeError(
            "More than one bulb matched match_text. Set target_ieee explicitly."
        )

    if len(candidates) == 1:
        return candidates[0]

    if not candidates:
        raise RuntimeError("No paired light-like device was found in the Zigbee database.")

    raise RuntimeError(
        "Could not choose a bulb automatically. Set match_text or target_ieee explicitly."
    )


async def ensure_initialized(device: Device) -> None:
    task = device.schedule_initialize()
    if task is not None:
        await task
    if not device.is_initialized:
        raise RuntimeError(f"Device did not initialize cleanly: {describe_device(device)}")


def build_zigpy_config(
    *,
    serial_port: str,
    database_path: str,
    baudrate: int,
    ota_enabled: bool,
) -> dict[str, Any]:
    return {
        zigpy_conf.CONF_DEVICE: {
            zigpy_conf.CONF_DEVICE_PATH: serial_port,
            zigpy_conf.CONF_DEVICE_BAUDRATE: baudrate,
            zigpy_conf.CONF_DEVICE_FLOW_CONTROL: None,
        },
        zigpy_conf.CONF_DATABASE: str(Path(database_path).expanduser().resolve()),
        zigpy_conf.CONF_OTA: {
            zigpy_conf.CONF_OTA_ENABLED: ota_enabled,
        },
    }


def transition_tenths(seconds: float | None) -> int | None:
    if seconds is None:
        return None
    if seconds <= 0:
        return 1
    return max(1, round(seconds * 10))


def validate_brightness(level: int) -> None:
    if not 1 <= level <= 254:
        raise ValueError("Brightness must be between 1 and 254.")


def validate_hue(hue: int) -> None:
    if not 0 <= hue <= 254:
        raise ValueError("Hue must be between 0 and 254.")


def validate_saturation(saturation: int) -> None:
    if not 0 <= saturation <= 254:
        raise ValueError("Saturation must be between 0 and 254.")


class _AsyncFastSleepLamp:
    def __init__(
        self,
        *,
        serial_port: str,
        database_path: str,
        match_text: str,
        target_ieee: str | None,
        baudrate: int,
        ota_enabled: bool,
        trace: bool,
    ) -> None:
        self.serial_port = serial_port
        self.database_path = database_path
        self.match_text = match_text
        self.target_ieee = target_ieee
        self.baudrate = baudrate
        self.ota_enabled = ota_enabled
        self.trace = TraceRecorder(enabled=trace)
        self._lock = asyncio.Lock()
        self._app: ControllerApplication | None = None
        self._device: Device | None = None
        self._resolved_port: str | None = None

    async def connect(self) -> None:
        with self.trace.span("connect"):
            async with self._lock:
                if self._app is not None and self._device is not None:
                    return

                with self.trace.span("resolve_serial_port"):
                    resolved_port, _ = resolve_serial_port(self.serial_port)

                with self.trace.span("ControllerApplication.new"):
                    app = await ControllerApplication.new(
                        build_zigpy_config(
                            serial_port=resolved_port,
                            database_path=self.database_path,
                            baudrate=self.baudrate,
                            ota_enabled=self.ota_enabled,
                        )
                    )

                try:
                    with self.trace.span("resolve_target_device"):
                        device = choose_device(
                            [
                                candidate
                                for candidate in app.devices.values()
                                if candidate.ieee != app.state.node_info.ieee
                            ],
                            target_ieee=self.target_ieee,
                            match_text=self.match_text,
                        )

                    with self.trace.span("ensure_initialized"):
                        await ensure_initialized(device)
                except Exception:
                    await app.shutdown()
                    raise

                self._app = app
                self._device = device
                self._resolved_port = resolved_port

    async def close(self) -> None:
        with self.trace.span("close"):
            async with self._lock:
                if self._app is None:
                    self._device = None
                    self._resolved_port = None
                    return
                await self._app.shutdown()
                self._app = None
                self._device = None
                self._resolved_port = None

    async def inspect_state(self) -> dict[str, int | bool | None]:
        with self.trace.span("inspect_state"):
            async with self._lock:
                device = self._require_device()
                state: dict[str, int | bool | None] = {
                    "on_off": None,
                    "brightness": None,
                    "hue": None,
                    "saturation": None,
                }

                with self.trace.span("read_on_off"):
                    success, _ = await device.find_cluster(OnOff.cluster_id).read_attributes(
                        ["on_off"],
                        allow_cache=False,
                    )
                    if "on_off" in success:
                        state["on_off"] = bool(success["on_off"])

                try:
                    level = device.find_cluster(LevelControl.cluster_id)
                except ValueError:
                    level = None
                if level is not None:
                    with self.trace.span("read_brightness"):
                        success, _ = await level.read_attributes(
                            ["current_level"],
                            allow_cache=False,
                        )
                        if "current_level" in success:
                            state["brightness"] = int(success["current_level"])

                try:
                    color = device.find_cluster(Color.cluster_id)
                except ValueError:
                    color = None
                if color is not None:
                    with self.trace.span("read_color"):
                        success, _ = await color.read_attributes(
                            ["current_hue", "current_saturation"],
                            allow_cache=False,
                        )
                        if "current_hue" in success:
                            state["hue"] = int(success["current_hue"])
                        if "current_saturation" in success:
                            state["saturation"] = int(success["current_saturation"])

                return state

    async def turn_on(
        self,
        *,
        brightness: int | None = None,
        hue: int | None = None,
        saturation: int | None = None,
        transition_seconds: float = 0.1,
        fast: bool = True,
    ) -> None:
        if brightness is not None:
            validate_brightness(brightness)
        if hue is not None:
            validate_hue(hue)
        if saturation is not None:
            validate_saturation(saturation)
        if (hue is None) != (saturation is None):
            raise ValueError("turn_on() requires both hue and saturation when setting color.")

        with self.trace.span("turn_on"):
            async with self._lock:
                device = self._require_device()
                expect_reply = not fast
                on_off = device.find_cluster(OnOff.cluster_id)

                with self.trace.span("send_on"):
                    await on_off.on(expect_reply=expect_reply)

                if brightness is not None:
                    try:
                        level = device.find_cluster(LevelControl.cluster_id)
                    except ValueError as exc:
                        raise RuntimeError(
                            "Device does not expose Zigbee brightness control."
                        ) from exc

                    with self.trace.span("send_brightness"):
                        await level.move_to_level_with_on_off(
                            level=brightness,
                            transition_time=transition_tenths(transition_seconds),
                            expect_reply=expect_reply,
                        )

                if hue is not None and saturation is not None:
                    try:
                        color = device.find_cluster(Color.cluster_id)
                    except ValueError as exc:
                        raise RuntimeError("Device does not expose Zigbee color control.") from exc

                    with self.trace.span("send_color"):
                        await color.move_to_hue_and_saturation(
                            hue=hue,
                            saturation=saturation,
                            transition_time=transition_tenths(transition_seconds),
                            expect_reply=expect_reply,
                        )

    async def turn_off(
        self,
        *,
        transition_seconds: float | None = None,
        fast: bool = True,
    ) -> None:
        with self.trace.span("turn_off"):
            with self.trace.span("turn_off_lock"):
                async with self._lock:
                    device = self._require_device()
                    expect_reply = not fast

                    try:
                        level = device.find_cluster(LevelControl.cluster_id)
                    except ValueError:
                        level = None

                    if transition_seconds is not None and level is not None:
                        with self.trace.span("send_off_level"):
                            await level.move_to_level_with_on_off(
                                level=0,
                                transition_time=transition_tenths(transition_seconds),
                                expect_reply=expect_reply,
                            )
                        return

                    with self.trace.span("send_off"):
                        await device.find_cluster(OnOff.cluster_id).off(
                            expect_reply=expect_reply
                        )

    async def set_brightness(
        self,
        level: int,
        *,
        transition_seconds: float = 0.1,
        fast: bool = True,
    ) -> None:
        validate_brightness(level)
        with self.trace.span("set_brightness"):
            async with self._lock:
                device = self._require_device()
                try:
                    cluster = device.find_cluster(LevelControl.cluster_id)
                except ValueError as exc:
                    raise RuntimeError("Device does not expose Zigbee brightness control.") from exc

                with self.trace.span("send_brightness"):
                    await cluster.move_to_level_with_on_off(
                        level=level,
                        transition_time=transition_tenths(transition_seconds),
                        expect_reply=not fast,
                    )

    async def set_color(
        self,
        *,
        hue: int,
        saturation: int,
        transition_seconds: float = 0.1,
        fast: bool = True,
    ) -> None:
        validate_hue(hue)
        validate_saturation(saturation)
        with self.trace.span("set_color"):
            async with self._lock:
                device = self._require_device()
                try:
                    cluster = device.find_cluster(Color.cluster_id)
                except ValueError as exc:
                    raise RuntimeError("Device does not expose Zigbee color control.") from exc

                with self.trace.span("send_color"):
                    await cluster.move_to_hue_and_saturation(
                        hue=hue,
                        saturation=saturation,
                        transition_time=transition_tenths(transition_seconds),
                        expect_reply=not fast,
                    )

    def _require_device(self) -> Device:
        if self._app is None or self._device is None:
            raise RuntimeError("Lamp is not connected. Call connect() first.")
        return self._device


class FastSleepLamp:
    def __init__(
        self,
        *,
        serial_port: str = "auto",
        database_path: str,
        match_text: str = "OSRAM",
        target_ieee: str | None = None,
        baudrate: int = 115200,
        ota_enabled: bool = False,
        trace: bool = False,
    ) -> None:
        if not database_path:
            raise ValueError("database_path is required.")
        if baudrate <= 0:
            raise ValueError("baudrate must be greater than zero.")

        self._kwargs = {
            "serial_port": serial_port,
            "database_path": database_path,
            "match_text": match_text,
            "target_ieee": target_ieee,
            "baudrate": baudrate,
            "ota_enabled": ota_enabled,
            "trace": trace,
        }
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._controller: _AsyncFastSleepLamp | None = None
        self._ready = threading.Event()
        self._start_error: BaseException | None = None

    def connect(self) -> None:
        self._ensure_thread_started()
        assert self._controller is not None
        self._submit(self._controller.connect()).result()

    def close(self) -> None:
        if self._thread is None or self._loop is None or self._controller is None:
            return

        try:
            self._submit(self._controller.close()).result()
        finally:
            loop = self._loop
            thread = self._thread
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5.0)
            self._loop = None
            self._thread = None
            self._controller = None
            self._ready = threading.Event()
            self._start_error = None

    def inspect_state(self) -> dict[str, int | bool | None]:
        self._ensure_thread_started()
        assert self._controller is not None
        return self._submit(self._controller.inspect_state()).result()

    def turn_on(
        self,
        *,
        brightness: int | None = None,
        hue: int | None = None,
        saturation: int | None = None,
        transition_seconds: float = 0.1,
        fast: bool = True,
    ) -> None:
        self._ensure_thread_started()
        assert self._controller is not None
        self._submit(
            self._controller.turn_on(
                brightness=brightness,
                hue=hue,
                saturation=saturation,
                transition_seconds=transition_seconds,
                fast=fast,
            )
        ).result()

    def turn_off(
        self,
        *,
        transition_seconds: float | None = None,
        fast: bool = True,
    ) -> None:
        self._ensure_thread_started()
        assert self._controller is not None
        self._submit(
            self._controller.turn_off(
                transition_seconds=transition_seconds,
                fast=fast,
            )
        ).result()

    def set_brightness(
        self,
        level: int,
        *,
        transition_seconds: float = 0.1,
        fast: bool = True,
    ) -> None:
        self._ensure_thread_started()
        assert self._controller is not None
        self._submit(
            self._controller.set_brightness(
                level,
                transition_seconds=transition_seconds,
                fast=fast,
            )
        ).result()

    def set_color(
        self,
        *,
        hue: int,
        saturation: int,
        transition_seconds: float = 0.1,
        fast: bool = True,
    ) -> None:
        self._ensure_thread_started()
        assert self._controller is not None
        self._submit(
            self._controller.set_color(
                hue=hue,
                saturation=saturation,
                transition_seconds=transition_seconds,
                fast=fast,
            )
        ).result()

    def _ensure_thread_started(self) -> None:
        if self._thread is not None:
            return

        self._ready = threading.Event()
        self._start_error = None

        def runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            self._controller = _AsyncFastSleepLamp(**self._kwargs)
            self._ready.set()

            try:
                loop.run_forever()
            except BaseException as exc:  # noqa: BLE001
                self._start_error = exc
                raise
            finally:
                if self._controller is not None:
                    loop.run_until_complete(self._controller.close())
                loop.close()

        self._thread = threading.Thread(
            target=runner,
            name="sleep-lamp-fast",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait()

        if self._start_error is not None:
            self._thread = None
            raise RuntimeError("Could not start the fast sleep lamp controller.") from self._start_error

    def _submit(self, coroutine: Any) -> Any:
        if self._loop is None:
            raise RuntimeError("The controller event loop is not running.")
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop)
