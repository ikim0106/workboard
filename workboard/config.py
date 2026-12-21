"""Local configuration, read from a TOML file outside the repository."""

from __future__ import annotations

import os
import subprocess
import tomllib
from dataclasses import dataclass

from workboard import paths


@dataclass(frozen=True)
class LLMConfig:
    """An OpenAI-compatible endpoint that serves the Responses API."""

    base_url: str
    classify_model: str
    digest_model: str
    api_key_env: str | None = None
    api_key_command: str | None = None
    reasoning_effort: str | None = "low"
    timeout_seconds: float = 30.0

    def api_key(self) -> str | None:
        if self.api_key_env and os.environ.get(self.api_key_env):
            return os.environ[self.api_key_env]
        if self.api_key_command:
            result = subprocess.run(
                self.api_key_command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            key = result.stdout.strip()
            return key or None
        return None


@dataclass(frozen=True)
class Config:
    llm: LLMConfig | None
    terminal_app: str = "ghostty"
    digest_open_command: tuple[str, ...] = ("open",)


def load() -> Config:
    path = paths.config_path()
    data: dict = {}
    if path.exists():
        with path.open("rb") as handle:
            data = tomllib.load(handle)

    llm = None
    section = data.get("llm") or {}
    model = section.get("model")
    classify_model = section.get("classify_model") or model
    digest_model = section.get("digest_model") or model
    if section.get("base_url") and classify_model and digest_model:
        llm = LLMConfig(
            base_url=section["base_url"].rstrip("/"),
            classify_model=classify_model,
            digest_model=digest_model,
            api_key_env=section.get("api_key_env"),
            api_key_command=section.get("api_key_command"),
            reasoning_effort=section.get("reasoning_effort", "low"),
            timeout_seconds=float(section.get("timeout_seconds", 30)),
        )

    terminal = (data.get("terminal") or {}).get("app", "ghostty")
    open_command = tuple((data.get("digest") or {}).get("open_command", ["open"]))
    return Config(llm=llm, terminal_app=terminal, digest_open_command=open_command)
