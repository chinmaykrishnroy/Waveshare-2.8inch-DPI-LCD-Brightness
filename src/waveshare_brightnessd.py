#!/usr/bin/env python3
import json
import os
import signal
import subprocess
import sys
import time

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

BUS_NAME = "org.gnome.SettingsDaemon.Power"
OBJECT_PATH = "/org/gnome/SettingsDaemon/Power"
SCREEN_IFACE = "org.gnome.SettingsDaemon.Power.Screen"
KEYBOARD_IFACE = "org.gnome.SettingsDaemon.Power.Keyboard"
CONTROL_IFACE = "org.waveshare.Brightness"

GPIO = "/usr/local/bin/gpio"
STATE_DIR = os.path.expanduser("~/.local/state/waveshare-brightness")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
PWM_STATE_FILE = os.path.join(STATE_DIR, "current_pwm")
RPI_BACKLIGHT = "/sys/class/backlight/rpi_backlight/brightness"

PWM_MAX = 1023
PWM_FLOOR = max(1, PWM_MAX // 100)
DEFAULT_DELAY_MS = 500
DEBOUNCE_MS = 0
TICK_MS = 10
STEP = 5

INTROSPECTION_XML = f"""
<node>
  <interface name="{SCREEN_IFACE}">
    <method name="StepUp"><arg type="i" direction="out"/><arg type="s" direction="out"/></method>
    <method name="StepDown"><arg type="i" direction="out"/><arg type="s" direction="out"/></method>
    <method name="Cycle"><arg type="i" direction="out"/><arg type="i" direction="out"/></method>
    <property name="Brightness" type="i" access="readwrite"/>
  </interface>
  <interface name="{KEYBOARD_IFACE}">
    <method name="StepUp"><arg type="i" direction="out"/></method>
    <method name="StepDown"><arg type="i" direction="out"/></method>
    <method name="Toggle"><arg type="i" direction="out"/></method>
    <property name="Brightness" type="i" access="readwrite"/>
    <property name="Steps" type="i" access="read"/>
  </interface>
  <interface name="{CONTROL_IFACE}">
    <method name="Set"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="b" direction="in"/><arg type="i" direction="out"/></method>
    <method name="Step"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="b" direction="in"/><arg type="i" direction="out"/></method>
    <method name="Restore"><arg type="i" direction="in"/><arg type="b" direction="in"/><arg type="i" direction="out"/></method>
    <method name="GetState"><arg type="i" direction="out"/><arg type="i" direction="out"/><arg type="i" direction="out"/><arg type="i" direction="out"/></method>
    <method name="SetDelay"><arg type="i" direction="in"/><arg type="i" direction="out"/></method>
    <property name="Target" type="i" access="read"/>
    <property name="Actual" type="i" access="read"/>
    <property name="Pwm" type="i" access="read"/>
    <property name="DelayMs" type="i" access="readwrite"/>
  </interface>
</node>
"""


def clamp(value, low, high, default):
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def clamp_percent(value):
    return clamp(value, 0, 100, 100)


def clamp_delay(value):
    return clamp(value, 0, 10000, DEFAULT_DELAY_MS)


def clamp_pwm(value):
    return clamp(value, PWM_FLOOR, PWM_MAX, PWM_MAX)


def pwm_for_percent(percent):
    percent = clamp_percent(percent)
    return max(PWM_FLOOR, percent * PWM_MAX // 100)


def percent_for_pwm(pwm):
    pwm = clamp_pwm(pwm)
    return round(pwm * 100 / PWM_MAX)


def read_int(path, default):
    try:
        return int(open(path, "r", encoding="utf-8").read().strip())
    except (OSError, ValueError):
        return default


class BrightnessController:
    def __init__(self):
        self.node_info = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML)
        self.connection = None
        self.registration_ids = []
        self.debounce_source = 0
        self.fade_source = 0
        self.fade_start_pwm = PWM_MAX
        self.fade_end_pwm = PWM_MAX
        self.fade_started_at = 0.0
        self.fade_duration_s = 0.0

        self.state = self.load_state()
        self.target = clamp_percent(self.state.get("brightness", 100))
        self.delay_ms = clamp_delay(self.state.get("delay_ms", DEFAULT_DELAY_MS))
        self.current_pwm = clamp_pwm(read_int(PWM_STATE_FILE, pwm_for_percent(self.target)))

        self.setup_pwm()
        self.apply_target(direct=True, save=False)

    @property
    def actual(self):
        return percent_for_pwm(self.current_pwm)

    def load_state(self):
        try:
            return json.load(open(STATE_FILE, "r", encoding="utf-8"))
        except (OSError, ValueError):
            return {"brightness": 100, "delay_ms": DEFAULT_DELAY_MS}

    def save_state(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as fh:
            json.dump({"brightness": self.target, "delay_ms": self.delay_ms}, fh)

    def write_pwm_state(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(PWM_STATE_FILE, "w", encoding="utf-8") as fh:
            fh.write(f"{self.current_pwm}\n")

    def run_gpio(self, *args):
        subprocess.run([GPIO, *map(str, args)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    def setup_pwm(self):
        self.run_gpio("-g", "mode", "18", "pwm")
        self.run_gpio("pwm-ms")
        self.run_gpio("pwmc", "100")
        self.run_gpio("pwmr", "1024")

    def force_panel_on(self):
        try:
            if os.path.exists(RPI_BACKLIGHT):
                try:
                    if open(RPI_BACKLIGHT, "r", encoding="utf-8").read().strip() == "1":
                        return
                except OSError:
                    pass
                subprocess.run(
                    ["sudo", "-n", "tee", RPI_BACKLIGHT],
                    input="1\n",
                    text=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        except Exception:
            pass

    def write_pwm(self, pwm):
        self.current_pwm = clamp_pwm(pwm)
        self.run_gpio("-g", "pwm", "18", self.current_pwm)
        self.write_pwm_state()

    def stop_fade(self):
        if self.fade_source:
            self.apply_fade_position()
            GLib.source_remove(self.fade_source)
            self.fade_source = 0

    def apply_fade_position(self):
        if self.fade_duration_s <= 0:
            progress = 1.0
        else:
            progress = (time.monotonic() - self.fade_started_at) / self.fade_duration_s
        progress = max(0.0, min(1.0, progress))
        value = round(self.fade_start_pwm + (self.fade_end_pwm - self.fade_start_pwm) * progress)
        self.write_pwm(value)
        return progress >= 1.0

    def fade_tick(self):
        if self.apply_fade_position():
            self.write_pwm(self.fade_end_pwm)
            self.fade_source = 0
            self.emit_changed()
            return False
        return True

    def start_fade(self, target_pwm, duration_ms):
        self.force_panel_on()
        self.stop_fade()
        target_pwm = clamp_pwm(target_pwm)
        duration_ms = clamp_delay(duration_ms)
        if duration_ms == 0 or self.current_pwm == target_pwm:
            self.write_pwm(target_pwm)
            self.emit_changed()
            return
        self.fade_start_pwm = self.current_pwm
        self.fade_end_pwm = target_pwm
        self.fade_started_at = time.monotonic()
        self.fade_duration_s = duration_ms / 1000.0
        self.fade_source = GLib.timeout_add(TICK_MS, self.fade_tick)

    def apply_target(self, direct=False, save=True, duration_ms=None):
        if save:
            self.save_state()
        duration = self.delay_ms if duration_ms is None else clamp_delay(duration_ms)
        self.start_fade(pwm_for_percent(self.target), 0 if direct else duration)
        self.emit_changed()

    def schedule_apply(self, direct=False, duration_ms=None):
        if self.debounce_source:
            GLib.source_remove(self.debounce_source)
            self.debounce_source = 0
        if direct:
            self.apply_target(direct=True, duration_ms=0)
            return
        if DEBOUNCE_MS <= 0:
            self.apply_target(direct=False, duration_ms=duration_ms)
            return

        def fire():
            self.debounce_source = 0
            self.apply_target(direct=False, duration_ms=duration_ms)
            return False

        self.debounce_source = GLib.timeout_add(DEBOUNCE_MS, fire)

    def set_brightness(self, value, duration_ms=-1, direct=False, source="control"):
        self.target = clamp_percent(value)
        self.save_state()
        self.emit_changed()
        duration = self.delay_ms if int(duration_ms) < 0 else clamp_delay(duration_ms)
        self.schedule_apply(direct=direct, duration_ms=duration)
        return self.target

    def set_delay(self, delay_ms):
        self.delay_ms = clamp_delay(delay_ms)
        self.save_state()
        self.emit_changed()
        return self.delay_ms

    def props_for_iface(self, iface):
        if iface == SCREEN_IFACE:
            return {"Brightness": GLib.Variant("i", self.target)}
        if iface == KEYBOARD_IFACE:
            return {"Brightness": GLib.Variant("i", -1), "Steps": GLib.Variant("i", 0)}
        if iface == CONTROL_IFACE:
            return {
                "Target": GLib.Variant("i", self.target),
                "Actual": GLib.Variant("i", self.actual),
                "Pwm": GLib.Variant("i", self.current_pwm),
                "DelayMs": GLib.Variant("i", self.delay_ms),
            }
        return {}

    def emit_changed(self):
        if not self.connection:
            return
        for iface in (SCREEN_IFACE, CONTROL_IFACE):
            self.connection.emit_signal(
                None,
                OBJECT_PATH,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                GLib.Variant("(sa{sv}as)", (iface, self.props_for_iface(iface), [])),
            )

    def handle_properties(self, method_name, parameters, invocation):
        if method_name == "Get":
            iface, prop = parameters.unpack()
            props = self.props_for_iface(iface)
            if prop in props:
                invocation.return_value(GLib.Variant("(v)", (props[prop],)))
                return
        elif method_name == "GetAll":
            (iface,) = parameters.unpack()
            invocation.return_value(GLib.Variant("(a{sv})", (self.props_for_iface(iface),)))
            return
        elif method_name == "Set":
            iface, prop, value = parameters.unpack()
            value = value.unpack() if hasattr(value, "unpack") else value
            if iface == SCREEN_IFACE and prop == "Brightness":
                self.set_brightness(value, source="screen")
                invocation.return_value(None)
                return
            if iface == CONTROL_IFACE and prop == "DelayMs":
                self.set_delay(value)
                invocation.return_value(None)
                return
            if iface == KEYBOARD_IFACE and prop == "Brightness":
                invocation.return_value(None)
                return
        invocation.return_dbus_error(BUS_NAME + ".Error", "Unknown property")

    def handle_method_call(self, connection, sender, object_path, interface_name, method_name, parameters, invocation):
        if interface_name == "org.freedesktop.DBus.Properties":
            self.handle_properties(method_name, parameters, invocation)
            return
        if interface_name == SCREEN_IFACE:
            if method_name == "StepUp":
                value = self.set_brightness(self.target + STEP, source="screen")
                invocation.return_value(GLib.Variant("(is)", (value, "")))
            elif method_name == "StepDown":
                value = self.set_brightness(self.target - STEP, source="screen")
                invocation.return_value(GLib.Variant("(is)", (value, "")))
            elif method_name == "Cycle":
                value = self.set_brightness(100 if self.target < 50 else 30, source="screen")
                invocation.return_value(GLib.Variant("(ii)", (value, 100)))
            else:
                invocation.return_dbus_error(BUS_NAME + ".Error", "Unknown method")
            return
        if interface_name == KEYBOARD_IFACE:
            invocation.return_value(GLib.Variant("(i)", (-1,)))
            return
        if interface_name == CONTROL_IFACE:
            if method_name == "Set":
                value, duration, direct = parameters.unpack()
                invocation.return_value(GLib.Variant("(i)", (self.set_brightness(value, duration, direct, "control"),)))
            elif method_name == "Step":
                delta, duration, direct = parameters.unpack()
                invocation.return_value(GLib.Variant("(i)", (self.set_brightness(self.target + delta, duration, direct, "control"),)))
            elif method_name == "Restore":
                duration, direct = parameters.unpack()
                self.state = self.load_state()
                invocation.return_value(GLib.Variant("(i)", (self.set_brightness(self.state.get("brightness", 100), duration, direct, "control"),)))
            elif method_name == "GetState":
                invocation.return_value(GLib.Variant("(iiii)", (self.target, self.actual, self.current_pwm, self.delay_ms)))
            elif method_name == "SetDelay":
                (delay,) = parameters.unpack()
                invocation.return_value(GLib.Variant("(i)", (self.set_delay(delay),)))
            else:
                invocation.return_dbus_error(BUS_NAME + ".Error", "Unknown method")
            return
        invocation.return_dbus_error(BUS_NAME + ".Error", "Unknown interface")

    def handle_get_property(self, connection, sender, object_path, interface_name, prop):
        return self.props_for_iface(interface_name).get(prop)

    def register(self, connection):
        self.connection = connection
        for iface in self.node_info.interfaces:
            self.registration_ids.append(
                connection.register_object(OBJECT_PATH, iface, self.handle_method_call, self.handle_get_property, None)
            )
        self.emit_changed()


def main():
    controller = BrightnessController()
    loop = GLib.MainLoop()

    def on_bus_acquired(connection, name):
        controller.register(connection)

    def on_name_lost(connection, name):
        print(f"Lost {name}", file=sys.stderr)
        loop.quit()

    owner_id = Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.NONE, on_bus_acquired, None, on_name_lost)
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, loop.quit)
    try:
        loop.run()
    finally:
        controller.stop_fade()
        controller.write_pwm(PWM_MAX)
        Gio.bus_unown_name(owner_id)


if __name__ == "__main__":
    main()
