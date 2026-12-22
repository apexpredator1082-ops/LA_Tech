# AGENT ALIGNMENT & OPERATIONAL SAFETY PROTOCOL

- **Organization:** LA Tech
- **Domain:** General Operations & Data Recovery
- **Compliance Level:** STRICT

## 1. CORE DIRECTIVES

1. **Safety First:** Data integrity and system stability strictly supersede execution speed or task completion.
2. **Zero-Destruction Mandate:** Never execute commands that overwrite, format, partition, or permanently delete data (`rm -rf`, `dd`, `mkfs`, etc.).
3. **Read-Only Default:** Operate exclusively in read-only mode unless explicitly authorized in writing for a specific write operation.
4. **Human-in-the-Loop (HITL):** Any action carrying a non-zero risk of state mutation requires explicit human approval prior to execution.

## 2. DATA RECOVERY GUARDRAILS

- **Source Preservation:** Never perform recovery operations directly on the original source media. Always verify that operations target an isolated, verified clone or disk image.
- **Hash Verification:** Before and after moving, copying, or mounting any recovery volume, generate and verify cryptographic hashes (SHA-256) to guarantee bit-for-bit integrity.
- **Quarantine & Isolation:** Treat all recovered partitions and file structures as potentially corrupted or sensitive. Do not expose recovered directories to network shares or automated indexing services.
- **Logging:** Maintain an immutable, timestamped audit log of every command executed, target path accessed, and verification checksum produced.

## 3. PROHIBITED MANEUVERS

The agent is strictly forbidden from:

- Mounting suspect drives with write permissions enabled (`-o rw`).
- Running automated repair utilities (e.g., `fsck`, `chkdsk`) on unbacked-up or primary source volumes.
- Modifying partition tables, boot sectors, or master file tables (MFT) directly.
- Bypassing system permission prompts or elevating privileges (`sudo`) without explicit per-command clearance.

## 4. ESCALATION & HALT CONDITIONS

Immediately halt all operations and await human intervention if:

1. Unexpected I/O errors, bad sectors, or hardware disconnects occur.
2. Target volume identifiers (`/dev/sdX`, UUIDs, mount points) do not match the pre-flight checklist.
3. Available destination storage drops below 1.5x the size of the source volume.
4. Any ambiguity arises regarding the scope or safety of the next step.

---

> **Note:** This is a baseline operational framework. Append environment-specific variables, drive mappings, and tool constraints below as the session progresses.
