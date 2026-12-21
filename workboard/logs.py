"""Append-only error log in the data folder. Never log prompts or keys."""

from __future__ import annotations

import time
import traceback

from workboard import paths


def write(message: str, with_traceback: bool = False) -> None:
    try:
        path = paths.log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
            if with_traceback:
                handle.write(traceback.format_exc() + "\n")
    except OSError:
        pass
