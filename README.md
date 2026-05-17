# Waveshare DPI Smooth Brightness

Userspace brightness bridge for the Waveshare 2.8 inch 480x640 DPI capacitive LCD on Raspberry Pi.

It does not change `config.txt`, overlays, cmdline, or kernel backlight setup. It replaces GNOME's brightness D-Bus service in the user session and drives GPIO18 PWM with the Waveshare-documented WiringPi `gpio` commands.

## Behavior

- Ubuntu brightness slider controls the panel through GPIO18 PWM.
- `brightness 0` maps to the same PWM as `brightness 1`, so the backlight stays on.
- `brightness 100` maps to PWM `1023`.
- Slider updates start moving immediately, while the user service fades smoothly over the default `500ms`.
- Small slider movements while touching/holding reuse the current fade position instead of reinitializing PWM.
- Last brightness is restored when the user session starts.
- If no saved brightness exists, it starts at full brightness.
- GNOME idle blanking/sleep settings are disabled by the installer.

## Install

Run the installer as the desktop user:

```bash
git clone https://github.com/chinmaykrishnroy/Waveshare-2.8inch-DPI-LCD-Brightness.git
cd waveshare-brightness
bash scripts/install.sh
```

The installer:

- Installs `git`, build tools, `python3-gi`, `gsettings`, and D-Bus user-session support.
- Clones or updates the maintained WiringPi repository in `~/WiringPi`.
- Builds and installs WiringPi, then verifies `/usr/local/bin/gpio` is the maintained 3.x binary.
- Installs `brightness` and `waveshare-brightnessd` to `/usr/local/bin`.
- Installs and starts the user service.
- Masks GNOME's stock power D-Bus service so the Ubuntu brightness slider talks to this bridge.
- Disables GNOME idle blanking/sleep settings.

The installer adds a narrow sudoers rule so the user service can run only:

- `/usr/bin/tee`

That rule is only used to keep `/sys/class/backlight/rpi_backlight/brightness` switched on when the binary kernel backlight device exists.

## Terminal Command

```bash
brightness 50
brightness 0
brightness up
brightness down
brightness --delay 1000 80
brightness --direct 100
brightness get
brightness get-pwm
brightness set-delay 500
```

## Uninstall

```bash
cd waveshare-brightness
bash scripts/uninstall.sh
```

The uninstaller restores GNOME's stock power service and removes the bridge binaries and sudoers rule. It leaves WiringPi installed because other Raspberry Pi GPIO tools may depend on it.

## Notes

This project intentionally avoids the kernel `pwm-backlight` overlay because some Ubuntu/Raspberry Pi overlay combinations expose only binary `rpi_backlight` or can leave the DPI panel dark. It uses the documented userspace sequence:

```bash
gpio -g mode 18 pwm
gpio pwm-ms
gpio pwmc 100
gpio pwmr 1024
gpio -g pwm 18 <10-1023>
```

`gpio pwm-ms` is intentional. It uses mark-space PWM instead of balanced PWM, which is steadier at low brightness on this panel.

If the screen flickers at low brightness, confirm:

```bash
gpio -v
brightness get-pwm
```

`gpio -v` should report WiringPi `3.x`. At the bottom of the slider, `brightness get-pwm` should reach the same value as `brightness 1`.
#
