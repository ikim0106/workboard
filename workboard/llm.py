"""Strict structured output from an OpenAI-compatible Responses API endpoint."""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable

from workboard import logs
from workboard.config import LLMConfig

Validator = Callable[[dict], "str | None"]

# python.org builds of Python on macOS ship without CA certificates until
# "Install Certificates.command" is run; fall back to the system bundle.
SYSTEM_CA_FILES = ("/etc/ssl/cert.pem", "/opt/homebrew/etc/ca-certificates/cert.pem", "/usr/local/etc/openssl/cert.pem")


def ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if context.cert_store_stats().get("x509_ca", 0) == 0:
        for path in SYSTEM_CA_FILES:
            if os.path.exists(path):
                context.load_verify_locations(cafile=path)
                break
    return context


class LLMError(Exception):
    pass


def structured(
    cfg: LLMConfig,
    model: str,
    system: str,
    user: str,
    schema_name: str,
    schema: dict,
) -> dict:
    key = cfg.api_key()
    if not key:
        raise LLMError("no API key: set llm.api_key_env or llm.api_key_command")
    body: dict = {
        "model": model,
        "input": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": schema_name,
                "strict": True,
                "schema": schema,
            }
        },
    }
    if cfg.reasoning_effort:
        body["reasoning"] = {"effort": cfg.reasoning_effort}
    request = urllib.request.Request(
        cfg.base_url + "/responses",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "workboard/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=cfg.timeout_seconds, context=ssl_context()) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        raise LLMError(f"HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise LLMError(str(error)) from error

    if data.get("error"):
        raise LLMError(str(data["error"]))
    text = "".join(
        part.get("text", "")
        for item in data.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    )
    try:
        return json.loads(text)
    except ValueError as error:
        raise LLMError("response was not JSON") from error


def structured_validated(
    cfg: LLMConfig,
    model: str,
    system: str,
    user: str,
    schema_name: str,
    schema: dict,
    validate: Validator,
    attempts: int = 2,
    call: Callable[..., dict] = structured,
) -> dict | None:
    """Return the first response that passes validation, or None."""
    for _ in range(attempts):
        try:
            result = call(cfg, model, system, user, schema_name, schema)
        except LLMError as error:
            logs.write(f"model call for {schema_name} failed: {error}")
            continue
        problem = validate(result)
        if problem is None:
            return result
        logs.write(f"model answer for {schema_name} rejected: {problem}")
    return None
