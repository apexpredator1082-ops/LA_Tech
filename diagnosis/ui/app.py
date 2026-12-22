"""FastAPI Web UI and JSON API for LA Tech / PS5Guys rapid read-only diagnostics."""

from __future__ import annotations

import hmac
import logging
import shutil
from typing import Optional

logger = logging.getLogger(__name__)

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from diagnosis.core.ai_triage import synthesize_triage_ensemble, synthesize_triage_with_ollama
from diagnosis.core.audit import DEFAULT_LOGS_DIR, REPO_ROOT, list_recent_tickets, read_audit_entries, read_saved_report
from diagnosis.core.config import get_settings
from diagnosis.core.manuals import (
    extract_manual_suggestions,
    fetch_ifixit_guide,
    resolve_local_manual_path,
    search_hardware_manuals,
)
from diagnosis.core.models import TriageReport
from diagnosis.core.pipeline import (
    PipelineAdapterPlaceholder,
    WorkOrderSession,
    build_pipeline_payload,
    resolve_work_order_session,
)
from diagnosis.core.runner import run_triage
from diagnosis.db import store as db_store
from diagnosis.ui.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    AuthConfig,
    LoginRateLimiter,
    issue_session_token,
    load_auth_config,
    verify_credentials,
    verify_session_token,
)
from diagnosis.ui.mcp_server import build_mcp_router
from diagnosis.ui.servers import build_placeholder_router

UI_DIR = REPO_ROOT / "ui"
AUTH_CONFIG: AuthConfig = load_auth_config()
AUTH_TOKEN = AUTH_CONFIG.bearer_token
LOGIN_LIMITER = LoginRateLimiter()

_PUBLIC_PATHS = frozenset({
    "/api/health",
    "/login",
    "/api/auth/login",
    "/api/auth/logout",
    "/static/styles.css",
    "/static/login.js",
})


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _has_valid_bearer(request: Request, token: str) -> bool:
    if not token:
        return False
    provided = ""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        provided = auth_header[7:].strip()
    if not provided:
        provided = request.query_params.get("token", "").strip()
    return bool(provided and hmac.compare_digest(provided, token))


app = FastAPI(
    title="LA Tech — Rapid Intake & Hardware/Software Diagnosis Console",
    description="Read-only iOS, macOS, Android, Samsung, PC, PS5, PS4, Xbox, Switch, Steam Deck, Quest VR, and Data Recovery bench console.",
    version="0.3.0",
)


def _apply_security_headers(response, path: str) -> None:
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if path.startswith("/api") or path in {"/login", "/mcp"}:
        response.headers.setdefault("Cache-Control", "no-store")


def _is_authenticated_request(request: Request, cfg: AuthConfig, bearer: str) -> bool:
    if _has_valid_bearer(request, bearer):
        return True
    session_cookie = request.cookies.get(SESSION_COOKIE_NAME, "")
    return cfg.password_configured and verify_session_token(session_cookie, cfg)


@app.middleware("http")
async def auth_token_middleware(request: Request, call_next):
    """Fail-closed sign-in gate and bearer token auth.

    - By default (unless LA_TECH_DISABLE_AUTH=1), EVERY webpage, static JS, /docs,
      /openapi.json, /mcp, and /api/* route (except /login, /api/auth/*, /api/health,
      and login page assets) requires a signed HttpOnly session cookie or a valid
      LA_TECH_AUTH_TOKEN bearer token.
    - Unauthenticated browser requests redirect (302) to /login; API/MCP requests return 401.
    """
    cfg = AUTH_CONFIG
    bearer = AUTH_TOKEN or cfg.bearer_token
    path = request.url.path
    authed = _is_authenticated_request(request, cfg, bearer)
    request.state.authenticated = authed or cfg.disable_auth

    if cfg.disable_auth and not bearer:
        resp = await call_next(request)
        _apply_security_headers(resp, path)
        return resp

    if path in _PUBLIC_PATHS or authed:
        resp = await call_next(request)
        _apply_security_headers(resp, path)
        return resp

    if cfg.disable_auth and bearer and request.method in ("GET", "HEAD") and not path.startswith("/api") and path != "/mcp":
        resp = await call_next(request)
        _apply_security_headers(resp, path)
        return resp

    if not path.startswith("/api") and path != "/mcp":
        resp = RedirectResponse(url="/login", status_code=302)
        _apply_security_headers(resp, path)
        return resp

    resp = JSONResponse(
        status_code=401,
        content={"detail": "Unauthorized: sign in at /login or pass a valid LA_TECH_AUTH_TOKEN."},
        headers={"WWW-Authenticate": "Bearer"},
    )
    _apply_security_headers(resp, path)
    return resp


app.include_router(build_placeholder_router())
app.include_router(build_mcp_router())
if UI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")


class WorkOrderResolveRequest(BaseModel):
    """Raw work-order number or scanned QR payload to lock into the active bench session."""

    input: str = Field(..., description="Work order number or QR payload")


