from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class RetryConfig:
    retries: int = 5
    retry_delay: float = 2.0

    def __post_init__(self) -> None:
        if self.retries < 0:
            raise ValueError("retries must be greater than or equal to zero.")
        if self.retry_delay < 0:
            raise ValueError("retry_delay must be greater than or equal to zero.")


def resolve_retry_config(
    *,
    default_retries: int,
    default_retry_delay: float,
    retries: int | None,
    retry_delay: float | None,
) -> RetryConfig:
    return RetryConfig(
        retries=default_retries if retries is None else retries,
        retry_delay=default_retry_delay if retry_delay is None else retry_delay,
    )
