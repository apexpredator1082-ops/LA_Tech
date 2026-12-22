# LA Tech Bench Diagnosis — production console image (python:3.13-slim + apt diag tools)
# Read-only diagnostic binaries are installed so the bench can actually probe
# attached devices; all state-mutating tools stay OUT (enforced by safety.py).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Read-only diagnostic tooling (same set the health endpoint probes).
# lsblk/dmesg ship in util-linux + bsdutils' klog package; mount comes via util-linux.
# Deliberately absent: dd, wipefs, mkfs*, fsck*, fdisk/parted, shred — AGENT.md
# zero-destruction mandate; safety.py blocks them even if present.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends \
        adb \
        fastboot \
        libimobiledevice-utils \
        nvme-cli \
        ethtool \
        lm-sensors \
        util-linux \
        usbutils \
        pciutils \
        smartmontools \
        curl \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY diagnosis/requirements.txt /app/diagnosis/requirements.txt
RUN pip install --no-cache-dir -r /app/diagnosis/requirements.txt

COPY AGENT.md /app/AGENT.md
COPY diagnosis /app/diagnosis
COPY ui /app/ui

# Immutable audit logs and reports live on a mounted volume so
# containers stay ephemeral and bench history survives upgrades.
RUN groupadd --system latech \
    && useradd --system --gid latech --create-home latech \
    && mkdir -p /data/logs \
    && chown -R latech:latech /app /data/logs

VOLUME ["/data/logs"]

EXPOSE 9110

USER latech

# Read-only console; uvicorn is the single entrypoint (no shell wrapper needed).
CMD ["python", "-m", "diagnosis.cli", "serve", "--host", "0.0.0.0", "--port", "9110"]