class TriageRequest(BaseModel):
    """Payload to trigger a targeted read-only triage run from the Web UI."""

    targets: list[str] = Field(..., min_length=1, description="Explicit device platform(s) selected by the tech.")
    work_order: Optional[str] = None
    qr_payload: Optional[str] = None
    ticket_id: Optional[str] = None
    source_path: Optional[str] = None
    dest_path: Optional[str] = None
    expected_id: Optional[str] = None
    diagnosis_scope: str = "both"
    connection_type: str = "usb"
    ai_choice: str = "ensemble"
    symptom_note: Optional[str] = None


@app.get("/api/health")
def api_health(request: Request) -> dict[str, object]:
    """Return minimal liveness unauthenticated; full tool/Ollama details once signed in."""
    if not getattr(request.state, "authenticated", False):
        return {"status": "ok", "mode": "read_only"}
    settings = get_settings()
    tools = {
        name: bool(shutil.which(name))
        for name in (
            "idevice_id",
            "ideviceinfo",
            "adb",
            "fastboot",
            "lsblk",
            "lsusb",
            "smartctl",
            "ddrescue",
            "sha256sum",
            "agy",
            "ollama",
        )
    }
    return {
        "status": "ok",
        "mode": "read_only",
        "ollama": {
            "configured": settings.ollama_configured,
            "has_api_key": bool(settings.ollama_api_key),
            "model": settings.ollama_model,
            "base_url": settings.ollama_base_url,
        },
        "tools": tools,
    }


@app.get("/api/pipeline")
def api_pipeline_status() -> dict[str, object]:
    """Placeholder endpoint for external company work-order pipeline status."""
    adapter = PipelineAdapterPlaceholder()
    return {
        "connected": False,
        "provider": adapter.provider_name,
        "status": "pending_integration",
        "note": "Work orders are stored locally; use Copy Tech Notes or wire the company pipeline connector in diagnosis/core/pipeline.py.",
    }


