from __future__ import annotations

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
RUNTIME_ASSETS_DIR = PACKAGE_ROOT / "runtime_assets"
DEFAULT_ZIGPY_DB_PATH = RUNTIME_ASSETS_DIR / "zigpy.db"
DEFAULT_BULBS_JSON_PATH = RUNTIME_ASSETS_DIR / "bulbs.json"
DEFAULT_COORDINATOR_BACKUP_PATH = RUNTIME_ASSETS_DIR / "coordinator_backup.json"
DEFAULT_RUNTIME_CONFIG_PATH = RUNTIME_ASSETS_DIR / "config.engine.yaml"
DEFAULT_LOG_DIR = RUNTIME_ASSETS_DIR / "logs"
SIMPLE_ENGINE_DEFAULTS_PATH = PACKAGE_ROOT / "simple_engine_defaults.json"
