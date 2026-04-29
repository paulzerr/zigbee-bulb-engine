#!/usr/bin/env python3
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

REQUIRED_ARTIFACTS = (
    "zigpy.db",
    "bulbs.json",
)
OPTIONAL_ARTIFACTS = (
    "coordinator_backup.json",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Copy provisioned artifacts into bulb_engine runtime paths and "
            "optionally copy the study kit for future reprovisioning."
        )
    )
    parser.add_argument(
        "--artifacts-dir",
        required=True,
        help="Directory containing zigpy.db and bulbs.json produced by provisioning.",
    )
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parents[2]),
        help="Repository root (defaults to this project root).",
    )
    parser.add_argument(
        "--skip-study-kit-copy",
        action="store_true",
        help="Do not copy zigbee_sleep_study_kit into bulb_engine/study_kit.",
    )
    return parser.parse_args()


def _copy_artifacts(*, source_dir: Path, runtime_dir: Path) -> list[Path]:
    copied: list[Path] = []
    missing: list[Path] = []

    runtime_dir.mkdir(parents=True, exist_ok=True)
    (runtime_dir / "logs").mkdir(exist_ok=True)

    for name in REQUIRED_ARTIFACTS:
        src = source_dir / name
        if not src.exists():
            missing.append(src)
            continue
        dst = runtime_dir / name
        shutil.copy2(src, dst)
        copied.append(dst)

    if missing:
        missing_text = "\n".join(str(item) for item in missing)
        raise RuntimeError("Missing required artifacts:\n" + missing_text)

    for name in OPTIONAL_ARTIFACTS:
        src = source_dir / name
        if not src.exists():
            continue
        dst = runtime_dir / name
        shutil.copy2(src, dst)
        copied.append(dst)

    return copied


def _copy_study_kit(*, repo_root: Path) -> Path:
    source = repo_root / "zigbee_sleep_study_kit"
    destination = repo_root / "bulb_engine" / "study_kit"

    if not source.exists():
        raise RuntimeError(f"Study kit source path not found: {source}")

    if destination.exists():
        shutil.rmtree(destination)

    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns(
            "__pycache__",
            "*.pyc",
            ".venv",
            ".DS_Store",
            ".~lock.*",
        ),
    )
    return destination


def _write_engine_config(*, runtime_dir: Path) -> Path:
    config_path = runtime_dir / "config.engine.yaml"
    config_path.write_text(
        "\n".join(
            (
                "radio:",
                '  serial_port: "auto"',
                '  serial_glob: "/dev/serial/by-id/*Sonoff*Zigbee*"',
                "  baudrate: 115200",
                "  ota_enabled: false",
                "",
                "zigpy:",
                '  database_path: "./zigpy.db"',
                "  allow_auto_form: false",
                "  permit_join_on_startup: false",
                "",
                "study:",
                '  bulbs_inventory: "./bulbs.json"',
                '  log_dir: "./logs"',
                "  probe_timeout_seconds: 30",
                "  schedule: []",
                "",
            )
        ),
        encoding="utf-8",
    )
    return config_path


def main() -> int:
    args = parse_args()

    repo_root = Path(args.repo_root).expanduser().resolve()
    source_dir = Path(args.artifacts_dir).expanduser().resolve()
    runtime_dir = repo_root / "bulb_engine" / "runtime_assets"

    if not repo_root.exists():
        raise RuntimeError(f"repo_root does not exist: {repo_root}")
    if not source_dir.exists():
        raise RuntimeError(f"artifacts_dir does not exist: {source_dir}")

    copied_artifacts = _copy_artifacts(source_dir=source_dir, runtime_dir=runtime_dir)
    config_path = _write_engine_config(runtime_dir=runtime_dir)

    copied_kit: Path | None = None
    if not args.skip_study_kit_copy:
        copied_kit = _copy_study_kit(repo_root=repo_root)

    print("Engine integration complete.")
    print(f"Repository root: {repo_root}")
    print(f"Runtime assets: {runtime_dir}")
    for path in copied_artifacts:
        print(f"- copied artifact: {path}")
    print(f"- wrote config: {config_path}")
    if copied_kit is not None:
        print(f"- copied study kit: {copied_kit}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
