"""Streamable HTTP JSON-RPC 2.0 MCP server mounted at `/mcp` on the LA Tech FastAPI console.

Allows agents on your Threadripper / Tailscale network (Antigravity, Claude, Codex,
Docker Desktop MCP Toolkit) to drive the 12 device specialist agents, run strictly
read-only bench diagnostics, trigger mandatory PII-safe live web research, and query
shop PostgreSQL (:5199) work orders — protected by the app's bearer-token auth gate.
"""

from __future__ import annotations

import json
import shutil
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from diagnosis.backend.ai_triage import synthesize_triage_ensemble
from diagnosis.backend.device_agents import DEVICE_AGENTS
from diagnosis.core.audit import DEFAULT_LOGS_DIR, read_audit_entries, read_saved_report
from diagnosis.core.manuals import search_hardware_manuals
from diagnosis.core.pipeline import resolve_work_order_session
from diagnosis.core.runner import VALID_TARGETS, run_triage
from diagnosis.core.web_research import build_diagnostic_search_query, search_live_diagnostic_kb
from diagnosis.db import store as db_store

MCP_PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "la-tech-bench-mcp", "version": "1.0.0"}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "latech_list_specialists",
        "description": "List all 12 dedicated LA Tech device specialist agents, their underlying OS/kernel, and scoped AGENT.md playbooks.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "latech_tools_readiness",
        "description": "Check live bench hardware/OS driver and CLI binary readiness (iOS, macOS/Xcode, Android, USB, SMART, UART, Recovery).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "latech_resolve_work_order",
        "description": "Parse and lock a Work Order # or QR scan payload and return any prior intake history.",
        "inputSchema": {
            "type": "object",
            "properties": {"input": {"type": "string", "description": "Work order number or QR payload"}},
            "required": ["input"],
        },
    },
    {
        "name": "latech_run_device_triage",
        "description": "Run strictly read-only hardware/software triage for ONE explicit device platform (wildcards disabled) and log to PostgreSQL (:5199) + SHA-256 JSONL.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string", "enum": list(VALID_TARGETS), "description": "Explicit device platform"},
                "work_order": {"type": "string", "description": "Work order number"},
                "symptom_note": {"type": "string", "description": "Client-reported issue"},
                "diagnosis_scope": {"type": "string", "enum": ["both", "hardware", "software"], "default": "both"},
                "connection_type": {"type": "string", "default": "usb"},
                "source_path": {"type": "string"},
                "dest_path": {"type": "string"},
                "expected_id": {"type": "string"},
            },
            "required": ["platform", "work_order"],
        },
    },
    {
        "name": "latech_run_specialist_brief",
        "description": "Run the selected device's dedicated Specialist Agent with mandatory PII-safe live web search, scoped AGENT.md, 90-100% confidence gate, and AI vs HITL owner.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string", "description": "Saved work-order / ticket ID"},
                "engines": {"type": "array", "items": {"type": "string"}, "description": "Optional subset: ollama, claude, agy, codex"},
            },
            "required": ["ticket_id"],
        },
    },
    {
        "name": "latech_live_web_research",
        "description": "Run a PII-safe live web search for OS-version-specific device troubleshooting (strips work-order IDs/serials/emails).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string", "enum": list(VALID_TARGETS)},
                "os_version": {"type": "string"},
                "model": {"type": "string"},
                "symptom_note": {"type": "string"},
            },
            "required": ["platform", "symptom_note"],
        },
    },
    {
        "name": "latech_search_work_orders",
        "description": "Search work orders and bench stats in LA Tech PostgreSQL (:5199).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "status": {"type": "string"},
                "platform": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "latech_get_ticket_report",
        "description": "Fetch a saved triage report and its immutable SHA-256 audit log entries for a ticket.",
        "inputSchema": {
            "type": "object",
            "properties": {"ticket_id": {"type": "string"}},
            "required": ["ticket_id"],
        },
    },
    {
        "name": "latech_search_manuals",
        "description": "Search local PDF manuals, iFixit repair guides, and official OEM links for a device and part.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "platform": {"type": "string"},
            },
            "required": ["query"],
        },
    },
]


def _tool_list_specialists(_args: dict[str, Any]) -> dict[str, Any]:
    return {
        "count": len(DEVICE_AGENTS),
        "specialists": [
            {
                "platform": spec.category,
                "agent_name": spec.agent_name,
                "device_label": spec.device_label,
                "underlying_os": spec.underlying_os,
                "playbook": spec.playbook_relpath,
            }
            for spec in DEVICE_AGENTS.values()
        ],
    }


def _tool_tools_readiness(_args: dict[str, Any]) -> dict[str, Any]:
    bins = (
        "idevice_id",
        "ideviceinfo",
        "idevicecrashreport",
        "xcrun",
        "cfgutil",
        "adb",
        "fastboot",
        "lsblk",
        "lsusb",
        "lspci",
        "smartctl",
        "dmidecode",
        "ddrescue",
        "sha256sum",
        "screen",
        "ollama",
    )
    return {"tools": {name: shutil.which(name) for name in bins}}


