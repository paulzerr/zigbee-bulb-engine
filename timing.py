from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator


TRACE_LOGGER = logging.getLogger("sleep_lamp_fast.trace")


@dataclass(slots=True)
class TraceNode:
    name: str
    started_at: float
    duration_ms: float = 0.0
    children: list["TraceNode"] = field(default_factory=list)


class TraceRecorder:
    def __init__(self, *, enabled: bool) -> None:
        self.enabled = enabled
        self._stack: list[TraceNode] = []

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        if not self.enabled:
            yield
            return

        node = TraceNode(name=name, started_at=time.perf_counter())
        if self._stack:
            self._stack[-1].children.append(node)
        self._stack.append(node)

        try:
            yield
        finally:
            finished_at = time.perf_counter()
            self._stack.pop()
            node.duration_ms = (finished_at - node.started_at) * 1000
            if not self._stack:
                TRACE_LOGGER.info("\n%s", format_trace(node))


def format_trace(node: TraceNode, *, indent: int = 0) -> str:
    prefix = "  " * indent
    lines = [f"{prefix}{node.name}: {node.duration_ms:.1f} ms"]
    for child in node.children:
        lines.append(format_trace(child, indent=indent + 1))
    return "\n".join(lines)
