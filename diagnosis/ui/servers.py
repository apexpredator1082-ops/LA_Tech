"""Placeholder registry and configuration for LA Tech FastAPI diagnostic servers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter

NodeRole = Literal["bench-local", "node-53", "recovery-station"]


@dataclass(frozen=True)
class FastAPIServerTarget:
    """Configuration placeholder for a deployable FastAPI diagnosis server."""

    name: str
    role: NodeRole
    host: str
    port: int
    app_import: str
    read_only_enforced: bool = True
    notes: str = ""


DEFAULT_FASTAPI_SERVERS: tuple[FastAPIServerTarget, ...] = (
    FastAPIServerTarget(
        name="la-tech-bench-local",
        role="bench-local",
        host="127.0.0.1",
        port=8765,
        app_import="diagnosis.ui.app:app",
        notes="Primary local workstation FastAPI intake server.",
    ),
    FastAPIServerTarget(
        name="la-tech-node-53",
        role="node-53",
        host="0.0.0.0",
        port=8765,
        app_import="diagnosis.ui.app:app",
        notes="Placeholder target for .53 Linux bench node once pulled from repo.",
    ),
)


def build_placeholder_router() -> APIRouter:
    """Return a placeholder APIRouter listing registered FastAPI server targets."""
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
