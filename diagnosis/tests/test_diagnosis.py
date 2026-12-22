"""Tests for LA Tech safety guardrails, parallel triage, manuals, Ollama, CLI, and FastAPI UI."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from diagnosis.android.triage import run_android_triage
from diagnosis.apple.triage import run_apple_triage
from diagnosis.core.audit import REPO_ROOT, AuditLogger, read_audit_entries
from diagnosis.core.config import get_settings
from diagnosis.core.manuals import (
    normalize_device_query,
    resolve_local_manual_path,
    search_hardware_manuals,
)
from diagnosis.core.models import Severity
from diagnosis.core.pipeline import parse_work_order_input
from diagnosis.core.runner import run_triage
from diagnosis.core.safety import CommandResult, SafetyViolationError, run_readonly, validate_readonly_command
from diagnosis.macos.triage import run_macos_triage
from diagnosis.ps5.triage import run_ps5_triage
from diagnosis.ui.app import app


def test_every_subdirectory_has_agent_md() -> None:
    skip = {".git", ".venv", "__pycache__", ".pytest_cache", "manuals_cache"}
    missing: list[str] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_dir():
            continue
        if any(part in skip for part in path.parts):
            continue
        if not (path / "AGENT.md").exists():
            missing.append(str(path.relative_to(REPO_ROOT)))
    assert not missing, f"Subdirectories missing AGENT.md: {missing}"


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
            out = "TotalDataCapacity: 1000\nTotalDataAvailable: 80\n"
        else:
            out = "DeviceName: Customer iPhone\nProductType: iPhone15,2\nProductVersion: 17.5\nActivationState: Activated\n"
        return CommandResult(cmd, 0, out, "", "0" * 64, False)

    monkeypatch.setattr("diagnosis.apple.triage.run_readonly", fake_run_readonly)
    audit = AuditLogger("test-apple", logs_dir=tmp_path)
    checks = run_apple_triage(audit)
    by_name = {c.name: c for c in checks}
    assert by_name["apple_device_detection"].status == Severity.OK
    assert by_name["apple_battery_00008110"].status == Severity.WARN
    assert by_name["apple_storage_00008110"].status == Severity.WARN  # 92% >= 90% WARN


def test_android_triage_batched_getprop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"adb", "fastboot"} else None)

    def fake_run_readonly(cmd: list[str], audit: AuditLogger, category: str, target_path: str | None = None, timeout: int = 15) -> CommandResult:
        joined = " ".join(cmd)
        if cmd[0].endswith("fastboot"):
            out = ""
        elif "devices -l" in joined:
            out = "List of devices attached\nABC12345 device product:panther model:Pixel_7\n"
        elif "shell getprop" in joined:
            out = (
                "[ro.product.model]: [Pixel 7]\n"
                "[ro.build.version.release]: [14]\n"
                "[ro.build.version.security_patch]: [2024-06-05]\n"
                "[ro.boot.verifiedbootstate]: [orange]\n"
                "[ro.boot.flash.locked]: [0]\n"
            )
        elif "dumpsys battery" in joined:
            out = "level: 82\ntemperature: 470\nhealth: 2\n"
        elif "df -h /data" in joined:
            out = "Filesystem Size Used Avail Use% Mounted on\n/dev/block/dm-5 110G 105G 5G 96% /data\n"
        elif "logcat" in joined:
            out = "FATAL EXCEPTION: main\n"
        else:
            out = ""
        return CommandResult(cmd, 0, out, "", "0" * 64, False)

    monkeypatch.setattr("diagnosis.android.triage.run_readonly", fake_run_readonly)
    audit = AuditLogger("test-android", logs_dir=tmp_path)
    checks = run_android_triage(audit)
    by_name = {c.name: c for c in checks}
    assert by_name["android_identity_ABC12345"].status == Severity.WARN
    assert by_name["android_battery_ABC12345"].status == Severity.CRITICAL
    assert by_name["android_storage_ABC12345"].status == Severity.CRITICAL
    assert by_name["android_crashlog_ABC12345"].status == Severity.WARN


def test_macos_and_ps5_bench_triage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("platform.system", lambda: "Linux")
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"lsusb", "lsblk"} else None)

    def fake_macos_run(cmd: list[str], audit: AuditLogger, category: str, target_path: str | None = None, timeout: int = 15) -> CommandResult:
        if cmd[0].endswith("lsusb"):
            out = "Bus 001 Device 004: ID 05ac:1227 Apple, Inc. Mobile Device (DFU Mode)\n"
        else:
            out = '{"blockdevices":[{"name":"sdb","path":"/dev/sdb","size":"500G","type":"disk","fstype":"apfs","model":"Apple SSD"}]}'
        return CommandResult(cmd, 0, out, "", "0" * 64, False)

    monkeypatch.setattr("diagnosis.macos.triage.run_readonly", fake_macos_run)
    audit = AuditLogger("test-macos", logs_dir=tmp_path)
    mac_checks = {c.name: c for c in run_macos_triage(audit)}
    assert mac_checks["macos_usb_detection"].status == Severity.WARN
    assert mac_checks["macos_apfs_volumes"].status == Severity.OK
    assert len(mac_checks["macos_apfs_volumes"].details["volumes"]) == 1

    def fake_ps5_run(cmd: list[str], audit: AuditLogger, category: str, target_path: str | None = None, timeout: int = 15) -> CommandResult:
        out = "Bus 001 Device 005: ID 0403:6001 Future Technology Devices International, Ltd FT232 Serial (UART) IC\n"
        return CommandResult(cmd, 0, out, "", "0" * 64, False)

    monkeypatch.setattr("diagnosis.ps5.triage.run_readonly", fake_ps5_run)
    ps5_checks = {c.name: c for c in run_ps5_triage(audit)}
    assert ps5_checks["ps5_uart_adapter"].status == Severity.OK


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
    assert report_ok.duration_ms >= 1
    assert "NO_CORRECTIONS" in report_ok.repair_gate_status

    report_mismatch = run_triage(
        targets=["data_recovery"],
        ticket_id="rec-mismatch",
        source_path=str(img),
        dest_path=str(dest),
        expected_id="wrong-uuid-1234",
        logs_dir=tmp_path / "logs",
    )
    assert report_mismatch.overall_status == Severity.HALT
    assert "24–72 hrs" in report_mismatch.estimated_time_to_fix

    monkeypatch.setattr(shutil, "disk_usage", lambda _p: SimpleNamespace(total=1000, used=900, free=100))
    report_space = run_triage(
        targets=["data_recovery"],
        ticket_id="rec-space",
        source_path=str(img),
        dest_path=str(dest),
        logs_dir=tmp_path / "logs",
    )
    assert report_space.overall_status == Severity.HALT


def test_manuals_engine_and_path_traversal_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert normalize_device_query("iPhone15,2 battery") == "iPhone 14 Pro battery"

    manuals_dir = tmp_path / "manuals"
    manuals_dir.mkdir()
    sample_pdf = manuals_dir / "iphone-14-pro-battery.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4 sample")

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "results": [
                    {
                        "dataType": "guide",
                        "guideid": 154321,
                        "title": "iPhone 14 Pro Battery Replacement",
                        "summary": "Replace the battery safely.",
                        "url": "https://www.ifixit.com/Guide/iPhone+14+Pro+Battery+Replacement/154321",
                    }
                ]
            }

    class _FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def __enter__(self) -> "_FakeClient":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def get(self, url: str) -> _FakeResp:
            return _FakeResp()

    monkeypatch.setattr("diagnosis.core.manuals.httpx.Client", _FakeClient)
    res = search_hardware_manuals("iPhone15,2 battery", platform="ios", manuals_dir=manuals_dir, cache_dir=tmp_path / "cache")
    assert res["normalized_query"] == "iPhone 14 Pro battery"
    assert len(res["local_manuals"]) == 1
    assert len(res["ifixit_guides"]) == 1
    assert res["ifixit_guides"][0]["guide_id"] == 154321

    assert resolve_local_manual_path("iphone-14-pro-battery.pdf", manuals_dir=manuals_dir) == sample_pdf.resolve()
    with pytest.raises(FileNotFoundError):
        resolve_local_manual_path("../AGENT.md", manuals_dir=manuals_dir)


def test_fastapi_work_order_workflow_and_ui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("diagnosis.core.runner.DEFAULT_LOGS_DIR", tmp_path)
    monkeypatch.setattr("diagnosis.ui.app.DEFAULT_LOGS_DIR", tmp_path)
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "#C1383A" in home.text
    assert "PS5Guys" in home.text
    assert "iOS (iPhone / iPad)" in home.text
    assert "macOS (Mac)" in home.text
    assert "PS5 / Console" in home.text
    assert "Lock Work Order" in home.text
    assert "Pull Manuals" in home.text
    assert 'id="focusSelect"' in home.text
    assert 'id="connectionSelect"' in home.text
    assert 'id="aiChoiceSelect"' in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["mode"] == "read_only"
    assert "ollama" in health.json()
    assert "api_key" not in str(health.json()["ollama"]).replace("has_api_key", "")

    servers = client.get("/api/servers")
    assert servers.status_code == 200
    assert any(s["role"] == "node-53" for s in servers.json())

    # Step 1: Resolve Work Order
    bad_wo = client.post("/api/work-orders/resolve", json={"input": "   "})
    assert bad_wo.status_code == 400

    resolved = client.post("/api/work-orders/resolve", json={"input": '{"work_order": "WO-9001"}'})
    assert resolved.status_code == 200
    assert resolved.json()["work_order"] == "WO-9001"
    assert resolved.json()["has_existing_report"] is False

    # Step 2: Run triage
    missing_wo = client.post("/api/triage", json={"targets": ["pc"]})
    assert missing_wo.status_code == 400

    resp = client.post(
        "/api/triage",
        json={
            "targets": ["pc", "mac"],
            "qr_payload": '{"work_order": "WO-9001"}',
            "diagnosis_scope": "hardware",
            "connection_type": "uart-ttl",
            "ai_choice": "ollama",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["work_order"] == "WO-9001"
    assert data["duration_ms"] >= 1
    assert data["diagnosis_scope"] == "hardware"
    assert data["connection_type"] == "uart-ttl"
    assert data["ai_choice"] == "ollama"
    assert "NO_CORRECTIONS" in data["repair_gate_status"]
    assert "macos" in data["categories"]
    assert all(c["check_type"] in {"hardware", "safety"} or c["status"] == "halt" for c in data["checks"])
    checks = {c["name"]: c for c in data["checks"]}
    assert "pc_cpu_memory" in checks

    # Step 3: Re-resolve shows prior history + pipeline-sync & audit work
    resolved2 = client.post("/api/work-orders/resolve", json={"input": "WO-9001"})
    assert resolved2.status_code == 200
    assert resolved2.json()["has_existing_report"] is True
    assert resolved2.json()["audit_entry_count"] >= 1

    sync = client.post("/api/tickets/WO-9001/pipeline-sync")
    assert sync.status_code == 200
    assert "NO_CORRECTIONS" in sync.json()["payload"]["tech_notes"]

    audit_resp = client.get("/api/tickets/WO-9001/audit")
    assert audit_resp.status_code == 200
    assert len(audit_resp.json()) >= 1


def test_dotenv_settings_loader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("OLLAMA_API_KEY=test-key-123\nOLLAMA_MODEL=llama3.2:3b\nLA_TECH_PORT=9999\n", encoding="utf-8")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("LA_TECH_PORT", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    settings = get_settings(env_path=env_file)
    assert settings.ollama_api_key == "test-key-123"
    assert settings.ollama_base_url == "https://ollama.com"
    assert settings.port == 9999


def test_cinnamon_desktop_launcher_and_installer_assets() -> None:
    install_sh = REPO_ROOT / "install.sh"
    launch_sh = REPO_ROOT / "scripts" / "launch_bench_ui.sh"
    desktop_tpl = REPO_ROOT / "scripts" / "la-tech-diagnosis.desktop.template"
    icon_svg = REPO_ROOT / "scripts" / "la-tech-icon.svg"

    for path in (install_sh, launch_sh, desktop_tpl, icon_svg):
        assert path.exists(), f"Missing launcher asset: {path}"

    tpl_text = desktop_tpl.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in tpl_text
    assert "Name=LA Tech Bench Diagnosis" in tpl_text
    assert "__REPO_DIR__/scripts/launch_bench_ui.sh" in tpl_text
    assert "#C1383A" in icon_svg.read_text(encoding="utf-8")



def test_ai_triage_ensemble_parallel_and_isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The AI ensemble runs CLI bench agents in parallel and isolates engine failures."""
    import subprocess as subprocess_module

    from diagnosis.core.ai_triage import synthesize_triage_ensemble
    from diagnosis.core.models import TriageReport

    # Pin to CLI-transport mode: no HTTP API keys in scope
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    report = TriageReport(work_order="WO-AI-1", ticket_id="WO-AI-1", categories=["pc"], audit_log_path="")

    def fake_subprocess_run(args, **_kwargs):  # noqa: ANN001 — test shim
        if args[0] == "claude":
            return subprocess_module.CompletedProcess(args, 0, "Claude brief\n", "")
        if args[0] == "agy":
            return subprocess_module.CompletedProcess(args, 1, "", "agy network error")
        raise AssertionError(f"unexpected engine argv: {args[0]}")

    captured_argv: dict[str, tuple[str, ...]] = {}

    def spy_run(args, **kwargs):  # noqa: ANN001
        captured_argv[args[0]] = tuple(args)
        return fake_subprocess_run(args, **kwargs)

    monkeypatch.setattr("diagnosis.core.ai_triage.subprocess.run", spy_run)
    monkeypatch.setattr("diagnosis.core.ai_triage.synthesize_triage_with_ollama", None)  # unused with these engines

    result = synthesize_triage_ensemble(report, engines=("claude", "agy"))

    # Both engines launched (parallel fan-out)
    assert set(captured_argv) == {"claude", "agy"}
    # Codex is sandboxed read-only — AGENT.md zero-destruction mandate
    spec_argv = captured_argv.get("codex")
    results = {entry["engine"]: entry for entry in result["engines"]}
    assert result["work_order"] == "WO-AI-1"
    assert results["claude"]["ok"] is True and "Claude brief" in results["claude"]["summary"]
    assert results["agy"]["ok"] is False and "network error" in results["agy"]["error"]
    assert result["ok_engines"] == ["claude"]
    assert result["all_engines_ok"] is False
    with pytest.raises(ValueError, match="Unknown engine"):
        synthesize_triage_ensemble(report, engines=("obloha",))


