"""Where workboard keeps its data and reads its configuration."""

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
WB_SCRIPT = PACKAGE_DIR.parent / "bin" / "wb"


def home() -> Path:
    return Path(os.environ.get("WORKBOARD_HOME") or Path.home() / ".workboard")


def config_path() -> Path:
    default = Path.home() / ".config" / "workboard" / "config.toml"
    return Path(os.environ.get("WORKBOARD_CONFIG") or default)


def db_path() -> Path:
    return home() / "workboard.db"


def log_path() -> Path:
    return home() / "log" / "workboard.log"


def daily_dir() -> Path:
    return home() / "daily"


def backups_dir() -> Path:
    return home() / "backups"


def swiftbar_dir() -> Path:
    return home() / "swiftbar"
