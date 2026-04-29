from __future__ import annotations

import time
from collections.abc import Callable
import sys

from .retrying import RetryConfig, resolve_retry_config
from .transport import LampTransport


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
