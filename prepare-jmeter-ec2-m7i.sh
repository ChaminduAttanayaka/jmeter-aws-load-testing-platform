#!/usr/bin/env bash
set -Eeuo pipefail

# JMeter EC2 host preparation
# EC2: m7i.4xlarge
# Expected: x86_64, 16 vCPU, 64 GiB RAM

NOFILE=131072

die() { echo "[ERROR] $*" >&2; exit 1; }
section() {
  echo
  echo "============================================================"
  echo "$*"
  echo "============================================================"
}

[ "${EUID}" -eq 0 ] || die "Run with sudo: sudo ./prepare-jmeter-ec2-m7i.sh"

section "Validate m7i Host"
ARCH="$(uname -m)"
CPUS="$(nproc)"
MEM_KB="$(awk '/MemTotal:/ {print $2}' /proc/meminfo)"
MEM_GIB="$(awk -v kb="${MEM_KB}" 'BEGIN {printf "%.1f", kb/1024/1024}')"

echo "Architecture : ${ARCH}"
echo "vCPU         : ${CPUS}"
echo "RAM          : ${MEM_GIB} GiB"

[ "${ARCH}" = "x86_64" ] || die "Expected x86_64 for m7i, found ${ARCH}"
[ "${CPUS}" -ge 16 ] || die "Expected at least 16 vCPU, found ${CPUS}"

section "Install Docker and AWS CLI"
dnf update -y
dnf install -y docker awscli
systemctl enable --now docker

if id ec2-user >/dev/null 2>&1; then
  usermod -aG docker ec2-user
fi

section "Create JMeter Directories"
mkdir -p /opt/jmeter/jobs /var/log/jmeter
chown root:root /opt/jmeter /opt/jmeter/jobs /var/log/jmeter
chmod 755 /opt/jmeter
chmod 750 /opt/jmeter/jobs /var/log/jmeter

section "Configure File Descriptor Limits"
cat >/etc/security/limits.d/99-jmeter.conf <<EOF
* soft nofile ${NOFILE}
* hard nofile ${NOFILE}
root soft nofile ${NOFILE}
root hard nofile ${NOFILE}
EOF

mkdir -p /etc/systemd/system/docker.service.d
cat >/etc/systemd/system/docker.service.d/limits.conf <<EOF
[Service]
LimitNOFILE=${NOFILE}
EOF

systemctl daemon-reload
systemctl restart docker

section "Configure Docker Log Rotation"
mkdir -p /etc/docker
if [ ! -f /etc/docker/daemon.json ]; then
  cat >/etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "100m",
    "max-file": "3"
  }
}
EOF
  systemctl restart docker
else
  echo "Existing /etc/docker/daemon.json detected; not overwriting it."
fi

section "Verify SSM Agent"
if systemctl list-unit-files | grep -q '^amazon-ssm-agent.service'; then
  systemctl enable --now amazon-ssm-agent
  systemctl is-active amazon-ssm-agent
else
  echo "[WARN] amazon-ssm-agent service not found. Verify SSM Agent before Jenkins migration."
fi

section "Verify Software"
docker --version
aws --version

section "Verify Instance Role"
aws sts get-caller-identity || {
  echo "[WARN] Instance-profile credentials unavailable."
  echo "Check IAM instance profile and EC2 metadata configuration."
}

section "Final Runtime Profile"
cat <<'EOF'
EC2:
  m7i.4xlarge
  x86_64
  16 vCPU
  64 GiB RAM

Docker:
  --network host
  --cpus 16
  --memory 60g
  --memory-swap 60g
  --ulimit nofile=131072:131072

JMeter JVM:
  -Xms8g
  -Xmx48g
  -XX:MaxMetaspaceSize=1g
  -XX:+UseG1GC
  -XX:MaxGCPauseMillis=200
  -XX:+UseStringDeduplication
EOF

section "EC2 Preparation Complete"
echo "Next:"
echo "1. Copy run-test.sh -> /opt/jmeter/run-test.sh"
echo "2. Build/push linux/amd64 JMeter image."
echo "3. Pull and manually validate the image on this EC2."
echo "4. Only after validation, switch Jenkins to pipeline.groovy."
echo
echo "If using ec2-user interactively, reconnect once so Docker group membership refreshes."