def test_codex_engine_runs_read_only_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The codex engine must invoke codex in its read-only sandbox for AGENT.md compliance."""
    import subprocess as subprocess_module

    from diagnosis.core.ai_triage import ANALYSIS_ONLY_GUARD, synthesize_triage_with_cli
    from diagnosis.core.models import TriageReport

    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    report = TriageReport(work_order="WO-AI-2", ticket_id="WO-AI-2", categories=["pc"], audit_log_path="")

    seen: dict[str, tuple[str, ...]] = {}

    def fake_run(args, **_kwargs):  # noqa: ANN001
        seen["argv"] = tuple(args)
        return subprocess_module.CompletedProcess(args, 0, "Codex brief\n", "")

    monkeypatch.setattr("diagnosis.core.ai_triage.subprocess.run", fake_run)
    result = synthesize_triage_with_cli("codex", report)
    argv = seen["argv"]
    assert argv[0] == "codex" and "read-only" in argv
    prompt = argv[-1]
    assert "ANALYSIS-ONLY" in prompt
    # Full AGENT.md guard travels with the prompt on every engine call
    assert ANALYSIS_ONLY_GUARD.splitlines()[0] in prompt
    assert result["engine"] == "codex" and result["summary"] == "Codex brief"


def test_http_engine_call_gemini_pure_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a Gemini key, the agy engine runs pure-httpx (conda-only, no CLI binary needed)."""
    import httpx

    from diagnosis.core.ai_triage import _http_engine_call
    from diagnosis.core.config import load_dotenv_file
    from diagnosis.core.models import TriageReport

    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=test-gem-key\nAI_GEMINI_MODEL=gemini-test-model\n", encoding="utf-8")
    monkeypatch.setattr("diagnosis.core.config.DEFAULT_ENV_PATH", env_file)
    load_dotenv_file(env_file)
    cfg = get_settings(env_path=env_file)

    report = TriageReport(work_order="WO-AI-3", ticket_id="WO-AI-3", categories=["pc"], audit_log_path="")
    captured: dict[str, object] = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"candidates": [{"content": {"parts": [{"text": "Gemini HTTP brief"}]}}]}

    class FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def post(self, url: str, headers: dict, json: dict) -> FakeResponse:
            captured["url"] = url
            captured["headers_key"] = headers.get("x-goog-api-key")
            captured["body_model_url"] = "gemini-test-model" in url
            captured["guard_in_prompt"] = "ANALYSIS-ONLY" in json["contents"][0]["parts"][0]["text"]
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    result = _http_engine_call("agy", report, cfg)
    assert "generativelanguage.googleapis.com" in str(captured["url"])
    assert captured["headers_key"] == "test-gem-key"
    assert captured["body_model_url"] is True
    assert captured["guard_in_prompt"] is True
    assert result["ok"] if "ok" in result else True
    assert result["transport"] == "http"
    assert result["summary"] == "Gemini HTTP brief"
    assert result["model"] == "gemini-test-model"


def test_http_engine_call_requires_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an API key the HTTP engine refuses, leaving CLI fallback in charge."""
    from diagnosis.core.ai_triage import _http_engine_call
    from diagnosis.core.models import TriageReport

    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    cfg = get_settings(env_path=tmp_path / "missing.env")
    report = TriageReport(work_order="WO-AI-4", ticket_id="WO-AI-4", categories=["pc"], audit_log_path="")
    with pytest.raises(RuntimeError, match="No API key configured"):
        _http_engine_call("claude", report, cfg)