def _tool_resolve_work_order(args: dict[str, Any]) -> dict[str, Any]:
    raw = str(args.get("input") or "").strip()
    return resolve_work_order_session(raw, logs_dir=DEFAULT_LOGS_DIR).model_dump()


def _tool_run_device_triage(args: dict[str, Any]) -> dict[str, Any]:
    platform = str(args.get("platform") or "").strip()
    work_order = str(args.get("work_order") or "").strip()
    report = run_triage(
        targets=[platform] if platform else [],
        work_order=work_order,
        diagnosis_scope=str(args.get("diagnosis_scope") or "both"),
        connection_type=str(args.get("connection_type") or "usb"),
        symptom_note=args.get("symptom_note"),
        source_path=args.get("source_path"),
        dest_path=args.get("dest_path"),
        expected_id=args.get("expected_id"),
        logs_dir=DEFAULT_LOGS_DIR,
    )
    return report.model_dump()


def _tool_run_specialist_brief(args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = str(args.get("ticket_id") or "").strip()
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise ValueError(f"No saved report found for ticket '{ticket_id}'.")
    engines = args.get("engines")
    return synthesize_triage_ensemble(report, engines=engines if isinstance(engines, list) else None)


def _tool_live_web_research(args: dict[str, Any]) -> dict[str, Any]:
    platform = str(args.get("platform") or "pc").strip().lower()
    spec = DEVICE_AGENTS.get(platform, DEVICE_AGENTS["pc"])
    query = build_diagnostic_search_query(
        platform_label=spec.device_label,
        os_version=args.get("os_version"),
        model=args.get("model"),
        symptom_note=args.get("symptom_note"),
    )
    return {"specialist_agent": spec.agent_name, "web_research": search_live_diagnostic_kb(query)}


def _tool_search_work_orders(args: dict[str, Any]) -> dict[str, Any]:
    db = db_store.get_db(DEFAULT_LOGS_DIR)
    rows = db.search_work_orders(
        query=str(args.get("query") or ""),
        status=args.get("status"),
        platform=args.get("platform"),
        limit=int(args.get("limit") or 20),
    )
    return {"stats": db.get_stats(), "work_orders": rows}


def _tool_get_ticket_report(args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = str(args.get("ticket_id") or "").strip()
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise ValueError(f"No saved report found for ticket '{ticket_id}'.")
    entries = read_audit_entries(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    return {"report": report.model_dump(), "audit_entries": [e.model_dump() for e in entries]}


def _tool_search_manuals(args: dict[str, Any]) -> dict[str, Any]:
    q = str(args.get("query") or "").strip()
    return search_hardware_manuals(q, platform=args.get("platform"))


_TOOL_DISPATCH = {
    "latech_list_specialists": _tool_list_specialists,
    "latech_tools_readiness": _tool_tools_readiness,
    "latech_resolve_work_order": _tool_resolve_work_order,
    "latech_run_device_triage": _tool_run_device_triage,
    "latech_run_specialist_brief": _tool_run_specialist_brief,
    "latech_live_web_research": _tool_live_web_research,
    "latech_search_work_orders": _tool_search_work_orders,
    "latech_get_ticket_report": _tool_get_ticket_report,
    "latech_search_manuals": _tool_search_manuals,
}


def _rpc_ok(req_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "result": result})


def _rpc_error(req_id: Any, code: int, message: str) -> JSONResponse:
    return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def build_mcp_router() -> APIRouter:
    """Create the Streamable HTTP MCP router mounted at `/mcp`."""
    router = APIRouter()

    @router.post("/mcp")
    async def mcp_endpoint(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return _rpc_error(None, -32700, "Parse error: invalid JSON body.")

        req_id = body.get("id")
        method = body.get("method", "")
        params = body.get("params") or {}

        if method == "initialize":
            return _rpc_ok(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            )
        if method == "notifications/initialized":
            return JSONResponse(status_code=202, content={})
        if method == "ping":
            return _rpc_ok(req_id, {})
        if method == "tools/list":
            return _rpc_ok(req_id, {"tools": MCP_TOOLS})
        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") or {}
            handler = _TOOL_DISPATCH.get(tool_name)
            if handler is None:
                return _rpc_error(req_id, -32601, f"Unknown MCP tool '{tool_name}'.")
            try:
                payload = handler(tool_args)
                return _rpc_ok(
                    req_id,
                    {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}], "isError": False},
                )
            except Exception as exc:
                return _rpc_ok(
                    req_id,
                    {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True},
                )
        return _rpc_error(req_id, -32601, f"Unsupported MCP method '{method}'.")

    return router
