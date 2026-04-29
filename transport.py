from __future__ import annotations

from typing import Any

from .port_discovery import resolve_serial_port


class LampTransport:
    """Thin adapter around FastSleepLamp with lazy dependency loading."""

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
        self._kwargs: dict[str, Any] = {
            "serial_port": serial_port,
            "database_path": database_path,
            "match_text": match_text,
            "target_ieee": target_ieee,
            "baudrate": baudrate,
            "ota_enabled": ota_enabled,
            "trace": trace,
        }
        self._lamp: Any | None = None
        self._resolved_port: str | None = None

    def _ensure_lamp(self) -> None:
        if self._lamp is not None:
            return
        if self._resolved_port is None:
            self._resolved_port, _ = resolve_serial_port(self._kwargs["serial_port"])
        from .controller import FastSleepLamp

        kwargs = dict(self._kwargs)
        kwargs["serial_port"] = self._resolved_port
        self._lamp = FastSleepLamp(**kwargs)

    def connect(self) -> None:
        self._ensure_lamp()
        try:
            self._lamp.connect()
        except Exception:
            # Reset failed controller instances so next retry gets a clean app loop.
            try:
                self._lamp.close()
            except Exception:  # noqa: BLE001
                pass
            self._lamp = None
            raise

    def close(self) -> None:
        if self._lamp is None:
            return
        try:
            self._lamp.close()
        finally:
            self._lamp = None

    def inspect_state(self) -> dict[str, int | bool | None]:
        if self._lamp is None:
            raise RuntimeError("Lamp is not connected. Call connect() first.")
        return self._lamp.inspect_state()

    def turn_on(
        self,
        *,
        brightness: int | None,
        hue: int | None,
        saturation: int | None,
        transition_seconds: float,
        fast: bool,
    ) -> None:
        self.connect()
        self._lamp.turn_on(
            brightness=brightness,
            hue=hue,
            saturation=saturation,
            transition_seconds=transition_seconds,
            fast=fast,
        )

    def turn_off(
        self,
        *,
        transition_seconds: float | None,
        fast: bool,
    ) -> None:
        self.connect()
        self._lamp.turn_off(
            transition_seconds=transition_seconds,
            fast=fast,
        )

    def set_brightness(
        self,
        level: int,
        *,
        transition_seconds: float,
        fast: bool,
    ) -> None:
        self.connect()
        self._lamp.set_brightness(
            level,
            transition_seconds=transition_seconds,
            fast=fast,
        )

    def set_color(
        self,
        *,
        hue: int,
        saturation: int,
        transition_seconds: float,
        fast: bool,
    ) -> None:
        self.connect()
        self._lamp.set_color(
            hue=hue,
            saturation=saturation,
            transition_seconds=transition_seconds,
            fast=fast,
        )
