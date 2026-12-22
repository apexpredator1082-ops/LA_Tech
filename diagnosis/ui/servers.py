"""Registry and configuration for LA Tech FastAPI diagnostic servers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter

NodeRole = Literal["bench-local", "shop-lan", "node-53", "recovery-station", "apple-bench"]


@dataclass(frozen=True)
class FastAPIServerTarget:
    """Configuration target for a deployable FastAPI diagnosis server."""

    name: str
    role: NodeRole
    host: str
    port: int
    app_import: str
    read_only_enforced: bool = True
    notes: str = ""


DEFAULT_FASTAPI_SERVERS: tuple[FastAPIServerTarget, ...] = (
    FastAPIServerTarget(
        name="la-tech-shop-local",
        role="bench-local",
        host="127.0.0.1",
        port=9110,
        app_import="diagnosis.ui.app:app",
        notes="Standalone shop bench workstation (localhost-only default).",
    ),
    FastAPIServerTarget(
        name="la-tech-shop-lan",
        role="shop-lan",
        host="0.0.0.0",  # nosec B104
        port=9110,
        app_import="diagnosis.ui.app:app",
        notes="Shop LAN bench console accessible by local bench tablets/workstations. Set LA_TECH_AUTH_TOKEN to require a bearer token.",
    ),
    FastAPIServerTarget(
        name="la-tech-central-7900xtx",
        role="recovery-station",
        host="0.0.0.0",  # nosec B104
        port=9110,
        app_import="diagnosis.ui.app:app",
        notes="Central AMD Ryzen + RX 7900 XTX (24GB VRAM, 64GB RAM, NVMe/SSD vault) running shared ROCm Ollama (:11434) + PostgreSQL (:5199) hub. Set LA_TECH_AUTH_TOKEN to require a bearer token.",
    ),
    FastAPIServerTarget(
        name="la-tech-macbook-apple",
        role="apple-bench",
        host="127.0.0.1",
        port=9110,
        app_import="diagnosis.ui.app:app",
        notes="Parallel macOS MacBook bench node for native Apple Configurator 2 / DFU Revive / FileVault / iOS, offloading AI to central 7900 XTX.",
    ),
    FastAPIServerTarget(
        name="la-tech-node-53",
        role="node-53",
        host="127.0.0.1",
        port=9110,
        app_import="diagnosis.ui.app:app",
        notes="Build & verification site (.53) for developing and pushing repo updates.",
    ),
)


def build_placeholder_router() -> APIRouter:
    """Return an APIRouter listing registered FastAPI server targets."""
    router = APIRouter(prefix="/api/servers", tags=["servers"])

    @router.get("")
    def list_server_placeholders() -> list[dict[str, object]]:
        return [
            {
                "name": srv.name,
                "role": srv.role,
                "host": srv.host,
                "port": srv.port,
                "app_import": srv.app_import,
                "read_only_enforced": srv.read_only_enforced,
                "notes": srv.notes,
            }
            for srv in DEFAULT_FASTAPI_SERVERS
        ]

    return router
