#!/bin/bash
set -euo pipefail
mkdir -p /opt/interconnect-bandwidth
# The private subnet reaches the AL2023 repository through the S3 gateway endpoint.
dnf install -y iperf3 sysstat python3
base64 -d > /opt/interconnect-bandwidth/sample.py <<'SAMPLE'
${sample_b64}
SAMPLE
cat > /etc/systemd/system/interconnect-iperf.service <<'UNIT'
[Unit]
Description=Private interconnect iperf3 receiver
After=network-online.target
Wants=network-online.target
[Service]
User=nobody
ExecStart=/usr/bin/iperf3 -s -p 5201
Restart=on-failure
NoNewPrivileges=true
PrivateTmp=true
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now interconnect-iperf.service
iperf3 --version > /opt/interconnect-bandwidth/iperf-version.txt
systemctl is-active --quiet interconnect-iperf.service
touch /opt/interconnect-bandwidth/bootstrap-complete
