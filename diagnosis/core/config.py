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
    ai_engines: tuple[str, ...]
    ai_engine_timeout_seconds: float
    anthropic_api_key: str
    anthropic_base_url: str
    gemini_api_key: str
    openai_api_key: str
    ai_claude_model: str
    ai_gemini_model: str
    ai_openai_model: str
    pg_dsn: str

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

    port_raw = os.environ.get("LA_TECH_PORT", "9110").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 9110

    timeout_raw = os.environ.get("OLLAMA_TIMEOUT_SECONDS", "25").strip()
    try:
        timeout = float(timeout_raw)
    except ValueError:
        timeout = 25.0

    api_key = os.environ.get("OLLAMA_API_KEY", "").strip()
    default_url = "https://ollama.com" if api_key else "http://127.0.0.1:11434"
    base_url = (os.environ.get("OLLAMA_BASE_URL", "").strip() or default_url).rstrip("/")
    default_model = "deepseek-v3.1:671b-cloud" if "ollama.com" in base_url else "deepseek-r1:8b"
    model = os.environ.get("OLLAMA_MODEL", "").strip() or default_model

    VALID_ENGINES = ("ollama", "claude", "agy", "codex")
    engines_raw = os.environ.get("LA_TECH_AI_ENGINES", "ollama,claude,agy").strip()
    engines: tuple[str, ...] = tuple(
        e for e in (part.strip().lower() for part in engines_raw.split(",")) if e in VALID_ENGINES
    )
    if not engines:
        engines = ("ollama", "claude", "agy")

    engine_timeout = 120.0
    engine_timeout_raw = os.environ.get("AI_ENGINE_TIMEOUT_SECONDS", "120").strip()
    try:
        engine_timeout = float(engine_timeout_raw)
    except ValueError:
        pass
    if engine_timeout < timeout:
        engine_timeout = max(timeout, 30.0)

    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    anthropic_base = (
        os.environ.get("ANTHROPIC_BASE_URL", "").strip().rstrip("/")
        or "https://api.anthropic.com"
    )
    gemini_key = (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    claude_model = (
        os.environ.get("AI_CLAUDE_MODEL", "").strip()
        or os.environ.get("ANTHROPIC_DEFAULT_SONNET_MODEL", "").strip()
        or "claude-sonnet-5-5"
    )
    gemini_model = os.environ.get("AI_GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
    openai_model = os.environ.get("AI_OPENAI_MODEL", "").strip() or "gpt-4o-mini"

    # PostgreSQL work-order store (shop default port 5199; port always from DSN).
    pg_dsn = os.environ.get("LA_TECH_PG_DSN", "").strip()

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
        ai_engines=engines,
        ai_engine_timeout_seconds=engine_timeout,
        anthropic_api_key=anthropic_key,
        anthropic_base_url=anthropic_base,
        gemini_api_key=gemini_key,
        openai_api_key=openai_key,
        ai_claude_model=claude_model,
        ai_gemini_model=gemini_model,
        ai_openai_model=openai_model,
        pg_dsn=pg_dsn,
    )
