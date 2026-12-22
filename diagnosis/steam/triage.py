"""Read-only Steam / Steam Deck client triage — library, logs, and SteamOS evidence."""

from __future__ import annotations

import glob
import os
import shutil
from pathlib import Path

import psutil

from diagnosis.core.audit import AuditLogger
from diagnosis.core.models import DiagnosticCheck, Severity

CATEGORY = "steam"

DEFAULT_STEAM_ROOTS: tuple[str, ...] = (
    "~/.local/share/Steam",
    "~/.steam/steam",
    "~/.steam/root",
    "/home/.steampipe",
)

LOG_ERROR_SIGNATURES: tuple[str, ...] = (
    "Update failed",
    "Download failed",
    "DiskWriteFailure",
    "Corrupted",
    "Failed to load",
    "ERROR",
)


def _find_steam_root() -> Path | None:
    for raw in DEFAULT_STEAM_ROOTS:
        p = Path(os.path.expanduser(raw))
        if (p / "steamapps").is_dir():
            return p
    return None


def _parse_library_vdf(vdf_path: Path) -> list[Path]:
    """Extract library paths from libraryfolders.vdf (minimal text VDF parse)."""
    libraries: list[Path] = []
    try:
        lines = vdf_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return libraries
    in_folders = False
    for raw in lines:
        line = raw.strip()
        if '"libraryfolders"' in line:
            in_folders = True
            continue
        if in_folders and '"path"' in line:
            _, _, tail = line.partition('"path"')
            path_text = tail.strip().strip(",\" \t\\\\").replace("\\\\", "/")
            if path_text and Path(path_text).is_dir():
                libraries.append(Path(path_text))
        if in_folders and line == "}" and libraries:
            break
    return libraries


def _check_steam_libraries(libraries: list[Path]) -> DiagnosticCheck:
    space_rows: list[dict[str, object]] = []
    library_sev = Severity.OK
    for lib in libraries:
        try:
            usage = psutil.disk_usage(str(lib))
            free_gb: float | None = round(usage.free / (1024**3), 1)
            pct_free: float | None = round(100 * usage.free / usage.total, 1)
        except (OSError, PermissionError):
            free_gb = None
            pct_free = None
        space_rows.append({"library": str(lib), "free_gb": free_gb, "percent_free": pct_free})
        if pct_free is not None and (pct_free < 5 or (free_gb is not None and free_gb < 2)):
            library_sev = Severity.CRITICAL
        elif pct_free is not None and pct_free < 10 and library_sev != Severity.CRITICAL:
            library_sev = Severity.WARN

    lowest = min((r["free_gb"] for r in space_rows if r["free_gb"] is not None), default=None)
    return DiagnosticCheck(
        name="steam_libraries",
        category=CATEGORY,
        check_type="hardware",
        status=library_sev,
        summary=f"{len(libraries)} Steam librar{'y' if len(libraries) == 1 else 'ies'} — lowest free space: {lowest} GB",
        details={"libraries": space_rows},
        recommendation="Free space critically low — Steam updates/installs will fail; move games to another library disk (HITL-approved operation only)."
        if library_sev != Severity.OK
        else None,
    )


def _check_steam_logs(root: Path) -> DiagnosticCheck:
    log_hits: list[str] = []
    log_files = sorted(glob.glob(str(root / "logs" / "*.log")) + glob.glob(str(root / "logs" / "*.txt")))[-6:]
    for log_path in log_files:
        try:
            tail = Path(log_path).read_text(encoding="utf-8", errors="ignore").splitlines()[-80:]
        except OSError:
            continue
        matches = [ln.strip() for ln in tail if any(sig in ln for sig in LOG_ERROR_SIGNATURES)]
        if matches:
            log_hits.append(f"{Path(log_path).name}: {matches[-1][:160]}")
    return DiagnosticCheck(
        name="steam_logs",
        category=CATEGORY,
        check_type="software",
        status=Severity.WARN if log_hits else Severity.OK,
        summary=f"Steam logs error signatures: {len(log_hits)}" if log_hits else "Steam logs clean (tail scan).",
        details={"samples": log_hits[:6]},
        recommendation="Cross-check 'update failed'/'DiskWriteFailure' with disk health before blaming the network."
        if log_hits
        else None,
    )