@app.post("/api/work-orders/resolve", response_model=WorkOrderSession)
def api_resolve_work_order(req: WorkOrderResolveRequest) -> WorkOrderSession:
    """Parse and lock a Work Order # or QR scan, returning any prior local report & audit count."""
    try:
        return resolve_work_order_session(req.input, logs_dir=DEFAULT_LOGS_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/triage", response_model=TriageReport)
def api_triage(req: TriageRequest) -> TriageReport:
    """Execute parallel read-only triage for the selected platform(s) and return report."""
    wo = (req.qr_payload or req.work_order or req.ticket_id or "").strip()
    if not wo:
        raise HTTPException(status_code=400, detail="Work order number or QR code scan is required before running diagnosis.")
    try:
        return run_triage(
            targets=req.targets,
            work_order=req.work_order or req.ticket_id,
            qr_payload=req.qr_payload,
            source_path=req.source_path or None,
            dest_path=req.dest_path or None,
            expected_id=req.expected_id or None,
            diagnosis_scope=req.diagnosis_scope if req.diagnosis_scope in ("both", "hardware", "software") else "both",
            connection_type=req.connection_type,
            ai_choice=req.ai_choice,
            symptom_note=req.symptom_note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/tickets")
def api_tickets() -> list[dict[str, str]]:
    """List recent intake ticket reports."""
    return list_recent_tickets(logs_dir=DEFAULT_LOGS_DIR, limit=30)


@app.get("/api/db/work-orders")
def api_db_work_orders(
    q: str = Query("", description="Search work order #, reported issue, platform, or connection type"),
    status: Optional[str] = Query(None, description="Filter by status: ok, warn, critical, halt"),
    platform: Optional[str] = Query(None, description="Filter by platform name"),
    limit: int = Query(30, ge=1, le=200),
) -> list[dict[str, object]]:
    """Search work orders and reported failure notes in PostgreSQL (:5199)."""
    return db_store.get_db(DEFAULT_LOGS_DIR).search_work_orders(query=q, status=status, platform=platform, limit=limit)


@app.get("/api/db/stats")
def api_db_stats() -> dict[str, object]:
    """Return bench work-order and triage run totals from PostgreSQL (:5199)."""
    return db_store.get_db(DEFAULT_LOGS_DIR).get_stats()


@app.get("/api/tickets/{ticket_id}/audit")
def api_ticket_audit(ticket_id: str) -> list[dict[str, object]]:
    """Return immutable audit entries for a specific ticket."""
    entries = read_audit_entries(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if not entries:
        raise HTTPException(status_code=404, detail=f"No audit entries found for '{ticket_id}'.")
    return [entry.model_dump() for entry in entries]


@app.get("/api/tickets/{ticket_id}/report")
def api_ticket_report(ticket_id: str) -> dict[str, object]:
    """Return saved JSON report for a specific ticket."""
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise HTTPException(status_code=404, detail=f"No report found for '{ticket_id}'.")
    data = report.model_dump()
    data["manual_suggestions"] = extract_manual_suggestions(report)
    data["pipeline_payload"] = build_pipeline_payload(report).model_dump()
    return data


@app.post("/api/tickets/{ticket_id}/pipeline-sync")
def api_ticket_pipeline_sync(ticket_id: str) -> dict[str, object]:
    """Return the structured company-pipeline payload and placeholder sync result."""
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise HTTPException(status_code=404, detail=f"No report found for '{ticket_id}'.")
    payload = build_pipeline_payload(report)
    adapter = PipelineAdapterPlaceholder()
    return adapter.sync_report_stub(report.work_order, report.report_path or "", payload=payload)


@app.post("/api/tickets/{ticket_id}/ai-summary")
def api_ticket_ai_summary(ticket_id: str, engines: Optional[str] = Query(None)) -> dict[str, object]:
    """Generate an on-demand hardware/software diagnosis brief via configured AI engine(s)."""
    report = read_saved_report(ticket_id, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        raise HTTPException(status_code=404, detail=f"No report found for '{ticket_id}'.")
    requested = [e for e in engines.split(",") if e.strip()] if engines else None
    try:
        if requested is None or len(requested) > 1:
            result = synthesize_triage_ensemble(report, engines=requested)
            if not result["ok_engines"]:
                raise RuntimeError("every engine failed to answer")
            for entry in result.get("engines", []):
                if entry.get("ok") and entry.get("summary"):
                    try:
                        db_store.get_db(DEFAULT_LOGS_DIR).save_ai_brief(
                            report.work_order,
                            str(entry.get("engine", "ai")),
                            str(entry.get("model", "")),
                            str(entry.get("summary", "")),
                            int(entry.get("elapsed_ms", 0)),
                        )
                    except Exception:
                        logger.debug("Failed to persist AI brief for %s", report.work_order, exc_info=True)
            return result
        engine = requested[0].strip().lower()
        if engine == "ollama":
            out = synthesize_triage_with_ollama(report)
        else:
            out = synthesize_triage_ensemble(report, engines=[engine])["engines"][0]
        if out.get("summary"):
            try:
                db_store.get_db(DEFAULT_LOGS_DIR).save_ai_brief(
                    report.work_order,
                    str(out.get("engine", engine)),
                    str(out.get("model", "")),
                    str(out.get("summary", "")),
                    int(out.get("elapsed_ms", 0)),
                )
            except Exception:
                logger.debug("Failed to persist AI brief for %s", report.work_order, exc_info=True)
        return out
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"AI summary unavailable ({type(exc).__name__}: {exc}). Check .env API keys and Ollama config.",
        ) from exc


@app.get("/api/manuals/search")
def api_manuals_search(
    q: str = Query(..., min_length=1, description="Device model and/or replacement part"),
    platform: Optional[str] = Query(None, description="Platform hint: ios, macos, android, pc, ps5, ps4"),
) -> dict[str, object]:
    """Search local PDF manuals, iFixit replacement guides, and official OEM manual links."""
    try:
        return search_hardware_manuals(q, platform=platform)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/manuals/ifixit/{guide_id}")
def api_manuals_ifixit_guide(guide_id: int) -> dict[str, object]:
    """Fetch a full step-by-step iFixit hardware replacement guide (cached locally)."""
    try:
        return fetch_ifixit_guide(guide_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to fetch iFixit guide {guide_id}: {exc}") from exc


@app.get("/api/manuals/local/{filename}")
def api_manuals_local_file(filename: str) -> FileResponse:
    """Serve a local manual PDF/markdown file from diagnosis/manuals/."""
    try:
        path = resolve_local_manual_path(filename)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path)


class LoginRequest(BaseModel):
    """Bench sign-in credentials posted to /api/auth/login."""

    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


@app.get("/login", response_class=HTMLResponse)
def login_page() -> HTMLResponse:
    """Serve the LA Tech // PS5Guys sign-in gate page."""
    login_path = UI_DIR / "login.html"
    if not login_path.exists():
        raise HTTPException(status_code=500, detail="Login page asset missing: ui/login.html not found.")
    return HTMLResponse(content=login_path.read_text(encoding="utf-8"))


@app.post("/api/auth/login")
def api_auth_login(req: LoginRequest, request: Request) -> JSONResponse:
    """Validate shop username/password and issue a signed HttpOnly session cookie."""
    cfg = AUTH_CONFIG
    if cfg.disable_auth:
        return JSONResponse(content={"ok": True, "user": cfg.ui_user, "auth_mode": "open"})
    if not cfg.password_configured:
        raise HTTPException(
            status_code=503,
            detail="Console locked (fail-closed): set LA_TECH_UI_PASSWORD in .env and restart the server.",
        )

    ip = _client_ip(request)
    if LOGIN_LIMITER.is_blocked(ip):
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Wait 5 minutes before retrying.",
        )

    if not verify_credentials(req.username, req.password, cfg):
        LOGIN_LIMITER.record_failure(ip)
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    LOGIN_LIMITER.clear(ip)
    token = issue_session_token(cfg.ui_user, cfg.session_secret)
    resp = JSONResponse(content={"ok": True, "user": cfg.ui_user})
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return resp


@app.post("/api/auth/logout")
def api_auth_logout() -> JSONResponse:
    """Clear the signed session cookie."""
    resp = JSONResponse(content={"ok": True})
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    """Serve the standalone LA Tech / PS5Guys rapid-intake Web UI from ui/index.html."""
    index_path = UI_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=500, detail="UI assets missing: ui/index.html not found.")
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"))
