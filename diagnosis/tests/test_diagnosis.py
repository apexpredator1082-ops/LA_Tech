"""Tests for LA Tech safety guardrails, triage modules, CLI, and FastAPI endpoints."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from diagnosis.android.triage import run_android_triage
from diagnosis.apple.triage import run_apple_triage
from diagnosis.core.audit import AuditLogger, read_audit_entries
from diagnosis.core.models import Severity
from diagnosis.core.pipeline import parse_work_order_input
from diagnosis.core.runner import run_triage
from diagnosis.core.safety import CommandResult, SafetyViolationError, run_readonly, validate_readonly_command
from diagnosis.ui.app import app


def test_qr_and_work_order_parser() -> None:
    assert parse_work_order_input("WO-1042") == ("WO-1042", None)
    assert parse_work_order_input('{"work_order": "WO-2099"}') == ("WO-2099", '{"work_order": "WO-2099"}')
    assert parse_work_order_input("https://latech.local/wo/WO-7788?src=qr") == (
        "WO-7788",
        "https://latech.local/wo/WO-7788?src=qr",
    )
    assert parse_work_order_input("https://latech.local/intake?wo=WO-5501") == (
        "WO-5501",
        "https://latech.local/intake?wo=WO-5501",
    )
    assert parse_work_order_input("WO:9912") == ("9912", "WO:9912")
    with pytest.raises(ValueError):
        parse_work_order_input("   ")


def test_forbidden_commands_blocked(tmp_path: Path) -> None:
    audit = AuditLogger("test-safety", logs_dir=tmp_path)
    blocked_cmds = [
        ["rm", "-rf", "/tmp/foo"],
        ["dd", "if=/dev/zero", "of=/dev/sda"],
        ["mkfs.ext4", "/dev/sda1"],
        ["fsck", "/dev/sda1"],
        ["sudo", "ls"],
        ["mount", "-o rw", "/dev/sdb1", "/mnt"],
        ["adb", "flash", "boot", "boot.img"],
        ["fastboot", "erase", "userdata"],
    ]
    for cmd in blocked_cmds:
        with pytest.raises(SafetyViolationError):
            run_readonly(cmd, audit=audit, category="test")

    entries = read_audit_entries("test-safety", logs_dir=tmp_path)
    assert len(entries) == len(blocked_cmds)
    assert all(e.blocked is True for e in entries)


def test_readonly_command_executes_and_audits(tmp_path: Path) -> None:
    validate_readonly_command(["python3", "--version"])
    audit = AuditLogger("test-ro", logs_dir=tmp_path)
    res = run_readonly(["python3", "--version"], audit=audit, category="pc")
    assert res.exit_code == 0
    assert len(res.output_sha256) == 64
    entries = read_audit_entries("test-ro", logs_dir=tmp_path)
    assert len(entries) == 1
    assert entries[0].exit_code == 0


def test_apple_triage_with_mocked_idevice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"idevice_id", "ideviceinfo"} else None)

    def fake_run_readonly(cmd: list[str], audit: AuditLogger, category: str, target_path: str | None = None, timeout: int = 15) -> CommandResult:
        joined = " ".join(cmd)
        if "-l" in cmd:
            out = "00008110-001122334455\n"
        elif "com.apple.mobile.battery" in joined:
            out = "BatteryCurrentCapacity: 12\nBatteryIsCharging: false\n"
        elif "com.apple.disk_usage" in joined:
            out = "TotalDataCapacity: 1000\nTotalDataAvailable: 40\n"
        else:
            out = "DeviceName: Customer iPhone\nProductType: iPhone15,2\nProductVersion: 17.5\nActivationState: Activated\n"
        return CommandResult(cmd, 0, out, "", "0" * 64, False)

    monkeypatch.setattr("diagnosis.apple.triage.run_readonly", fake_run_readonly)
    audit = AuditLogger("test-apple", logs_dir=tmp_path)
    checks = run_apple_triage(audit)
    by_name = {c.name: c for c in checks}
    assert by_name["apple_device_detection"].status == Severity.OK
    assert by_name["apple_battery_00008110"].status == Severity.WARN
    assert by_name["apple_storage_00008110"].status == Severity.CRITICAL


def test_android_triage_with_mocked_adb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"adb", "fastboot"} else None)

    def fake_run_readonly(cmd: list[str], audit: AuditLogger, category: str, target_path: str | None = None, timeout: int = 15) -> CommandResult:
        joined = " ".join(cmd)
        if cmd[0].endswith("fastboot"):
            out = ""
        elif "devices -l" in joined:
            out = "List of devices attached\nABC12345 device product:panther model:Pixel_7\n"
        elif "ro.product.model" in joined:
            out = "Pixel 7\n"
        elif "ro.build.version.release" in joined:
            out = "14\n"
        elif "ro.boot.verifiedbootstate" in joined:
            out = "orange\n"
        elif "ro.boot.flash.locked" in joined:
            out = "0\n"
        elif "dumpsys battery" in joined:
            out = "level: 82\ntemperature: 470\nhealth: 2\n"
        elif "df -h /data" in joined:
            out = "Filesystem Size Used Avail Use% Mounted on\n/dev/block/dm-5 110G 105G 5G 96% /data\n"
        elif "logcat" in joined:
            out = "FATAL EXCEPTION: main\n"
        else:
            out = "2024-06-05\n"
        return CommandResult(cmd, 0, out, "", "0" * 64, False)

    monkeypatch.setattr("diagnosis.android.triage.run_readonly", fake_run_readonly)
    audit = AuditLogger("test-android", logs_dir=tmp_path)
    checks = run_android_triage(audit)
    by_name = {c.name: c for c in checks}
    assert by_name["android_identity_ABC12345"].status == Severity.WARN
    assert by_name["android_battery_ABC12345"].status == Severity.CRITICAL
    assert by_name["android_storage_ABC12345"].status == Severity.CRITICAL
    assert by_name["android_crashlog_ABC12345"].status == Severity.WARN


def test_data_recovery_preflight_pass_and_halt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    img = tmp_path / "clone.img"
    img.write_bytes(b"LA-TECH-RECOVERY-TEST" * 100)
    dest = tmp_path / "dest"
    dest.mkdir()

    report_ok = run_triage(
        targets=["data_recovery"],
        ticket_id="rec-pass",
        source_path=str(img),
        dest_path=str(dest),
        expected_id="clone.img",
        logs_dir=tmp_path / "logs",
    )
    assert report_ok.overall_status in {Severity.OK, Severity.WARN}
    assert not report_ok.halt_reasons

    report_mismatch = run_triage(
        targets=["data_recovery"],
        ticket_id="rec-mismatch",
        source_path=str(img),
        dest_path=str(dest),
        expected_id="wrong-uuid-1234",
        logs_dir=tmp_path / "logs",
    )
    assert report_mismatch.overall_status == Severity.HALT

    monkeypatch.setattr(shutil, "disk_usage", lambda _p: SimpleNamespace(total=1000, used=900, free=100))
    report_space = run_triage(
        targets=["data_recovery"],
        ticket_id="rec-space",
        source_path=str(img),
        dest_path=str(dest),
        logs_dir=tmp_path / "logs",
    )
    assert report_space.overall_status == Severity.HALT


def test_pc_triage_and_fastapi_placeholders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("diagnosis.core.runner.DEFAULT_LOGS_DIR", tmp_path)
    monkeypatch.setattr("diagnosis.ui.app.list_recent_tickets", lambda limit=30: [])
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "#C1383A" in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["mode"] == "read_only"

    servers = client.get("/api/servers")
    assert servers.status_code == 200
    assert any(s["role"] == "node-53" for s in servers.json())

    pipeline = client.get("/api/pipeline")
    assert pipeline.status_code == 200
    assert pipeline.json()["status"] == "pending_integration"

    missing_wo = client.post("/api/triage", json={"targets": ["pc"]})
    assert missing_wo.status_code == 400

    resp = client.post("/api/triage", json={"targets": ["pc"], "qr_payload": '{"work_order": "WO-9001"}'})
    assert resp.status_code == 200
    data = resp.json()
    assert data["work_order"] == "WO-9001"
    assert data["ticket_id"] == "WO-9001"
    checks = {c["name"]: c for c in data["checks"]}
    assert "pc_cpu_memory" in checks
    assert "/system_ext" not in checks["pc_filesystems"]["summary"]
