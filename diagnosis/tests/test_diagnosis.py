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
        ["rm", "-rf", str(tmp_path / "foo")],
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
    import diagnosis.db.store as store_mod

    class _FakePGStore:
        def __init__(self) -> None:
            self.runs: list[dict[str, object]] = []

        def save_triage_report(self, report) -> int:  # noqa: ANN001
            self.runs.append(
                {
                    "work_order": report.work_order,
                    "ticket_id": report.ticket_id,
                    "categories": ", ".join(report.categories),
                    "symptom_note": report.symptom_note or "",
                    "overall_status": report.overall_status.value,
                }
            )
            return len(self.runs)

        def save_ai_brief(self, *_args, **_kwargs) -> None:  # noqa: ANN002, ANN003
            return None

        def search_work_orders(self, query: str = "", **_kwargs) -> list[dict[str, object]]:  # noqa: ANN003
            q = query.strip().lower()
            if not q:
                return list(self.runs)
            return [r for r in self.runs if q in str(r["work_order"]).lower() or q in str(r["symptom_note"]).lower()]

        def get_stats(self) -> dict[str, object]:
            return {
                "db_path": "postgresql://127.0.0.1:5199/la_tech",
                "work_orders_total": len({r["work_order"] for r in self.runs}),
                "triage_runs_total": len(self.runs),
                "runs_by_status": {},
            }

    import diagnosis.ui.app as app_mod
    from diagnosis.ui.auth import AuthConfig

    fake_pg = _FakePGStore()
    monkeypatch.setattr(store_mod, "_PG_DB", None)
    monkeypatch.setattr(store_mod, "get_db", lambda logs_dir=None: fake_pg)
    monkeypatch.setattr(app_mod, "AUTH_CONFIG", AuthConfig("latech", "", "", b"test", disable_auth=True))
    monkeypatch.setattr(app_mod, "AUTH_TOKEN", "")
    monkeypatch.setattr("diagnosis.core.runner.DEFAULT_LOGS_DIR", tmp_path)
    monkeypatch.setattr("diagnosis.ui.app.DEFAULT_LOGS_DIR", tmp_path)
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "PS5Guys" in home.text
    assert "iOS (iPhone / iPad)" in home.text
    assert "macOS (Mac)" in home.text
    assert "PS5" in home.text
    assert "PS4 (Slim / Pro)" in home.text
    assert "Xbox (One / Series)" in home.text
    assert "Nintendo Switch" in home.text
    assert "Steam Deck" in home.text
    assert "Oculus / Meta Quest VR" in home.text
    assert "Samsung (Galaxy)" in home.text
    assert "Lock Work Order" in home.text
    assert "Pull Manuals" in home.text
    assert 'id="symptomInput"' in home.text
    assert 'id="focusSelect"' in home.text
    assert 'id="connectionSelect"' in home.text
    assert 'id="aiChoiceSelect"' in home.text

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert "#C1383A" in css.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "appendSymptom" in js.text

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
            "symptom_note": "No HDMI output, white light stays on",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["work_order"] == "WO-9001"
    assert data["duration_ms"] >= 1
    assert data["diagnosis_scope"] == "hardware"
    assert data["connection_type"] == "uart-ttl"
    assert data["ai_choice"] == "ollama"
    assert data["symptom_note"] == "No HDMI output, white light stays on"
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

    # Step 4: PostgreSQL search & stats endpoints
    db_search = client.get("/api/db/work-orders?q=HDMI")
    assert db_search.status_code == 200
    assert any(r["work_order"] == "WO-9001" for r in db_search.json())

    db_stats = client.get("/api/db/stats")
    assert db_stats.status_code == 200
    assert db_stats.json()["work_orders_total"] >= 1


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
    from diagnosis.backend.ai_triage import synthesize_triage_ensemble
    from diagnosis.core.models import TriageReport

    # Pin to CLI-transport mode: no HTTP API keys in scope
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    report = TriageReport(work_order="WO-AI-1", ticket_id="WO-AI-1", categories=["pc"], audit_log_path="")

    def fake_subprocess_run(args, **_kwargs):  # noqa: ANN001 — test shim
        if args[0] == "claude":
            return SimpleNamespace(args=args, returncode=0, stdout="Claude brief\n", stderr="")
        if args[0] == "agy":
            return SimpleNamespace(args=args, returncode=1, stdout="", stderr="agy network error")
        raise AssertionError(f"unexpected engine argv: {args[0]}")

    captured_argv: dict[str, tuple[str, ...]] = {}

    def spy_run(args, **kwargs):  # noqa: ANN001
        captured_argv[args[0]] = tuple(args)
        return fake_subprocess_run(args, **kwargs)

    monkeypatch.setattr("diagnosis.backend.ai_triage.subprocess.run", spy_run)
    monkeypatch.setattr("diagnosis.backend.ai_triage.synthesize_triage_with_ollama", None)  # unused with these engines

    result = synthesize_triage_ensemble(report, engines=("claude", "agy"))

    # Both engines launched (parallel fan-out)
    assert set(captured_argv) == {"claude", "agy"}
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
    from diagnosis.backend.ai_triage import ANALYSIS_ONLY_GUARD, synthesize_triage_with_cli
    from diagnosis.core.models import TriageReport

    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    report = TriageReport(work_order="WO-AI-2", ticket_id="WO-AI-2", categories=["pc"], audit_log_path="")

    seen: dict[str, tuple[str, ...]] = {}

    def fake_run(args, **_kwargs):  # noqa: ANN001
        seen["argv"] = tuple(args)
        return SimpleNamespace(args=args, returncode=0, stdout="Codex brief\n", stderr="")

    monkeypatch.setattr("diagnosis.backend.ai_triage.subprocess.run", fake_run)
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

    from diagnosis.backend.ai_triage import _http_engine_call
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
    from diagnosis.backend.ai_triage import _http_engine_call
    from diagnosis.core.models import TriageReport

    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    cfg = get_settings(env_path=tmp_path / "missing.env")
    report = TriageReport(work_order="WO-AI-4", ticket_id="WO-AI-4", categories=["pc"], audit_log_path="")
    with pytest.raises(RuntimeError, match="No API key configured"):
        _http_engine_call("claude", report, cfg)


