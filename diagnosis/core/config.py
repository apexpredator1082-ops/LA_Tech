"""Environment and .env configuration loader for LA Tech shop nodes."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DIAGNOSIS_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_PATH = REPO_ROOT / ".env"


def load_dotenv_file(env_path: Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    """Load KEY=VALUE pairs from a .env file into os.environ without overwriting existing vars."""
    loaded: dict[str, str] = {}
    if not env_path.exists():
        return loaded
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return loaded

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if not key:
            continue
        loaded[key] = val
        os.environ.setdefault(key, val)
    return loaded


@dataclass(frozen=True)
class Settings:
    """Resolved runtime settings for the LA Tech diagnosis server and CLI."""

    repo_root: Path
    logs_dir: Path
    manuals_dir: Path
    manuals_cache_dir: Path
    host: str
    port: int
    ollama_base_url: str
    ollama_api_key: str
    ollama_model: str
    ollama_timeout_seconds: float

    @property
    def ollama_configured(self) -> bool:
        return bool(self.ollama_api_key or self.ollama_base_url)


def get_settings(env_path: Path = DEFAULT_ENV_PATH) -> Settings:
    """Load .env (if present) and return resolved Settings."""
    load_dotenv_file(env_path)
    logs_override = os.environ.get("LA_TECH_LOGS_DIR", "").strip()
    logs_dir = Path(logs_override) if logs_override else (DIAGNOSIS_ROOT / "logs")
    manuals_dir = DIAGNOSIS_ROOT / "manuals"
    manuals_cache_dir = logs_dir / "manuals_cache"

    port_raw = os.environ.get("LA_TECH_PORT", "8765").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 8765

    timeout_raw = os.environ.get("OLLAMA_TIMEOUT_SECONDS", "25").strip()
    try:
        timeout = float(timeout_raw)
    except ValueError:
        timeout = 25.0

    api_key = os.environ.get("OLLAMA_API_KEY", "").strip()
    default_url = "https://ollama.com" if api_key else "http://127.0.0.1:11434"
    base_url = (os.environ.get("OLLAMA_BASE_URL", "").strip() or default_url).rstrip("/")
    default_model = "gpt-oss:120b-cloud" if "ollama.com" in base_url else "llama3.2:3b"
    model = os.environ.get("OLLAMA_MODEL", "").strip() or default_model

    return Settings(
        repo_root=REPO_ROOT,
        logs_dir=logs_dir,
        manuals_dir=manuals_dir,
        manuals_cache_dir=manuals_cache_dir,
        host=os.environ.get("LA_TECH_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=port,
        ollama_base_url=base_url,
        ollama_api_key=api_key,
        ollama_model=model,
        ollama_timeout_seconds=timeout,
    )
