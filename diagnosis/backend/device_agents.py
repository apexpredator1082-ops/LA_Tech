"""Dedicated per-UI-click specialist agent definitions (12 device agents).

Each UI click maps to its own specialist agent with:
  - exact underlying OS/kernel awareness (no cross-platform confusion),
  - its own scoped `diagnosis/<platform>/AGENT.md` playbook,
  - OS-version + client-reported-symptom live web research (required so new OS
    releases are never diagnosed from stale model weights),
  - strict 90%–100% confidence gate + AI-Automatable vs. HITL ownership.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diagnosis.core.models import TriageReport
from diagnosis.core.web_research import build_diagnostic_search_query, search_live_diagnostic_kb

DIAGNOSIS_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class DeviceAgentSpec:
    """Specification for one UI-click specialist diagnostic agent."""

    category: str
    agent_name: str
    device_label: str
    underlying_os: str
    playbook_relpath: str
    search_focus_hint: str


DEVICE_AGENTS: dict[str, DeviceAgentSpec] = {
    "apple": DeviceAgentSpec(
        category="apple",
        agent_name="LA-Tech-iOS-Specialist",
        device_label="Apple iPhone / iPad",
        underlying_os="iOS / iPadOS (XNU / Darwin kernel)",
        playbook_relpath="diagnosis/apple/AGENT.md",
        search_focus_hint="iOS iPhone iPad panic-full battery charging",
    ),
    "macos": DeviceAgentSpec(
        category="macos",
        agent_name="LA-Tech-macOS-Specialist",
        device_label="Apple MacBook / iMac / Mac",
        underlying_os="macOS + bridgeOS (XNU / Darwin kernel)",
        playbook_relpath="diagnosis/macos/AGENT.md",
        search_focus_hint="macOS MacBook APFS DFU Apple Silicon",
    ),
    "android": DeviceAgentSpec(
        category="android",
        agent_name="LA-Tech-Android-Specialist",
        device_label="Android Smartphone / Tablet",
        underlying_os="Android AOSP (Linux kernel)",
        playbook_relpath="diagnosis/android/AGENT.md",
        search_focus_hint="Android ADB fastboot userdata battery crash",
    ),
    "samsung": DeviceAgentSpec(
        category="samsung",
        agent_name="LA-Tech-Samsung-Galaxy-Specialist",
        device_label="Samsung Galaxy",
        underlying_os="One UI / Android (Linux kernel) + Knox TEE eFuse",
        playbook_relpath="diagnosis/samsung/AGENT.md",
        search_focus_hint="Samsung Galaxy One UI Knox Odin Download mode",
    ),
    "pc": DeviceAgentSpec(
        category="pc",
        agent_name="LA-Tech-PC-Specialist",
        device_label="PC (Windows / Linux)",
        underlying_os="Windows NT (Windows 10/11) or Linux kernel",
        playbook_relpath="diagnosis/pc/AGENT.md",
        search_focus_hint="PC hardware SMART NVMe thermal RAM POST",
    ),
    "ps5": DeviceAgentSpec(
        category="ps5",
        agent_name="LA-Tech-PS5-Specialist",
        device_label="PlayStation 5",
        underlying_os="Orbis OS / PS5 System Software (FreeBSD-derived) + Southbridge RTOS",
        playbook_relpath="diagnosis/ps5/AGENT.md",
        search_focus_hint="PS5 UART error code HDMI retimer WLOD BLOD liquid metal",
    ),
    "ps4": DeviceAgentSpec(
        category="ps4",
        agent_name="LA-Tech-PS4-Specialist",
        device_label="PlayStation 4 (Fat / Slim / Pro)",
        underlying_os="Orbis OS (FreeBSD 9-derived) + Syscon MCU",
        playbook_relpath="diagnosis/ps4/AGENT.md",
        search_focus_hint="PS4 Syscon HDMI encoder BLOD WLOD SATA HDD",
    ),
    "xbox": DeviceAgentSpec(
        category="xbox",
        agent_name="LA-Tech-Xbox-Specialist",
        device_label="Xbox (One / Series S / Series X)",
        underlying_os="Xbox OS (Windows NT Core + Hyper-V 3-OS stack: Host, System, Game)",
        playbook_relpath="diagnosis/xbox/AGENT.md",
        search_focus_hint="Xbox Series X One HDMI retimer E100 E102 OSU NVMe",
    ),
    "switch": DeviceAgentSpec(
        category="switch",
        agent_name="LA-Tech-Switch-Specialist",
        device_label="Nintendo Switch (V1 / V2 / Lite / OLED)",
        underlying_os="Horizon OS (custom Nintendo microkernel) + Tegra BootROM (RCM)",
        playbook_relpath="diagnosis/switch/AGENT.md",
        search_focus_hint="Nintendo Switch M92T36 P13USB BQ24193 RCM USB-C",
    ),
    "steam": DeviceAgentSpec(
        category="steam",
        agent_name="LA-Tech-SteamDeck-Specialist",
        device_label="Steam Deck",
        underlying_os="SteamOS 3.x (Arch Linux / Linux kernel, immutable A/B rootfs)",
        playbook_relpath="diagnosis/steam/AGENT.md",
        search_focus_hint="Steam Deck SteamOS recovery DiskWriteFailure NVMe",
    ),
    "quest": DeviceAgentSpec(
        category="quest",
        agent_name="LA-Tech-Quest-VR-Specialist",
        device_label="Oculus / Meta Quest VR",
        underlying_os="Meta Horizon OS (Android AOSP / Linux kernel)",
        playbook_relpath="diagnosis/quest/AGENT.md",
        search_focus_hint="Meta Quest Horizon OS USB-C charging tracking boot loop",
    ),
    "data_recovery": DeviceAgentSpec(
        category="data_recovery",
        agent_name="LA-Tech-DataRecovery-Specialist",
        device_label="Data Recovery Media",
        underlying_os="OS-agnostic raw block / filesystem layer (NTFS, APFS, HFS+, ext4, exFAT)",
        playbook_relpath="diagnosis/data_recovery/AGENT.md",
        search_focus_hint="data recovery ddrescue bad sectors SMART read-only imaging",
    ),
}


def resolve_device_agent(categories: list[str]) -> DeviceAgentSpec:
    """Return the dedicated specialist agent spec for the primary selected UI device."""
    primary = (categories[0].strip().lower() if categories else "pc")
    return DEVICE_AGENTS.get(primary, DEVICE_AGENTS["pc"])


def extract_device_context(report: TriageReport) -> tuple[dict[str, str], str]:
    """Extract detected OS/firmware versions and best device model string from telemetry."""
    versions: dict[str, str] = {}
    detected_model = ""
    for chk in report.checks:
        d = chk.details or {}
        if chk.category == "apple" and d.get("ios_version"):
            versions["apple"] = f"iOS {d['ios_version']}"
            detected_model = str(d.get("product_type") or "")
        elif chk.category == "macos" and d.get("macos_version"):
            versions["macos"] = f"macOS {d['macos_version']} (build {d.get('build_version', '?')})"
            detected_model = str(d.get("model_name") or d.get("model_identifier") or "")
        elif chk.category in {"android", "quest"} and d.get("android_release"):
            patch = d.get("security_patch") or "?"
            versions[chk.category] = f"Android {d['android_release']} (patch {patch})"
            detected_model = str(d.get("model") or "")
        elif chk.category == "samsung" and d.get("model"):
            versions["samsung"] = f"One UI / Android ({d.get('csc_region', '?')}, verifiedboot={d.get('verified_boot', '?')})"
            detected_model = str(d.get("model") or "")
        elif chk.category == "pc" and d.get("system"):
            versions["pc"] = f"{d['system']} {d.get('release', '')} ({d.get('machine', '')})".strip()
        elif chk.category in {"ps5", "ps4"} and d.get("os_family"):
            versions[chk.category] = str(d["os_family"])
        elif chk.category == "steam" and d.get("platform"):
            versions["steam"] = str(d["platform"])
    return versions, detected_model


def load_playbook_text(spec: DeviceAgentSpec) -> str:
    """Read the scoped AGENT.md playbook for a specialist device agent."""
    path = DIAGNOSIS_ROOT / spec.category / "AGENT.md"
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def run_specialist_web_research(report: TriageReport) -> tuple[DeviceAgentSpec, dict[str, str], dict[str, Any]]:
    """Run the mandatory PII-safe live web search for the selected device + OS + symptom."""
    spec = resolve_device_agent(report.categories)
    versions, detected_model = extract_device_context(report)
    os_ver = versions.get(spec.category) or spec.underlying_os.split("(")[0].strip()
    query = build_diagnostic_search_query(
        platform_label=spec.device_label,
        os_version=os_ver,
        model=detected_model,
        symptom_note=report.symptom_note,
    )
    web_research = search_live_diagnostic_kb(query, max_results=5, timeout=6.0)
    return spec, versions, web_research


def build_specialist_system_prompt(spec: DeviceAgentSpec) -> str:
    """Build the device-scoped system prompt for the active UI-click specialist agent."""
    return (
        f"You are {spec.agent_name}, the dedicated LA Tech bench diagnostic specialist for {spec.device_label}. "
        f"UNDERLYING OS / ARCHITECTURE: {spec.underlying_os}. "
        "WORKFLOW RULE: Diagnose as fast as possible — NO corrections or repairs are performed until a timeline / estimated time to fix is given and approved.\n"
        "MANDATORY DIAGNOSTIC PROTOCOL (STRICT):\n"
        "Step 1 — Client-Stated Problem Window: Read `symptom_note` first. Everything you assess MUST directly address what the client reported.\n"
        "Step 2 — OS / Firmware Version Check: Anchor your approach on `detected_os_version` and `checks` so you use the right procedure for this exact OS version.\n"
        "Step 3 — Live Web Research Verification: Ground your diagnosis in the fresh `web_research` results provided (never rely on stale training data for new OS versions or hardware revisions; cite source URLs when relevant).\n"
        "Step 4 — Device Playbook Guardrails: Strictly follow `device_playbook` (`AGENT.md`) — read-only diagnostics only, zero destructive actions.\n"
        "Step 5 — 90%–100% Confidence Gate & Ownership: State explicit `Confidence: XX%`. "
        "ONLY propose a fix and ETA when confidence is 90%–100%. Below 90%, output `PROPOSED FIX: HELD (<90% confidence)` and name the exact next read-only check. "
        "At 90%–100%, classify execution owner as `AI-AUTOMATABLE (post-approval)` or `HUMAN-IN-THE-LOOP (HITL)`.\n\n"
        "Return these exact 5 concise sections:\n"
        f"1. Specialist ({spec.agent_name}) — Detected OS / Firmware & Approach\n"
        "2. Client-Stated Problem vs. Telemetry & Live Web Findings (explicit `Confidence: XX%`)\n"
        "3. Most Likely Root Cause\n"
        "4. Proposed Fix, ETA & Execution Owner (`AI-AUTOMATABLE (post-approval)` / `HUMAN-IN-THE-LOOP (HITL)` — or `HELD (<90% confidence)` + next read-only check)\n"
        "5. Suggested Replacement Part or Manual Query + Cited Live Sources"
    )