def _check_steamos(root: Path) -> DiagnosticCheck | None:
    for cand in ("/etc/os-release", Path(root).parent / "os-release"):
        try:
            if "steamos" in Path(cand).read_text(encoding="utf-8", errors="ignore").lower():
                return DiagnosticCheck(
                    name="steam_steamos",
                    category=CATEGORY,
                    check_type="software",
                    status=Severity.OK,
                    summary="Bench/host OS is SteamOS (Steam Deck / Deck image).",
                    details={"platform": "SteamOS"},
                    recommendation="Deck-specific paths: /home/.steampipe + immutable read-only rootfs — image-check rather than repairing in place.",
                )
        except OSError:
            continue
    return None


def _check_steam_client_and_procs(root: Path) -> list[DiagnosticCheck]:
    manifests_pkg = sorted(glob.glob(str(root / "package" / "steam_client_*.manifest*")))
    client_version = Path(manifests_pkg[0]).name if manifests_pkg else ""
    steam_procs = [p for p in psutil.process_iter(["name"]) if "steam" in (p.info.get("name") or "").lower()]
    proc_names = sorted({p.info.get("name") or "?" for p in steam_procs})[:8]
    return [
        DiagnosticCheck(
            name="steam_client",
            category=CATEGORY,
            check_type="software",
            status=Severity.OK,
            summary=f"Steam client found at {root}" + (f" (package: {client_version})" if client_version else ""),
            details={"root": str(root), "package": client_version},
        ),
        DiagnosticCheck(
            name="steam_client_process",
            category=CATEGORY,
            check_type="software",
            status=Severity.OK if steam_procs else Severity.WARN,
            summary=f"Steam processes running: {len(steam_procs)}",
            details={"count": len(steam_procs), "names": proc_names},
            recommendation="Client not running — start it manually to reproduce customer-reported faults."
            if not steam_procs
            else None,
        ),
    ]


def _check_steam_manifests(libraries: list[Path]) -> DiagnosticCheck:
    game_manifests = [m for lib in libraries for m in glob.glob(str(lib / "steamapps" / "appmanifest_*.acf"))]
    broken = [m for m in game_manifests if Path(m).stat().st_size < 64]
    return DiagnosticCheck(
        name="steam_game_manifests",
        category=CATEGORY,
        check_type="software",
        status=Severity.WARN if broken else Severity.OK,
        summary=f"{len(game_manifests)} installed game manifest(s){f', {len(broken)} abnormal (truncated/corrupt)' if broken else ''}",
        details={"count": len(game_manifests), "broken_samples": [Path(b).name for b in broken[:5]]},
        recommendation="Broken manifests — verify integrity of affected titles from Steam ( mutates state; HITL approval required before any 'verify' run)."
        if broken
        else None,
    )


def run_steam_triage(audit: AuditLogger, steam_root: Path | None = None) -> list[DiagnosticCheck]:
    """Read-only Steam intake: client, running process, libraries, manifests, logs, SteamOS."""
    root = steam_root if steam_root is not None else _find_steam_root()
    steam_bin = shutil.which("steam")

    if root is None:
        return [
            DiagnosticCheck(
                name="steam_client",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary="No Steam installation found (~/.local/share/Steam, ~/.steam/*)"
                + (" but `steam` binary on PATH." if steam_bin else "."),
                details={"binary": steam_bin},
                recommendation="Confirm with the customer whether Steam games are in scope for this intake."
                if steam_bin
                else "Install Steam on the bench PC or image the drive for offline inspection.",
            )
        ]

    libraries = _parse_library_vdf(root / "steamapps" / "libraryfolders.vdf") or [root]
    checks: list[DiagnosticCheck] = [
        *_check_steam_client_and_procs(root),
        _check_steam_libraries(libraries),
        _check_steam_manifests(libraries),
        _check_steam_logs(root),
    ]
    steamos_chk = _check_steamos(root)
    if steamos_chk is not None:
        checks.append(steamos_chk)
    return checks
