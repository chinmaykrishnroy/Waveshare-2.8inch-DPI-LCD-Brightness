#!/usr/bin/env bash
set -euo pipefail

/usr/local/bin/brightness --direct 100 2>/dev/null || true
systemctl --user disable --now waveshare-brightness.service 2>/dev/null || true
sudo systemctl disable --now waveshare-brightness-hardware.service 2>/dev/null || true
/usr/local/bin/gpio -g mode 18 out 2>/dev/null || true
systemctl --user unmask org.gnome.SettingsDaemon.Power.service 2>/dev/null || true
systemctl --user start org.gnome.SettingsDaemon.Power.target 2>/dev/null || true
systemctl --user start org.gnome.SettingsDaemon.Power.service 2>/dev/null || true
sudo rm -f /etc/sudoers.d/waveshare-brightness
sudo rm -f /usr/local/bin/waveshare-brightnessd /usr/local/bin/brightness
rm -f "$HOME/.config/systemd/user/waveshare-brightness.service"
systemctl --user daemon-reload 2>/dev/null || true

echo "waveshare-brightness uninstalled; stock GNOME power service restored"
echo "WiringPi was left installed in case other GPIO tools use it."
