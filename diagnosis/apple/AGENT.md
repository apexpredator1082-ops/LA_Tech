# LA Tech Subagent Playbook — Apple / iOS Diagnostics

- **Parent Protocol:** `/home/wolf/LA_Tech/AGENT.md`
- **Scope:** Read-only triage for iPhone, iPad, and Apple devices via `libimobiledevice` (`idevice_id`, `ideviceinfo`, `idevicecrashreport`, `idevicediagnostics`).
- **Compliance:** STRICT (Read-Only Default).

## Rapid Intake Workflow
1. Verify `idevice_id` and `ideviceinfo` availability.
2. Enumerate connected UDIDs (`idevice_id -l`) without pairing resets or restore calls.
3. Read device properties (`ideviceinfo`) for model, iOS version, activation state, and passcode lock state.
4. Read battery telemetry (`com.apple.mobile.battery`) and storage usage (`com.apple.disk_usage`).
5. Flag `Trust This Computer` pairing blocks, critical low storage (`>= 90%`), battery health/charge anomalies, or USB disconnect/I/O errors.

## Prohibited in Triage
- Never invoke `idevicerestore`, `futurerestore`, DFU/recovery flashes, or device wipes.
- Never alter pairing records without explicit human approval.
