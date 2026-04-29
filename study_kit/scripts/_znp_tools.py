from __future__ import annotations

import json
import pkgutil
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class ToolSelection:
    module: str
    command: list[str]


def list_tool_modules() -> list[str]:
    import zigpy_znp.tools

    return sorted(module.name for module in pkgutil.iter_modules(zigpy_znp.tools.__path__))


def choose_tool_module(mode: str, explicit_module: str | None = None) -> str:
    if explicit_module:
        return explicit_module

    modules = list_tool_modules()
    if mode == "backup":
        preferred = ["network_backup", "backup", "backup_network"]
        keywords = ("backup",)
    elif mode == "restore":
        preferred = ["network_restore", "restore", "restore_network"]
        keywords = ("restore",)
    else:
        raise RuntimeError(f"Unsupported mode: {mode}")

    for module in preferred:
        if module in modules:
            return module

    for module in modules:
        if all(keyword in module for keyword in keywords) and "network" in module:
            return module

    raise RuntimeError(
        f"No suitable zigpy_znp.tools module found for {mode}. "
        f"Available modules: {', '.join(modules)}"
    )


def fetch_help_text(module: str) -> str:
    command = [sys.executable, "-m", f"zigpy_znp.tools.{module}", "--help"]
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        stderr = result.stderr.strip()
        stdout = result.stdout.strip()
        raise RuntimeError(
            f"Failed to run {' '.join(command)}.\nstdout:\n{stdout}\nstderr:\n{stderr}"
        )
    return (result.stdout or "") + "\n" + (result.stderr or "")


def build_tool_command(
    *,
    module: str,
    mode: str,
    serial_port: str,
    backup_path: str,
    extra_args: list[str],
) -> list[str]:
    help_text = fetch_help_text(module)
    cmd = [sys.executable, "-m", f"zigpy_znp.tools.{module}"]

    device_opt = _pick_option(help_text, ["--device", "--serial", "--port", "-d"])
    if device_opt:
        cmd += [device_opt, serial_port]
    else:
        cmd += [serial_port]

    if mode == "backup":
        file_opt = _pick_option(help_text, ["--output", "--out", "-o", "--backup"])
    else:
        file_opt = _pick_option(help_text, ["--input", "--in", "-i", "--backup"])

    if file_opt:
        cmd += [file_opt, backup_path]
    else:
        cmd += [backup_path]

    cmd += extra_args
    return cmd


def run_tool_and_save_metadata(
    *,
    mode: str,
    module: str,
    command: list[str],
    metadata_path: str,
) -> None:
    result = subprocess.run(command, check=False, capture_output=True, text=True)

    metadata = {
        "mode": mode,
        "module": module,
        "command": command,
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }

    output_path = Path(metadata_path).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")

    if result.returncode != 0:
        raise RuntimeError(
            "zigpy-znp tool failed. "
            f"See metadata log: {output_path}\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )


def _pick_option(help_text: str, options: list[str]) -> str | None:
    for option in options:
        pattern = rf"(?<!\w){re.escape(option)}(?!\w)"
        if re.search(pattern, help_text):
            return option
    return None
