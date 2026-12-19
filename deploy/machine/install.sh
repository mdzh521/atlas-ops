#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
test -s /etc/atlas-sensor/config && test -s /etc/atlas-sensor/token || { echo 'Configure /etc/atlas-sensor/config and token first'; exit 1; }
install -d -m 755 /opt/atlas-sensor
install -m 644 services/sensor.py /opt/atlas-sensor/sensor.py
install -m 644 deploy/machine/atlas-sensor.service /etc/systemd/system/
chmod 600 /etc/atlas-sensor/config /etc/atlas-sensor/token
systemctl daemon-reload
systemctl enable atlas-sensor.service
systemctl restart atlas-sensor.service