def test_samsung_switch_quest_triage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """New platform modules: Samsung (Knox), Switch (RCM), Quest — all read-only, mocked IO."""
    import shutil as shutil_mod

    from diagnosis.quest.triage import run_quest_triage
    from diagnosis.samsung.triage import run_samsung_triage
    from diagnosis.switch.triage import run_switch_triage

    monkeypatch.setattr(shutil_mod, "which", lambda name: f"/usr/bin/{name}" if name in {"adb", "lsusb"} else None)

    audit = AuditLogger("test-sqc", logs_dir=tmp_path)

    # --- Switch: pure sysfs scan, monkeypatched glob ---
    import diagnosis.switch.triage as switch_mod

    monkeypatch.setattr(switch_mod, "glob", SimpleNamespace(glob=lambda pat: []))
    switch_checks = run_switch_triage(audit)
    by_name = {c.name: c for c in switch_checks}
    assert by_name["switch_mode"].status == Severity.WARN  # nothing attached
    assert by_name["switch_usb_bus"].status == Severity.OK

    # --- Samsung: adb mocked, Knox blown ---
    def fake_samsung_run(cmd: list[str], audit: AuditLogger, timeout: int = 5):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            out = "List of devices attached\nSAMSUNG1 device usb:1-1 product:r9q model:SM-S916B\n"
        elif joined.endswith("getprop"):
            out = (
                "[ro.product.brand]: [samsung]\n"
                "[ro.product.model]: [SM-S916B]\n"
                "[ro.csc.country_code]: [US]\n"
                "[ro.boot.warranty_bit]: [1]\n"
                "[ro.boot.verifiedbootstate]: [orange]\n"
            )
        elif "dumpsys battery" in joined:
            out = "level: 66\ntemperature: 390\nhealth: 2\n"
        elif "df -h /data" in joined:
            out = "Filesystem Size Used Avail Use% Mounted on\n/dev/block/dm-6 100G 40G 60G 40% /data\n"
        else:
            out = ""
        return (True, out, "")

    import diagnosis.samsung.triage as samsung_mod

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(samsung_mod, "_adb_tool", fake_samsung_run)
        samsung_checks = run_samsung_triage(audit)
    samsung_by = {c.name: c for c in samsung_checks}
    knox = next(c for n, c in samsung_by.items() if n.startswith("samsung_knox_"))
    assert knox.status == Severity.WARN and "BLOWN" in knox.summary

    # --- Quest: adb mocked, valid headset ---
    def fake_quest_run(cmd: list[str], audit: AuditLogger, timeout: int = 5):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            out = "List of devices attached\nQUEST123 device usb:2-1 product:holo model:Quest_3\n"
        elif joined.endswith("getprop"):
            out = (
                "[ro.product.brand]: [Oculus]\n"
                "[ro.product.model]: [Quest 3]\n"
                "[ro.build.version.release]: [12L]\n"
            )
        elif "dumpsys battery" in joined:
            out = "level: 74\ntemperature: 360\nhealth: 2\n"
        elif "df -h /data" in joined:
            out = "Filesystem Size Used Avail Use% Mounted on\n/dev/block/dm-9 100G 55G 45G 55% /data\n"
        else:
            out = ""
        return (True, out, "")

    import diagnosis.quest.triage as quest_mod

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(quest_mod, "_adb_tool", fake_quest_run)
        quest_checks = run_quest_triage(audit)
    quest_by = {c.name: c for c in quest_checks}
    assert any(name.startswith("quest_identity_") for name in quest_by)
    quest_identity = next(c for n, c in quest_by.items() if n.startswith("quest_identity_"))
    assert quest_identity.status == Severity.OK
    assert "Quest 3" in quest_identity.summary


