"""Rapid technician CLI for LA Tech read-only device & data-recovery triage."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from diagnosis.core.audit import DEFAULT_LOGS_DIR, AuditLogger, list_recent_tickets, read_audit_entries, read_saved_report
from diagnosis.core.ai_triage import synthesize_triage_ensemble
from diagnosis.core.config import get_settings
from diagnosis.core.manuals import search_hardware_manuals
from diagnosis.core.models import Severity
from diagnosis.core.pipeline import PipelineAdapterPlaceholder, resolve_work_order_session
from diagnosis.core.runner import generate_work_order, run_triage
from diagnosis.core.safety import sha256_file

app = typer.Typer(
    name="la-diag",
    help="LA Tech rapid read-only intake & data-recovery triage CLI (STRICT compliance).",
    no_args_is_help=True,
)
console = Console()

STATUS_STYLE: dict[Severity, str] = {
    Severity.OK: "bold green",
    Severity.WARN: "bold yellow",
    Severity.CRITICAL: "bold red",
    Severity.HALT: "bold white on red",
    Severity.UNKNOWN: "dim",
}


@app.command()
def triage(
    target: str = typer.Option(
        ...,
        "--target",
        "-t",
        help="Explicit device platform: ios/apple, macos, android, samsung, pc, ps5, ps4, switch, quest, steam, xbox, data_recovery (comma-separated allowed).",
    ),
    work_order: Optional[str] = typer.Option(None, "--work-order", "-w", help="Work order number (required before diagnosis)."),
    qr: Optional[str] = typer.Option(None, "--qr", "-q", help="Raw QR code scan payload containing work order."),
    ticket: Optional[str] = typer.Option(None, "--ticket", "-k", help="Alias for --work-order."),
    source: Optional[str] = typer.Option(None, "--source", "-s", help="Recovery source file or block path."),
    dest: Optional[str] = typer.Option(None, "--dest", "-d", help="Recovery destination directory."),
    expected_id: Optional[str] = typer.Option(None, "--expected-id", "-e", help="Expected UUID/serial/SHA-256."),
    json_out: bool = typer.Option(False, "--json", help="Print raw JSON report instead of Rich table."),
) -> None:
    """Run rapid read-only triage for a work order / QR scan."""
    wo_input = (qr or work_order or ticket or "").strip()
    if not wo_input:
        if sys.stdin.isatty():
            wo_input = typer.prompt("Scan QR or enter Work Order number", default=generate_work_order()).strip()
        else:
            console.print("[bold red]Work order number required.[/bold red] Pass --work-order <WO> or --qr <payload>.")
            raise typer.Exit(code=1)

    session = resolve_work_order_session(wo_input)
    if not json_out and session.has_existing_report:
        console.print(
            f"[dim]Returning Work Order:[/dim] [cyan]{session.work_order}[/cyan] "
            f"(prior status: {session.last_overall_status}, audit entries: {session.audit_entry_count})"
        )

    targets = [part.strip() for part in target.split(",") if part.strip()]
    report = run_triage(
        targets=targets,
        work_order=work_order or ticket,
        qr_payload=qr or (wo_input if not (work_order or ticket) else None),
        source_path=source,
        dest_path=dest,
        expected_id=expected_id,
    )

    if json_out:
        console.print(report.model_dump_json(indent=2))
        raise typer.Exit(code=2 if report.overall_status == Severity.HALT else 0)

    banner_style = STATUS_STYLE[report.overall_status]
    console.print(
        Panel.fit(
            f"[bold]LA Tech Intake Triage[/bold] | Work Order: [cyan]{report.work_order}[/cyan] | "
            f"Time: [bold]{report.duration_ms}ms[/bold] | "
            f"Overall: [{banner_style}] {report.overall_status.value.upper()} [/{banner_style}]",
            border_style="red",
        )
    )

    table = Table(show_header=True, header_style="bold red", expand=True)
    table.add_column("Domain", width=14)
    table.add_column("Type", width=10)
    table.add_column("Status", width=10)
    table.add_column("Check", width=24)
    table.add_column("Summary & Recommendation")

    for chk in report.checks:
        st = STATUS_STYLE[chk.status]
        msg = chk.summary
        if chk.recommendation:
            msg = f"{msg}\n[dim]Next:[/dim] {chk.recommendation}"
        table.add_row(chk.category, chk.check_type.upper(), f"[{st}]{chk.status.value.upper()}[/{st}]", chk.name, msg)

    console.print(table)
    if report.halt_reasons:
        console.print(
            Panel(
                "\n".join(f"• {reason}" for reason in report.halt_reasons),
                title="[bold red]HALT CONDITIONS TRIGGERED — AWAIT HUMAN INTERVENTION[/bold red]",
                border_style="red",
            )
        )
    console.print(f"[dim]Audit log:[/dim] {report.audit_log_path}")
    console.print(f"[dim]Report:[/dim]    {report.report_path}")
    if report.overall_status == Severity.HALT:
        raise typer.Exit(code=2)


@app.command()
def manuals(
    query: str = typer.Argument(..., help="Device model and/or part (e.g. 'iPhone 15 Pro battery')."),
    platform: Optional[str] = typer.Option(None, "--platform", "-p", help="Platform hint: ios, macos, android, pc, ps5."),
) -> None:
    """Search hardware replacement manuals (local library, iFixit API, and OEM links)."""
    result = search_hardware_manuals(query, platform=platform)
    console.print(
        Panel.fit(
            f"[bold]Query:[/bold] {result['normalized_query']} | [bold]Source:[/bold] {result['source_status']}",
            title="LA Tech Hardware Replacement Manuals",
            border_style="red",
        )
    )
    if result["local_manuals"]:
        console.print("[bold green]Local Manuals:[/bold green]")
        for item in result["local_manuals"]:
            console.print(f"  • {item['filename']} ({item['size_bytes']} bytes)")
    if result["ifixit_guides"]:
        console.print("[bold cyan]iFixit Guides:[/bold cyan]")
        for g in result["ifixit_guides"]:
            console.print(f"  • [{g.get('guide_id')}] {g.get('title')} — {g.get('url')}")
    console.print("[bold yellow]OEM & Support Links:[/bold yellow]")
    for link in result["oem_links"]:
        console.print(f"  • {link['source']}: {link['url']}")


@app.command()
def tools() -> None:
    """Check readiness of iOS, macOS, Android, PC, PS5, Recovery, and AI tools."""
    table = Table(title="LA Tech Diagnostic Tool Readiness", show_header=True, header_style="bold red")
    table.add_column("Domain", width=15)
    table.add_column("Tool", width=18)
    table.add_column("Status", width=10)
    table.add_column("Path")

    inventory = [
        ("ios/apple", ("idevice_id", "ideviceinfo", "idevicecrashreport", "idevicediagnostics")),
        ("macos", ("lsusb", "lsblk", "sw_vers", "diskutil")),
        ("android", ("adb", "fastboot")),
        ("samsung", ("adb",)),
        ("pc", ("lsblk", "lsusb", "lspci", "smartctl")),
        ("ps5", ("lsusb", "screen")),
        ("switch", ()),  # stdlib sysfs USB scan — no external binary needed
        ("quest", ("adb",)),
        ("steam", ("steam",)),
        ("xbox", ()),  # stdlib sysfs USB scan — no external binary needed
        ("data_recovery", ("sha256sum", "ddrescue")),
        ("ai_stack", ("agy", "ollama", "hermes", "opencode")),
    ]
    for domain, binaries in inventory:
        for binary in binaries:
            found = shutil.which(binary)
            status = "[green]READY[/green]" if found else "[yellow]MISSING[/yellow]"
            table.add_row(domain, binary, status, found or "-")
    console.print(table)


@app.command("verify-hash")
def verify_hash(
    path: Path = typer.Argument(..., exists=True, readable=True, help="File or disk image to hash."),
    expected: Optional[str] = typer.Option(None, "--expected", "-e", help="Expected SHA-256 hex digest."),
    ticket: str = typer.Option("hash-verify", "--ticket", "-k", help="Ticket ID for audit logging."),
) -> None:
    """Compute SHA-256 checksum in read-only mode and log to the audit trail."""
    audit = AuditLogger(ticket_id=ticket, logs_dir=DEFAULT_LOGS_DIR)
    digest = sha256_file(path, audit=audit, ticket_id=audit.ticket_id)
    console.print(f"[bold]File:[/bold]   {path}")
    console.print(f"[bold]SHA256:[/bold] {digest}")
    console.print(f"[dim]Audit:[/dim]  {audit.log_path}")
    if expected:
        matched = digest.lower() == expected.strip().lower()
        if matched:
            console.print("[bold green]MATCH: Checksum verified.[/bold green]")
        else:
            console.print(f"[bold red]MISMATCH: Expected {expected}[/bold red]")
            raise typer.Exit(code=1)


@app.command()
def logs(
    ticket: Optional[str] = typer.Option(None, "--ticket", "-k", help="Show audit entries for a specific ticket."),
) -> None:
    """List recent intake tickets or inspect a ticket's immutable audit log."""
    if ticket:
        entries = read_audit_entries(ticket)
        if not entries:
            console.print(f"[yellow]No audit entries found for ticket '{ticket}'.[/yellow]")
            return
        table = Table(title=f"Audit Log: {ticket}", show_header=True, header_style="bold red")
        table.add_column("Timestamp (UTC)", width=28)
        table.add_column("Category", width=14)
        table.add_column("Action", width=16)
        table.add_column("Command / Target")
        for ent in entries:
            detail = " ".join(ent.command) if ent.command else (ent.target_path or ent.note or "-")
            table.add_row(ent.timestamp_utc, ent.category, ent.action, detail)
        console.print(table)
        return

    tickets = list_recent_tickets()
    if not tickets:
        console.print("[yellow]No intake tickets recorded yet.[/yellow]")
        return
    table = Table(title="Recent LA Tech Intake Tickets", show_header=True, header_style="bold red")
    table.add_column("Ticket ID")
    table.add_column("Status")
    table.add_column("Categories")
    table.add_column("Started (UTC)")
    for row in tickets:
        table.add_row(row["ticket_id"], row["overall_status"].upper(), row["categories"], row["started_at"])
    console.print(table)


