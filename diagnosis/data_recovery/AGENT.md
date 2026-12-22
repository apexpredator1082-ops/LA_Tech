# LA Tech Subagent Playbook — Data Recovery Pre-Flight & Integrity

- **Parent Protocol:** `/home/wolf/LA_Tech/AGENT.md`
- **Scope:** Read-only pre-flight checklist, clone/image verification, 1.5x destination capacity check, and SHA-256 verification.
- **Compliance:** STRICT (Zero-Destruction Mandate).

## Mandatory Pre-Flight Checklist
1. **Source Preservation:** Verify target is an isolated, verified clone or disk image — never mutate original source media.
2. **Identifier Match:** Confirm target UUID, model, serial, or image SHA-256 matches the pre-flight ticket (`HALT` on mismatch).
3. **1.5x Capacity Rule:** Verify destination free space is `>= 1.5 * source_size` (`HALT` if below threshold).
4. **Hash Verification:** Compute and audit-log SHA-256 checksums before and after copying/moving any recovery image.
5. **Quarantine:** Never expose recovered directories to network shares or automated indexers.

## Immediate Halt Triggers
- Any I/O error, bad sector report, or USB disconnect.
- Target identifier mismatch.
- Destination free space `< 1.5x` source size.
