"""Config and the tiny amount of local state 14th Take keeps on your machine."""
from __future__ import annotations

import json
import os
import pathlib

PROJECT = pathlib.Path(__file__).resolve().parent.parent
STATE_DIR = PROJECT / ".fourteenthtake"
STATE_FILE = STATE_DIR / "state.json"
ENV_FILE = PROJECT / ".env"

CONTROL_HOSTS = {
    "aws-us-east-1": "control.green.us-east-1.aws.prod.archil.com",
    "aws-us-west-2": "control.green.us-west-2.aws.prod.archil.com",
    "aws-eu-west-1": "control.green.eu-west-1.aws.prod.archil.com",
    "gcp-us-central1": "control.blue.us-central1.gcp.prod.archil.com",
}

BOX_ROOT = "/root/fourteenthtake"
DEFAULT_IMAGE = "python:3.13"


def read_env_file(path: pathlib.Path = None) -> dict:
    path = path or ENV_FILE
    out = {}
    try:
        text = path.read_text()
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def env(name: str, default: str = "") -> str:
    """Process env wins, then .env next to the project."""
    if os.environ.get(name):
        return os.environ[name]
    return read_env_file().get(name, default)


def model_provider() -> dict:
    """Which model endpoint the in-box buyer should call.

    14th Take ships no model key of its own. The buyer runs inside the sandbox
    and calls a provider over the sandbox's network, which on Archil's Free plan
    is an allowlist that already includes every major model API.
    """
    if env("OPENAI_API_KEY"):
        return {
            "kind": "openai",
            "key": env("OPENAI_API_KEY"),
            "base": env("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            "model": env("ST_MODEL", "gpt-4o-mini"),
        }
    if env("ANTHROPIC_API_KEY"):
        return {
            "kind": "anthropic",
            "key": env("ANTHROPIC_API_KEY"),
            "base": env("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/"),
            "model": env("ST_MODEL", "claude-sonnet-4-5"),
        }
    return {"kind": "offline", "key": "", "base": "", "model": "heuristic"}


def archil_config() -> dict:
    region = env("ARCHIL_REGION", "aws-us-east-1")
    host = CONTROL_HOSTS.get(region)
    if host is None:
        raise SystemExit(
            "unknown ARCHIL_REGION %r; expected one of %s"
            % (region, ", ".join(sorted(CONTROL_HOSTS)))
        )
    return {"key": env("ARCHIL_API_KEY"), "region": region, "host": host}


def control_url(path: str) -> str:
    cfg = archil_config()
    return "https://%s%s" % (cfg["host"], path)


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))
