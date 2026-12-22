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

from diagnosis.core.audit import DEFAULT_LOGS_DIR, AuditLogger, list_recent_tickets, read_audit_entries
from diagnosis.core.models import Severity
from diagnosis.core.pipeline import PipelineAdapterPlaceholder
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
        "all",
        "--target",
        "-t",
        help="Target domain: all, apple, android, pc, data_recovery (comma-separated allowed).",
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
            f"Overall: [{banner_style}] {report.overall_status.value.upper()} [/{banner_style}]",
            border_style="cyan",
        )
    )

    table = Table(show_header=True, header_style="bold magenta", expand=True)
    table.add_column("Domain", width=14)
    table.add_column("Status", width=10)
    table.add_column("Check", width=26)
    table.add_column("Summary & Recommendation")

    for chk in report.checks:
        st = STATUS_STYLE[chk.status]
        msg = chk.summary
        if chk.recommendation:
            msg = f"{msg}\n[dim]Next:[/dim] {chk.recommendation}"
        table.add_row(chk.category, f"[{st}]{chk.status.value.upper()}[/{st}]", chk.name, msg)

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
def tools() -> None:
    """Check readiness of Apple, Android, PC, Recovery, and AI tools."""
    table = Table(title="LA Tech Diagnostic Tool Readiness", show_header=True, header_style="bold cyan")
    table.add_column("Domain", width=15)
    table.add_column("Tool", width=16)
    table.add_column("Status", width=10)
    table.add_column("Path")

    inventory = [
        ("apple", ("idevice_id", "ideviceinfo", "idevicecrashreport")),
        ("android", ("adb", "fastboot")),
        ("pc", ("lsblk", "lsusb", "lspci", "smartctl")),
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
        table = Table(title=f"Audit Log: {ticket}", show_header=True, header_style="bold cyan")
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
    table = Table(title="Recent LA Tech Intake Tickets", show_header=True, header_style="bold cyan")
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
            border_style="cyan",
        )
    )


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host (default localhost for safety)."),
    port: int = typer.Option(8765, "--port", "-p", help="HTTP port for the Web UI."),
) -> None:
    """Launch the LA Tech rapid-intake Web UI."""
    console.print(f"[bold cyan]Starting LA Tech Diagnosis UI at http://{host}:{port}[/bold cyan]")
    uvicorn.run("diagnosis.ui.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