@app.command()
def pipeline() -> None:
    """Show work-order pipeline integration status (placeholder)."""
    adapter = PipelineAdapterPlaceholder()
    console.print(
        Panel.fit(
            f"[bold]Pipeline Provider:[/bold] {adapter.provider_name}\n"
            "[bold]Status:[/bold] [yellow]Pending integration — work orders saved locally in diagnosis/logs/[/yellow]",
            title="LA Tech Pipeline Connector",
            border_style="red",
        )
    )


@app.command()
def ai(
    ticket: str = typer.Argument(..., help="Saved work order / ticket id (e.g. WO-1042)."),
    engines: Optional[str] = typer.Option(
        None,
        "--engines",
        "-e",
        help="Comma-separated AI engines (ollama,claude,agy,codex). Defaults to LA_TECH_AI_ENGINES or all configured.",
    ),
) -> None:
    """Fan a saved triage report out to the AI engine ensemble for a technician brief.

    All engines run analysis-only (AGENT.md strict mode) in parallel; a failed
    engine never blocks the others.
    """
    report = read_saved_report(ticket, logs_dir=DEFAULT_LOGS_DIR)
    if report is None:
        console.print(f"[bold red]No saved report found for '{ticket}'.[/bold red] Run a triage first.")
        raise typer.Exit(1)
    engine_list = [e.strip() for e in engines.split(",") if e.strip()] if engines else None
    try:
        result = synthesize_triage_ensemble(report, engines=engine_list)
    except ValueError as exc:
        console.print(f"[bold red]{exc}[/bold red]")
        raise typer.Exit(2) from exc
    for res in result["engines"]:
        ok = res.get("ok")
        title = f"{res['engine']} — {res.get('model', '?')} ({res.get('elapsed_ms', '?')} ms)"
        if ok:
            console.print(Panel(res["summary"], title=f"[green]✔ {title}[/green]", border_style="green"))
        else:
            console.print(Panel(str(res.get("error", "unknown error")), title=f"[red]✘ {title}[/red]", border_style="red"))
    console.print(f"[bold]Engines answered:[/bold] {', '.join(result['ok_engines']) or 'none'}")


