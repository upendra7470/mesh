"""Resolve the platform's local configuration directory."""

import os
import sys
from pathlib import Path


def config_dir() -> Path:
    # Tests set MESH_HOME so they never touch your real accounts or profile.
    override = os.environ.get("MESH_HOME")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Mesh"
    if sys.platform == "win32":
        app_data = os.environ.get("LOCALAPPDATA")
        base = Path(app_data) if app_data else Path.home() / "AppData" / "Local"
        return base / "Mesh"
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    base = xdg_config if xdg_config.is_absolute() else Path.home() / ".config"
    return base / "mesh"
