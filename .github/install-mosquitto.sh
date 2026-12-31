#!/usr/bin/env bash
# Installs the broker for test_mqtt_broker.py on a runner of the CI.
set -euo pipefail

sudo apt-get update
sudo apt-get install -y --no-install-recommends mosquitto

# Ubuntu 26.04 confines Mosquitto to /etc/mosquitto. The tests keep its
# files in pytest's temporary folder, so that folder is allowed as well.
profile=/etc/apparmor.d/mosquitto
if [ -f "$profile" ]; then
  echo 'owner /tmp/pytest-of-*/** rwk,' | sudo tee -a /etc/apparmor.d/local/mosquitto
  sudo apparmor_parser -r "$profile"
fi
