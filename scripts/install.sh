#!/usr/bin/env bash
set -euo pipefail

if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    echo "Run this installer as the desktop user, not with sudo." >&2
    exit 1
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WIRINGPI_DIR="${WIRINGPI_DIR:-$HOME/WiringPi}"
INSTALL_USER="$(id -un)"
INSTALL_UID="$(id -u)"

case "$INSTALL_USER" in
    ""|*[!A-Za-z0-9_.-]*)
        echo "Unsupported username for sudoers rule: $INSTALL_USER" >&2
        exit 1
        ;;
esac

echo "Installing with sudo where system files need it..."

echo "Installing build/runtime dependencies..."
sudo apt-get update
sudo apt-get install -y git build-essential python3-gi libglib2.0-bin dbus-user-session

echo "Installing maintained WiringPi..."
if [ -d "$WIRINGPI_DIR/.git" ]; then
    git -C "$WIRINGPI_DIR" pull --ff-only
else
    rm -rf "$WIRINGPI_DIR"
    git clone https://github.com/WiringPi/WiringPi.git "$WIRINGPI_DIR"
fi
(cd "$WIRINGPI_DIR" && ./build)

if ! /usr/local/bin/gpio -v | grep -q "gpio version: 3"; then
    echo "WiringPi did not install the maintained gpio 3.x binary at /usr/local/bin/gpio." >&2
    exit 1
fi

echo "Installing Waveshare brightness bridge..."
sudo install -m 0755 "$ROOT/src/waveshare_brightnessd.py" /usr/local/bin/waveshare-brightnessd
sudo install -m 0755 "$ROOT/src/brightness" /usr/local/bin/brightness

mkdir -p "$HOME/.config/systemd/user"
install -m 0644 "$ROOT/systemd-user/waveshare-brightness.service" "$HOME/.config/systemd/user/waveshare-brightness.service"

SUDOERS_TMP="$(mktemp)"
trap 'rm -f "$SUDOERS_TMP"' EXIT
printf '%s ALL=(root) NOPASSWD: /usr/bin/tee\n' "$INSTALL_USER" >"$SUDOERS_TMP"
/usr/sbin/visudo -cf "$SUDOERS_TMP"
sudo install -m 0440 "$SUDOERS_TMP" /etc/sudoers.d/waveshare-brightness

sudo -n loginctl enable-linger "$INSTALL_USER" 2>/dev/null || true
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$INSTALL_UID}"

echo "Disabling older experimental brightness services if present..."
sudo systemctl disable --now mu-brightness-pwm.service 2>/dev/null || true
sudo systemctl disable --now waveshare-brightness-hardware.service 2>/dev/null || true
systemctl --user disable --now mu-brightness-controller.service 2>/dev/null || true
systemctl --user disable --now mu-brightness-bridge.service 2>/dev/null || true
systemctl --user disable --now mu-gnome-power-bridge.service 2>/dev/null || true

echo "Replacing GNOME's binary backlight service with the smooth bridge..."
systemctl --user stop org.gnome.SettingsDaemon.Power.target 2>/dev/null || true
systemctl --user stop org.gnome.SettingsDaemon.Power.service 2>/dev/null || true
systemctl --user mask org.gnome.SettingsDaemon.Power.service 2>/dev/null || true

echo "Disabling automatic screen blanking/sleep..."
gsettings set org.gnome.desktop.session idle-delay 0 2>/dev/null || true
gsettings set org.gnome.desktop.screensaver lock-enabled false 2>/dev/null || true
gsettings set org.gnome.desktop.screensaver idle-activation-enabled false 2>/dev/null || true
gsettings set org.gnome.settings-daemon.plugins.power idle-dim false 2>/dev/null || true
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' 2>/dev/null || true
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-battery-type 'nothing' 2>/dev/null || true
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-timeout 0 2>/dev/null || true
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-battery-timeout 0 2>/dev/null || true

systemctl --user daemon-reload
systemctl --user enable waveshare-brightness.service
systemctl --user restart waveshare-brightness.service

echo "Setting panel to full brightness for the first run..."
SET_FULL=0
for _ in $(seq 1 75); do
    if /usr/local/bin/brightness --block --direct 100 >/dev/null 2>&1 \
        && [ "$(/usr/local/bin/brightness get 2>/dev/null || true)" = "100" ]; then
        SET_FULL=1
        break
    fi
    sleep 0.2
done
if [ "$SET_FULL" -ne 1 ]; then
    echo "Warning: installed, but the brightness service was not ready for the final full-brightness command." >&2
fi
sleep 1
if [ "$(/usr/local/bin/brightness get 2>/dev/null || true)" != "100" ]; then
    /usr/local/bin/brightness --block --direct 100 >/dev/null 2>&1 || true
fi

echo
/usr/local/bin/gpio -v | head -12
echo
systemctl --user status waveshare-brightness.service --no-pager
echo
echo "Installed. Try: brightness 30 ; brightness 100"
