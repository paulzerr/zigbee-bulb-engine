#!/usr/bin/env python3
from __future__ import annotations

from _common import discover_ports


def main() -> int:
    candidates = discover_ports()
    if not candidates:
        print("No serial ports found.")
        return 1

    print("Serial port candidates (best first):")
    for item in candidates:
        print(
            f"- {item.port} trusted={item.trusted} likely={item.likely} "
            f"score={item.score} desc={item.description!r} "
            f"mfr={item.manufacturer!r} product={item.product!r}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
