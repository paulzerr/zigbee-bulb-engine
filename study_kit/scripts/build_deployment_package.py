#!/usr/bin/env python3
from __future__ import annotations

import argparse
import shutil
from pathlib import Path


REQUIRED_FILES = (
    "zigpy.db",
    "bulbs.json",
    "coordinator_backup.json",
    "requirements.txt",
    "config.yaml",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a deployment package directory with all required artifacts."
    )
    parser.add_argument("--source-dir", required=True, help="Golden/deployment artifacts directory.")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--run-script",
        default="./run_study.py",
        help="Path to runtime script to include in package.",
    )
    return parser.parse_args()


def copy_required(source_dir: Path, output_dir: Path) -> None:
    missing: list[str] = []

    for name in REQUIRED_FILES:
        source_path = source_dir / name
        if not source_path.exists():
            missing.append(str(source_path))
            continue

        target_path = output_dir / name
        shutil.copy2(source_path, target_path)

    if missing:
        raise RuntimeError("Missing required files:\n" + "\n".join(missing))


def main() -> int:
    args = parse_args()

    source_dir = Path(args.source_dir).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    run_script = Path(args.run_script).expanduser().resolve()

    if not source_dir.exists():
        raise RuntimeError(f"source_dir does not exist: {source_dir}")
    if not run_script.exists():
        raise RuntimeError(f"run_script does not exist: {run_script}")

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "logs").mkdir(exist_ok=True)

    copy_required(source_dir, output_dir)
    shutil.copy2(run_script, output_dir / "run_study.py")

    print(f"Deployment package created at: {output_dir}")
    print("Included files:")
    for path in sorted(output_dir.iterdir()):
        if path.is_file():
            print(f"- {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