@app.command("ai-status")
def ai_status() -> None:
    """Show AI ensemble engine readiness and auth paths (API key vs OAuth login) — costs no tokens."""
    from diagnosis.core.ai_triage import engine_readiness

    table = Table(title="AI Triage Ensemble — Engine Readiness & Auth")
    table.add_column("Engine", style="bold")
    table.add_column("Enabled")
    table.add_column("API Key")
    table.add_column("CLI Binary")
    table.add_column("OAuth Login")
    table.add_column("Model")
    table.add_column("Ready")
    for row in engine_readiness(get_settings()):
        table.add_row(
            row["engine"] + (" *" if row["enabled"] else ""),
            "yes" if row["enabled"] else "-",
            "set" if row["api_key_present"] else "unset",
            row["cli_binary"] or "missing",
            {"True": "logged in", "False": "NOT logged in"}.get(str(row["cli_logged_in"]), "?"),
            str(row.get("model", "-")),
            "[green]READY[/green]" if row["ready"] else "[red]NOT READY[/red]",
        )
    console.print(table)
    console.print("[dim]* = in LA_TECH_AI_ENGINES. Ready needs either an API key (httpx REST) or an OAuth-logged-in bench agent CLI. Fix with: claude login / codex login / set keys in .env[/dim]")


@app.command()
def serve(
    host: Optional[str] = typer.Option(None, "--host", help="Bind host (defaults to LA_TECH_HOST or 127.0.0.1)."),
    port: Optional[int] = typer.Option(None, "--port", "-p", help="HTTP port (defaults to LA_TECH_PORT or 9110)."),
) -> None:
    """Launch the LA Tech rapid-intake Web UI."""
    settings = get_settings()
    bind_host = host or settings.host
    bind_port = port or settings.port
    console.print(f"[bold red]Starting LA Tech Diagnosis UI at http://{bind_host}:{bind_port}[/bold red]")
    uvicorn.run("diagnosis.ui.app:app", host=bind_host, port=bind_port, reload=False)


if __name__ == "__main__":
    app()
