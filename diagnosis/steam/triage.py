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
            path_text = tail.strip().strip(",\" \t\\\\")
            path_text = path_text.replace("\\\\", "/")
            if path_text and Path(path_text).is_dir():
                libraries.append(Path(path_text))
        if in_folders and line == "}" and libraries:
            break
    return libraries


def run_steam_triage(audit: AuditLogger, steam_root: Path | None = None) -> list[DiagnosticCheck]:
    """Read-only Steam intake: client, running process, libraries, manifests, logs, SteamOS."""
    checks: list[DiagnosticCheck] = []
    root = steam_root if steam_root is not None else _find_steam_root()
    steam_bin = shutil.which("steam")

    if root is None:
        checks.append(
            DiagnosticCheck(
                name="steam_client",
                category=CATEGORY,
                check_type="software",
                status=Severity.WARN,
                summary="No Steam installation found (~/.local/share/Steam, ~/.steam/*)" + (" but `steam` binary on PATH." if steam_bin else "."),
                details={"binary": steam_bin},
                recommendation="Confirm with the customer whether Steam games are in scope for this intake." if steam_bin else "Install Steam on the bench PC or image the drive for offline inspection.",
            )
        )
        return checks

    # Client presence + version from package manifest
    client_version = ""
    for manifest in sorted(glob.glob(str(root / "package" / "steam_client_*.manifest*"))):
        client_version = Path(manifest).name
        break
    checks.append(
        DiagnosticCheck(
            name="steam_client",
            category=CATEGORY,
            check_type="software",
            status=Severity.OK,
            summary=f"Steam client found at {root}" + (f" (package: {client_version})" if client_version else ""),
            details={"root": str(root), "package": client_version},
        )
    )

    # Running process evidence (read-only psutil scan)
    steam_procs = [p for p in psutil.process_iter(["name"]) if "steam" in (p.info.get("name") or "").lower()]
    checks.append(
        DiagnosticCheck(
            name="steam_client_process",
            category=CATEGORY,
            check_type="software",
            status=Severity.OK if steam_procs else Severity.WARN,
            summary=f"Steam processes running: {len(steam_procs)}",
            details={"count": len(steam_procs), "names": sorted({p.info.get("name") or "?" for p in steam_procs})[:8]},
            recommendation="Client not running — start it manually to reproduce customer-reported faults." if not steam_procs else None,
        )
    )

    # Libraries + free space
    libraries = _parse_library_vdf(root / "steamapps" / "libraryfolders.vdf") or [root]
    space_rows: list[dict[str, object]] = []
    library_sev = Severity.OK
    for lib in libraries:
        try:
            usage = psutil.disk_usage(str(lib))
            free_gb = round(usage.free / (1024 ** 3), 1)
            pct_free = round(100 * usage.free / usage.total, 1)
        except (OSError, PermissionError):
            free_gb = None
            pct_free = None
        space_rows.append({"library": str(lib), "free_gb": free_gb, "percent_free": pct_free})
        if pct_free is not None:
            if pct_free < 5 or (free_gb is not None and free_gb < 2):
                library_sev = Severity.CRITICAL
            elif pct_free < 10:
                library_sev = max(library_sev, Severity.WARN) if library_sev != Severity.CRITICAL else library_sev
    checks.append(
        DiagnosticCheck(
            name="steam_libraries",
            category=CATEGORY,
            check_type="hardware",
            status=library_sev,
            summary=f"{len(libraries)} Steam librar{'y' if len(libraries) == 1 else 'ies'} — lowest free space: "
            + f"{min((r['free_gb'] for r in space_rows if r['free_gb'] is not None), default=None)} GB",
            details={"libraries": space_rows},
            recommendation="Free space critically low — Steam updates/installs will fail; move games to another library disk (HITL-approved operation only)." if library_sev != Severity.OK else None,
        )
    )

    # Game manifests
    manifests: list[str] = []
    for lib in libraries:
        manifests.extend(glob.glob(str(lib / "steamapps" / "appmanifest_*.acf")))
    broken = [m for m in manifests if Path(m).stat().st_size < 64]
    checks.append(
        DiagnosticCheck(
            name="steam_game_manifests",
            category=CATEGORY,
            check_type="software",
            status=Severity.WARN if broken else Severity.OK,
            summary=f"{len(manifests)} installed game manifest(s){f', {len(broken)} abnormal (truncated/corrupt)' if broken else ''}",
            details={"count": len(manifests), "broken_samples": [Path(b).name for b in broken[:5]]},
            recommendation="Broken manifests — verify integrity of affected titles from Steam ( mutates state; HITL approval required before any 'verify' run)." if broken else None,
        )
    )

    # Logs evidence (tail only)
    log_hits: list[str] = []
    for log_path in sorted(glob.glob(str(root / "logs" / "*.log")) + glob.glob(str(root / "logs" / "*.txt")))[-6:]:
        try:
            tail = Path(log_path).read_text(encoding="utf-8", errors="ignore").splitlines()[-80:]
        except OSError:
            continue
        matches = [ln.strip() for ln in tail if any(sig in ln for sig in LOG_ERROR_SIGNATURES)]
        if matches:
            log_hits.append(f"{Path(log_path).name}: {matches[-1][:160]}")
    checks.append(
        DiagnosticCheck(
            name="steam_logs",
            category=CATEGORY,
            check_type="software",
            status=Severity.WARN if log_hits else Severity.OK,
            summary=f"Steam logs error signatures: {len(log_hits)}" if log_hits else "Steam logs clean (tail scan).",
            details={"samples": log_hits[:6]},
            recommendation="Cross-check 'update failed'/'DiskWriteFailure' with disk health before blaming the network." if log_hits else None,
        )
    )

    # SteamOS (Deck) detection
    steamos = False
    for cand in ("/etc/os-release", Path(root).parent / "os-release"):
        try:
            os_release = Path(cand).read_text(encoding="utf-8", errors="ignore")
            if "steamos" in os_release.lower():
                steamos = True
                break
        except OSError:
            continue
    if steamos:
        checks.append(
            DiagnosticCheck(
                name="steam_steamos",
                category=CATEGORY,
                check_type="software",
                status=Severity.OK,
                summary="Bench/host OS is SteamOS (Steam Deck / Deck image).",
                details={"platform": "SteamOS"},
                recommendation="Deck-specific paths: /home/.steampipe + immutable read-only rootfs — image-check rather than repairing in place.",
            )
        )

    return checks
