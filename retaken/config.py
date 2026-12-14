"""Config, standardized VM providers, and minimal local state kept by Retaken."""
from __future__ import annotations

import contextvars
import json
import os
import pathlib

PROJECT = pathlib.Path(__file__).resolve().parent.parent
STATE_DIR = PROJECT / ".retaken"
STATE_FILE = STATE_DIR / "state.json"
ENV_FILE = PROJECT / ".env"

CONTROL_HOSTS = {
    "aws-us-east-1": "control.green.us-east-1.aws.prod.archil.com",
    "aws-us-west-2": "control.green.us-west-2.aws.prod.archil.com",
    "aws-eu-west-1": "control.green.eu-west-1.aws.prod.archil.com",
    "gcp-us-central1": "control.blue.us-central1.gcp.prod.archil.com",
}

BOX_ROOT = "/root/retaken"
DEFAULT_IMAGE = "python:3.13"
DEFAULT_DOCKER_IMAGE = "python:3.13-slim"
VALID_VM_PROVIDERS = ("archil", "docker", "http", "local")

_BYOK: contextvars.ContextVar = contextvars.ContextVar("retaken_byok", default=None)


def push_byok(overrides: dict):
    """Attach per-request BYOK credentials in memory (never persisted to disk)."""
    clean = {k: str(v).strip() for k, v in (overrides or {}).items() if v is not None and str(v).strip()}
    return _BYOK.set(clean or None)


def pop_byok(token) -> None:
    if token is not None:
        _BYOK.reset(token)


def current_byok() -> dict:
    return _BYOK.get() or {}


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
    """Which model endpoint the in-box buyer/prep should call.

    Resolution order:
      1. Active per-request BYOK context (in memory only, never touches disk)
      2. Process env / .env OPENAI_API_KEY or ANTHROPIC_API_KEY
      3. Deterministic offline heuristic
    """
    byok = current_byok()
    byok_kind = (byok.get("model_provider") or "").lower()
    byok_key = byok.get("model_key") or ""
    byok_base = (byok.get("model_base") or "").rstrip("/")
    byok_model = byok.get("model_name") or ""

    if byok_kind == "offline":
        return {"kind": "offline", "key": "", "base": "", "model": "heuristic", "source": "byok"}

    if byok_key or (byok_kind in ("openai", "anthropic") and byok_base):
        kind = byok_kind if byok_kind in ("openai", "anthropic") else "openai"
        if kind == "anthropic":
            return {
                "kind": "anthropic",
                "key": byok_key,
                "base": byok_base or "https://api.anthropic.com",
                "model": byok_model or "claude-sonnet-4-5",
                "source": "byok",
            }
        key = byok_key
        if not key and byok_base and any(h in byok_base for h in ("localhost", "127.0.0.1")):
            key = "local"
        if key:
            return {
                "kind": "openai",
                "key": key,
                "base": byok_base or "https://api.openai.com/v1",
                "model": byok_model or "gpt-4o-mini",
                "source": "byok",
            }

    if env("OPENAI_API_KEY"):
        return {
            "kind": "openai",
            "key": env("OPENAI_API_KEY"),
            "base": env("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            "model": env("ST_MODEL", "gpt-4o-mini"),
            "source": "env",
        }
    if env("ANTHROPIC_API_KEY"):
        return {
            "kind": "anthropic",
            "key": env("ANTHROPIC_API_KEY"),
            "base": env("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/"),
            "model": env("ST_MODEL", "claude-sonnet-4-5"),
            "source": "env",
        }
    return {"kind": "offline", "key": "", "base": "", "model": "heuristic", "source": "none"}


def archil_config() -> dict:
    byok = current_byok()
    region = byok.get("archil_region") or env("ARCHIL_REGION", "aws-us-east-1")
    base = (byok.get("archil_base") or env("ARCHIL_BASE_URL", "")).rstrip("/")
    if base and not (base.startswith("https://") or base.startswith("http://")):
        raise SystemExit("invalid ARCHIL_BASE_URL %r; expected http(s)://..." % base)
    host = CONTROL_HOSTS.get(region)
    if host is None and not base:
        raise SystemExit(
            "unknown ARCHIL_REGION %r; expected one of %s"
            % (region, ", ".join(sorted(CONTROL_HOSTS)))
        )
    byok_key = byok.get("archil_key") or ""
    env_key = env("ARCHIL_API_KEY")
    key = byok_key or env_key
    source = "byok" if byok_key else ("env" if env_key else "none")
    image = byok.get("archil_image") or env("ARCHIL_IMAGE", DEFAULT_IMAGE)
    return {
        "key": key,
        "region": region,
        "host": host or "",
        "base": base,
        "image": image or DEFAULT_IMAGE,
        "source": source,
    }


def docker_config() -> dict:
    byok = current_byok()
    byok_host = byok.get("docker_host") or ""
    env_host = env("DOCKER_HOST", "")
    host = byok_host or env_host
    byok_image = byok.get("docker_image") or ""
    env_image = env("RETAKEN_DOCKER_IMAGE", "") or env("DOCKER_IMAGE", "")
    image = byok_image or env_image or DEFAULT_DOCKER_IMAGE
    source = "byok" if (byok_host or byok_image or byok.get("vm_provider") == "docker") else ("env" if env_host else "local")
    return {
        "host": host,
        "image": image,
        "source": source,
    }


def http_vm_config() -> dict:
    """Standardized Retaken HTTP VM Adapter v1 configuration."""
    byok = current_byok()
    byok_url = (byok.get("vm_url") or "").rstrip("/")
    env_url = env("RETAKEN_VM_URL", "").rstrip("/")
    url = byok_url or env_url
    if url and not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("invalid HTTP VM URL %r; expected http(s)://..." % url)
    byok_tok = byok.get("vm_token") or ""
    env_tok = env("RETAKEN_VM_TOKEN", "")
    token = byok_tok or env_tok
    image = byok.get("vm_image") or env("RETAKEN_VM_IMAGE", DEFAULT_IMAGE)
    header = byok.get("vm_header") or env("RETAKEN_VM_HEADER", "Authorization")
    source = "byok" if (byok_url or byok_tok) else ("env" if env_url else "none")
    return {
        "url": url,
        "token": token,
        "image": image or DEFAULT_IMAGE,
        "header": header or "Authorization",
        "source": source,
    }


def vm_provider() -> dict:
    """Resolved default VM backend across Archil, Docker, standardized HTTP, or Local."""
    byok = current_byok()
    requested = (byok.get("vm_provider") or env("RETAKEN_VM_PROVIDER", "")).strip().lower()
    archil = archil_config()
    http_cfg = http_vm_config()
    docker_cfg = docker_config()

    if requested in VALID_VM_PROVIDERS:
        kind = requested
    elif archil["key"]:
        kind = "archil"
    elif http_cfg["url"]:
        kind = "http"
    elif docker_cfg["host"]:
        kind = "docker"
    else:
        kind = "local"

    source = "byok" if byok.get("vm_provider") else (
        archil["source"] if kind == "archil" else
        http_cfg["source"] if kind == "http" else
        docker_cfg["source"] if kind == "docker" else "default"
    )
    return {
        "kind": kind,
        "source": source,
        "archil": archil,
        "docker": docker_cfg,
        "http": http_cfg,
    }


def control_url(path: str) -> str:
    cfg = archil_config()
    if cfg.get("base"):
        return "%s%s" % (cfg["base"], path)
    return "https://%s%s" % (cfg["host"], path)


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))