def test_steam_and_xbox_triage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Steam library/logs triage and Xbox USB triage — read-only, mocked IO."""
    from diagnosis.steam.triage import run_steam_triage
    from diagnosis.xbox.triage import run_xbox_triage

    audit = AuditLogger("test-stx", logs_dir=tmp_path)

    # --- Steam: synthetic Steam install in tmp_path ---
    import psutil as psutil_mod

    fake_steam = tmp_path / "Steam"
    (fake_steam / "steamapps").mkdir(parents=True)
    (fake_steam / "logs").mkdir()
    (fake_steam / "package").mkdir()
    (fake_steam / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n' % str(fake_steam).replace("\\", "\\\\"),
        encoding="utf-8",
    )
    (fake_steam / "package" / "steam_client_ubuntu12.manifest.lzma").write_bytes(b"x" * 128)
    (fake_steam / "steamapps" / "appmanifest_570.acf").write_text('"AppState"\n{\n\t"appid"\t\t"570"\n\t"name"\t\t"Steam Test"\n\t"StateFlags"\t\t"4"\n\t"installdir"\t\t"steam_test"\n\t"LastUpdated"\t\t"1777000000"\n\t"SizeOnDisk"\t\t"1024000000"\n\t"buildid"\t\t"12345"\n\t"BytesToDownload"\t\t"0"\n\t"BytesDownloaded"\t\t"0"\n}\n\n', encoding="utf-8")
    (fake_steam / "logs" / "bootstrap_log.txt").write_text("2026-01-01 00:00:00 Update failed: timeout\n", encoding="utf-8")

    class FakeProc:
        def __init__(self) -> None:
            self.info = {"name": "steam"}

        def __iter__(self) -> object:  # psutil treats result via .info attr only
            raise AssertionError("must not iterate")

        def __call__(self) -> None:  # pragma: no cover
            pass

    import types

    fake_psutil = types.SimpleNamespace(
        process_iter=lambda attrs: [FakeProc()],
        disk_usage=lambda p: types.SimpleNamespace(free=20 * 1024**3, total=100 * 1024**3),
    )
    monkeypatch.setattr(psutil_mod, "process_iter", fake_psutil.process_iter, raising=False)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(psutil_mod, "disk_usage", lambda p: fake_psutil.disk_usage(p))
        checks = run_steam_triage(audit, steam_root=fake_steam)
    by_name = {c.name: c for c in checks}
    assert by_name["steam_client"].status == Severity.OK and "Steam client found" in by_name["steam_client"].summary
    assert by_name["steam_client_process"].status == Severity.OK
    assert by_name["steam_libraries"].status == Severity.OK  # 20% free
    assert by_name["steam_game_manifests"].status == Severity.OK
    assert by_name["steam_logs"].status == Severity.WARN
    assert any("Update failed" in hit for hit in by_name["steam_logs"].details["samples"])

    # --- Xbox: no Microsoft devices present — graceful WARN ---
    import diagnosis.xbox.triage as xbox_mod

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(xbox_mod, "_sysfs_usb_devices", lambda: [{"vid": "1d6b", "pid": "0003", "sig": "1d6b:0003", "product": "USB Hub", "path": "usb1"}])
        xbox_checks = run_xbox_triage(audit)
    xbox_by = {c.name: c for c in xbox_checks}
    assert xbox_by["xbox_controllers"].status == Severity.WARN
    assert xbox_by["xbox_bus_scan"].status == Severity.OK

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(xbox_mod, "_sysfs_usb_devices", lambda: [
            {"vid": "045e", "pid": "0b12", "sig": "045e:0b12", "product": "Xbox Series X Controller", "path": "usb2"},
        ])
        xbox2 = {c.name: c for c in run_xbox_triage(audit)}
    assert xbox2["xbox_controllers"].status == Severity.OK and "1" in xbox2["xbox_controllers"].summary


def test_fastboot_unlock_patterns_blocked() -> None:
    """AGENT.md Prohibited Maneuvers: multi-token unlock/flash patterns are caught (regression #1)."""
    blocked = [
        ["fastboot", "oem", "unlock"],
        ["fastboot", "flashing", "unlock"],
        ["fastboot", "flashing", "unlock_critical"],
        ["adb", "shell", "reboot", "bootloader"],
        ["adb", "install", "-r", "/opt/test/app.apk"],
        ["dd", "bs=1M", "if=/dev/zero", "of=/dev/sda"],
        ["wipefs", "-a", "/dev/sdb"],
    ]
    for cmd in blocked:
        with pytest.raises(SafetyViolationError):
            validate_readonly_command(cmd)

    # Word-boundary precision: benign args containing forbidden substrings must pass
    allowed = [
        ["lsblk", "-J", "-o", "NAME,PATH,SIZE,TYPE,TRAN,MODEL,SERIAL"],
        ["smartctl", "--info", "/dev/sda"],
        ["dmesg", "--level=err,crit,alert,emerg"],
        ["df", "-kP"],
        ["system_profiler", "SPHardwareDataType"],
        ["adb", "devices", "-l"],
        ["python3", "--version"],
    ]
    for cmd in allowed:
        validate_readonly_command(cmd)  # must not raise


def test_run_readonly_survives_non_utf8_output(tmp_path: Path) -> None:
    """A tool emitting non-UTF-8 bytes must not crash the triage run (regression #3)."""
    audit = AuditLogger("test-utf8", logs_dir=tmp_path)
    # 0xFF byte is invalid UTF-8; with errors="replace" this decodes instead of raising
    res = run_readonly(["printf", "\\xff\\xfe\\x80bad-bytes"], audit=audit, category="test")
    assert res.exit_code == 0
    assert "\\ufffd" in res.stdout or "bad-bytes" in res.stdout  # replacement char applied


def test_platform_module_crash_isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One crashed platform module becomes a critical check, never a dead report (regression runner)."""
    def boom(_audit: AuditLogger) -> list:
        raise RuntimeError("simulated platform crash")

    # runner imports names directly, so patch its namespace, not diagnosis.pc.triage
    monkeypatch.setattr("diagnosis.core.runner.run_pc_triage", boom)
    report = run_triage(targets=["pc"], ticket_id="crash-iso", logs_dir=tmp_path)
    pc_checks = [c for c in report.checks if c.category == "pc"]
    assert len(pc_checks) == 1
    assert pc_checks[0].status == Severity.CRITICAL
    assert "simulated platform crash" in pc_checks[0].summary

    # Multi-target run: a crash in one platform must not kill the others
    monkeypatch.setattr("diagnosis.core.runner.run_ps5_triage", boom)
    report2 = run_triage(targets=["ps5", "macos"], ticket_id="crash-iso-2", logs_dir=tmp_path / "l2")
    ps5_checks = [c for c in report2.checks if c.category == "ps5"]
    macos_checks = [c for c in report2.checks if c.category == "macos"]
    assert len(ps5_checks) == 1 and ps5_checks[0].status == Severity.CRITICAL
    # macos module still ran and produced real (non-crash) checks alongside the crashed one
    assert len(macos_checks) >= 1
    assert all(c.status != Severity.CRITICAL or "crashed" in c.summary for c in macos_checks)


def test_recompute_status_idempotent() -> None:
    """Calling recompute_status twice must not duplicate halt reasons."""
    from diagnosis.core.models import DiagnosticCheck, TriageReport

    report = TriageReport(work_order="WO-IDEM", ticket_id="WO-IDEM", categories=["pc"], audit_log_path="")
    report.checks.append(
        DiagnosticCheck(
            name="io_error",
            category="data_recovery",
            check_type="safety",
            status=Severity.HALT,
            summary="I/O error on source media",
        )
    )
    report.recompute_status()
    first_pass = list(report.halt_reasons)
    assert report.overall_status == Severity.HALT and len(first_pass) == 1
    report.recompute_status()
    assert report.halt_reasons == first_pass  # unchanged


def test_auth_token_middleware(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """LAN bearer-token gate: disable_auth=True open; token set = /api/* gated, UI + health open."""
    import diagnosis.ui.app as app_mod
    from diagnosis.ui.auth import AuthConfig

    monkeypatch.setattr("diagnosis.ui.app.DEFAULT_LOGS_DIR", tmp_path)
    monkeypatch.setattr(app_mod, "AUTH_CONFIG", AuthConfig("latech", "", "", b"test", disable_auth=True))

    # Mode 1: no token configured (explicit disable_auth) — everything open.
    monkeypatch.setattr(app_mod, "AUTH_TOKEN", "")
    client = TestClient(app_mod.app)
    assert client.get("/api/health").status_code == 200
    assert client.post("/api/work-orders/resolve", json={"input": "WO-AUTH-1"}).status_code == 200

    # Mode 2: token configured — APIs gated, UI shell + health stay reachable.
    monkeypatch.setattr(app_mod, "AUTH_TOKEN", "shop-secret-token")
    client2 = TestClient(app_mod.app)
    assert client2.post("/api/work-orders/resolve", json={"input": "WO-AUTH-1"}).status_code == 401
    assert client2.get("/api/tickets").status_code == 401
    assert client2.get("/api/health").status_code == 200  # liveness stays open
    assert client2.get("/").status_code == 200  # UI shell loads so browser can prompt

    # Wrong token rejected, correct token accepted (header and query forms).
    bad = client2.post(
        "/api/work-orders/resolve",
        json={"input": "WO-AUTH-1"},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert bad.status_code == 401
    ok_header = client2.post(
        "/api/work-orders/resolve",
        json={"input": "WO-AUTH-1"},
        headers={"Authorization": "Bearer shop-secret-token"},
    )
    assert ok_header.status_code == 200
    ok_query = client2.get("/api/tickets?token=shop-secret-token")
    assert ok_query.status_code == 200


def test_pg_store_requires_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    """PostgreSQL (:5199) is the sole store — unset LA_TECH_PG_DSN fails loudly with no SQLite fallback."""
    import diagnosis.db.store as store_mod

    monkeypatch.delenv("LA_TECH_PG_DSN", raising=False)
    monkeypatch.setattr(store_mod, "_PG_DB", None)
    monkeypatch.setattr(
        "diagnosis.core.config.get_settings",
        lambda: SimpleNamespace(pg_dsn=""),
    )
    with pytest.raises(RuntimeError, match="LA_TECH_PG_DSN is required"):
        store_mod.get_db()


def test_explicit_device_target_required_and_wildcard_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Shotgun 'all'/'auto' and empty targets are rejected — tech selects the exact device."""
    import diagnosis.ui.app as app_mod
    from diagnosis.ui.auth import AuthConfig

    monkeypatch.setattr(app_mod, "AUTH_CONFIG", AuthConfig("latech", "", "", b"test", disable_auth=True))
    monkeypatch.setattr(app_mod, "AUTH_TOKEN", "")
    with pytest.raises(ValueError, match="Explicit device platform required"):
        run_triage(targets=[], work_order="WO-EXPLICIT-1", logs_dir=tmp_path)
    with pytest.raises(ValueError, match="Wildcard"):
        run_triage(targets=["all"], work_order="WO-EXPLICIT-2", logs_dir=tmp_path)
    with pytest.raises(ValueError, match="Unknown device platform"):
        run_triage(targets=["microwave"], work_order="WO-EXPLICIT-3", logs_dir=tmp_path)

    client = TestClient(app)
    resp_all = client.post("/api/triage", json={"targets": ["all"], "work_order": "WO-EXPLICIT-4"})
    assert resp_all.status_code == 400


def test_ai_prompt_loads_only_selected_platform_agent_md() -> None:
    """AI brief context injects ONLY the selected device's scoped AGENT.md playbook."""
    import json

    from diagnosis.backend.ai_triage import _build_user_content
    from diagnosis.core.models import TriageReport

    report = TriageReport(
        work_order="WO-PS5-99",
        ticket_id="WO-PS5-99",
        categories=["ps5"],
        symptom_note="No HDMI output, white light stays on",
        audit_log_path="",
    )
    payload = json.loads(_build_user_content(report))
    assert payload["symptom_note"] == "No HDMI output, white light stays on"
    assert list(payload["platform_playbooks"].keys()) == ["ps5"]
    assert "PlayStation 5" in payload["platform_playbooks"]["ps5"]


def test_ui_login_gate_and_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail-closed sign-in gate: / redirects to /login, /api/* + /docs locked, minimal /api/health, HttpOnly cookie login, and 429 rate limit."""
    import diagnosis.ui.app as app_mod
    from diagnosis.ui.auth import AuthConfig, LoginRateLimiter

    # 1. Fail-closed when password is not configured (never exposes bench console accidentally)
    unconfigured = AuthConfig(ui_user="latech", ui_password="", bearer_token="", session_secret=b"k" * 32)
    monkeypatch.setattr(app_mod, "AUTH_CONFIG", unconfigured)
    monkeypatch.setattr(app_mod, "AUTH_TOKEN", "")
    client = TestClient(app)
    assert client.get("/", follow_redirects=False).status_code == 302
    assert client.get("/docs", follow_redirects=False).status_code == 302
    assert client.get("/api/tickets").status_code == 401
    health_anon = client.get("/api/health")
    assert health_anon.status_code == 200
    assert health_anon.json() == {"status": "ok", "mode": "read_only"}  # zero internal leakage
    assert client.post("/api/auth/login", json={"username": "latech", "password": "x"}).status_code == 503  # nosec B105

    # 2. Password configured -> full sign-in gate + brute-force rate limiting
    valid_pw = "-".join(["unit", "bench", "cred"])
    bad_pw = "-".join(["bad", "cred"])
    test_cfg = AuthConfig(
        ui_user="latech",
        ui_password=valid_pw,
        bearer_token="",
        session_secret=b"unit-test-secret-key-32bytes!!!!",
    )
    monkeypatch.setattr(app_mod, "AUTH_CONFIG", test_cfg)
    monkeypatch.setattr(app_mod, "LOGIN_LIMITER", LoginRateLimiter(max_failures=3, window_seconds=300))

    root_anon = client.get("/", follow_redirects=False)
    assert root_anon.status_code == 302
    assert root_anon.headers["location"] == "/login"
    assert root_anon.headers.get("x-frame-options") == "DENY"
    assert client.get("/login").status_code == 200

    for _ in range(3):
        bad = client.post("/api/auth/login", json={"username": "latech", "password": bad_pw})
        assert bad.status_code == 401
    locked = client.post("/api/auth/login", json={"username": "latech", "password": valid_pw})
    assert locked.status_code == 429

    monkeypatch.setattr(app_mod, "LOGIN_LIMITER", LoginRateLimiter(max_failures=5, window_seconds=300))
    ok_login = client.post("/api/auth/login", json={"username": "latech", "password": valid_pw})
    assert ok_login.status_code == 200
    assert "httponly" in ok_login.headers.get("set-cookie", "").lower()

    assert client.get("/").status_code == 200
    assert client.get("/api/tickets").status_code == 200
    assert "tools" in client.get("/api/health").json()

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/tickets").status_code == 401


def test_all_12_ui_clicks_have_specialist_agent_and_pii_safe_web_research(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every UI click maps to a dedicated specialist agent, strips PII from search queries, and runs mandatory web research."""
    from diagnosis.backend.device_agents import DEVICE_AGENTS, resolve_device_agent, run_specialist_web_research
    from diagnosis.core.models import DiagnosticCheck, TriageReport
    from diagnosis.core.runner import VALID_TARGETS
    from diagnosis.core.web_research import build_diagnostic_search_query

    # Every one of the 12 UI targets must have a dedicated specialist agent
    assert set(VALID_TARGETS).issubset(set(DEVICE_AGENTS))
    assert "Windows NT" in DEVICE_AGENTS["xbox"].underlying_os
    assert "Horizon OS" in DEVICE_AGENTS["switch"].underlying_os
    assert "Orbis OS" in DEVICE_AGENTS["ps5"].underlying_os
    assert "XNU" in DEVICE_AGENTS["apple"].underlying_os

    # PII scrubbing: work-order numbers, emails, phone numbers, hex UDIDs must never leak into web search
    query = build_diagnostic_search_query(
        platform_label="Apple iPhone / iPad",
        os_version="iOS 18.3",
        model="iPhone16,2",
        symptom_note="WO-9941 client@example.com 555-123-4567 00008130001234567890abcdef won't charge after drop",
    )
    assert "WO-9941" not in query
    assert "client@example.com" not in query
    assert "555-123-4567" not in query
    assert "00008130001234567890abcdef" not in query
    assert "iOS 18.3" in query and "won't charge" in query

    # Specialist web research uses detected OS version + symptom and injects results
    captured: dict[str, str] = {}

    def fake_search(q: str, max_results: int = 5, timeout: float = 6.0) -> dict[str, object]:
        captured["query"] = q
        return {
            "query": q,
            "fetched_at_utc": "2026-12-22T00:00:00+00:00",
            "source": "duckduckgo",
            "results": [{"title": "iOS 18.3 charging fix", "url": "https://support.apple.com/test", "snippet": "Check USB-C"}],
            "error": None,
        }

    monkeypatch.setattr("diagnosis.backend.device_agents.search_live_diagnostic_kb", fake_search)
    report = TriageReport(
        work_order="WO-IOS-18",
        ticket_id="WO-IOS-18",
        categories=["apple"],
        symptom_note="Will not charge / battery drains fast",
        audit_log_path="",
        checks=[
            DiagnosticCheck(
                name="apple_identity_12345678",
                category="apple",
                check_type="software",
                status=Severity.OK,
                summary="iPhone 15 Pro | iPhone16,2 | iOS 18.3",
                details={"product_type": "iPhone16,2", "ios_version": "18.3"},
            )
        ],
    )
    spec, versions, research = run_specialist_web_research(report)
    assert spec == resolve_device_agent(["apple"])
    assert versions["apple"] == "iOS 18.3"
    assert "iPhone16,2" in captured["query"] and "iOS 18.3" in captured["query"]
    assert research["source"] == "duckduckgo" and len(research["results"]) == 1


def test_mcp_streamable_http_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """POST /mcp speaks JSON-RPC 2.0 MCP (initialize, tools/list, tools/call) and enforces explicit platform selection."""
    import json

    import diagnosis.ui.app as app_mod
    from diagnosis.ui.auth import AuthConfig

    monkeypatch.setattr(app_mod, "AUTH_CONFIG", AuthConfig("latech", "", "", b"test", disable_auth=True))
    monkeypatch.setattr(app_mod, "AUTH_TOKEN", "")
    client = TestClient(app)

    init_resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["serverInfo"]["name"] == "la-tech-bench-mcp"

    list_resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert list_resp.status_code == 200
    tool_names = {t["name"] for t in list_resp.json()["result"]["tools"]}
    assert {"latech_list_specialists", "latech_run_device_triage", "latech_run_specialist_brief", "latech_live_web_research"} <= tool_names

    call_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "latech_list_specialists", "arguments": {}}},
    )
    assert call_resp.status_code == 200
    result = call_resp.json()["result"]
    assert result["isError"] is False
    parsed = json.loads(result["content"][0]["text"])
    assert parsed["count"] == 12

    # Wildcard platform via MCP is rejected cleanly as isError=True
    bad_call = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "latech_run_device_triage", "arguments": {"platform": "all", "work_order": "WO-MCP-1"}},
        },
    )
    assert bad_call.status_code == 200
    assert bad_call.json()["result"]["isError"] is True
