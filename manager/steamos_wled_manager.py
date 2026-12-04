#!/usr/bin/env python3
"""Desktop-mode settings application for steamos-wled."""

import configparser
import os
import shutil
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

try:
    import pwd
except ImportError:
    pwd = None

if __package__:
    from .admin_helper import (
        CONFIG_PATH,
        SERVICE_NAME,
        VALID_USB_BAUDS,
        validate_settings,
    )
    from .i18n import (
        LANGUAGE_NAMES,
        get_system_language,
        load_language_preference,
        save_language_preference,
        translate,
    )
else:
    from admin_helper import (
        CONFIG_PATH,
        SERVICE_NAME,
        VALID_USB_BAUDS,
        validate_settings,
    )
    from i18n import (
        LANGUAGE_NAMES,
        get_system_language,
        load_language_preference,
        save_language_preference,
        translate,
    )


ADMIN_HELPER = "/usr/local/libexec/steamos-wled-manager-admin"
LAUNCHER = "/usr/local/bin/steam-steamos-wled"
AUTOSTART_NAME = "steam-steamos-wled.desktop"
DEFAULTS = {
    "output_mode": "wled",
    "wled_host": "",
    "wled_port": "21324",
    "num_leds": "17",
    "usb_serial_device": "/dev/ttyACM0",
    "usb_serial_baud": "115200",
    "usb_serial_protocol": "adalight",
}
OUTPUT_MODE_CODES = ("wled", "usb", "both")


def load_settings(path=CONFIG_PATH, language="zh"):
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_dict({"steamos-wled": DEFAULTS})
    try:
        if Path(path).exists():
            with open(path, encoding="utf-8") as config_file:
                parser.read_file(config_file)
        section = "steamos-wled"
        return {
            "output_mode": parser.get(section, "output_mode").strip().lower(),
            "wled_host": parser.get(section, "wled_host").strip(),
            "wled_port": parser.get(section, "wled_port").strip(),
            "num_leds": parser.get(section, "num_leds").strip(),
            "usb_device": parser.get(section, "usb_serial_device").strip(),
            "usb_baud": parser.get(section, "usb_serial_baud").strip(),
            "usb_protocol": parser.get(section, "usb_serial_protocol").strip().lower(),
        }
    except (OSError, configparser.Error) as exc:
        raise RuntimeError(
            translate(language, "load_error", detail=exc)
        ) from exc


def _is_steamos():
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("ID="):
                return line.partition("=")[2].strip().strip('"') == "steamos"
    except OSError:
        return False
    return False


def _autostart_enabled():
    if pwd is None:
        return False
    try:
        user = pwd.getpwuid(os.getuid())
    except KeyError:
        return False
    path = Path(user.pw_dir) / ".config" / "autostart" / AUTOSTART_NAME
    try:
        content = path.read_text(encoding="utf-8")
        return any(
            line.strip()
            in {
                "Exec=/usr/local/bin/steam-steamos-wled",
                "Exec=/usr/local/bin/steam-steamos-wled -silent",
            }
            for line in content.splitlines()
        )
    except OSError:
        return False


class Manager(tk.Tk):
    def __init__(self):
        super().__init__()
        self.language = get_system_language()
        self._language_preference_error = None
        try:
            self.language = load_language_preference()
        except (OSError, ValueError) as exc:
            self._language_preference_error = exc
        self.minsize(540, 500)
        self.resizable(False, False)
        self._busy = False
        self._config_load_failed = False
        self._build_ui()
        if self._language_preference_error is not None:
            messagebox.showwarning(
                translate(self.language, "language_load_title"),
                translate(
                    self.language,
                    "language_load_warning",
                    detail=self._language_preference_error,
                ),
                parent=self,
            )
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._load_current()
        self._refresh_status()

    def _build_ui(self):
        outer = ttk.Frame(self, padding=18)
        outer.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)

        self._text_widgets = {}
        self.language_var = tk.StringVar(value=LANGUAGE_NAMES[self.language])
        self._add_text_widget(
            "language",
            ttk.Label(outer),
        ).grid(row=0, column=0, sticky="w", pady=(0, 8))
        self.language_combo = ttk.Combobox(
            outer,
            textvariable=self.language_var,
            values=tuple(LANGUAGE_NAMES[language] for language in ("zh", "en")),
            state="readonly",
            width=14,
        )
        self.language_combo.grid(row=0, column=1, sticky="e", pady=(0, 8))
        self.language_combo.bind(
            "<<ComboboxSelected>>",
            self._language_changed,
        )
        self.title_label = ttk.Label(outer, font=("", 16, "bold"))
        self._add_text_widget("header", self.title_label).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, 4)
        )
        self._add_text_widget("intro", ttk.Label(outer)).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(0, 14)
        )

        self.output_mode = tk.StringVar()
        self._output_mode_value = "wled"
        self.wled_host = tk.StringVar()
        self.wled_port = tk.StringVar()
        self.num_leds = tk.StringVar()
        self.usb_device = tk.StringVar()
        self.usb_baud = tk.StringVar()
        self.usb_protocol = tk.StringVar()

        row = 3
        self.output_mode_combo = self._combo(
            outer,
            row,
            "output_mode",
            self.output_mode,
            (),
        )
        self.output_mode_combo.bind(
            "<<ComboboxSelected>>",
            self._output_mode_changed,
        )
        row += 1
        self._entry(outer, row, "wled_host", self.wled_host)
        row += 1
        self._entry(outer, row, "wled_port", self.wled_port)
        row += 1
        self._entry(outer, row, "num_leds", self.num_leds)
        row += 1
        self._entry(outer, row, "usb_device", self.usb_device)
        row += 1
        self._combo(
            outer,
            row,
            "usb_baud",
            self.usb_baud,
            tuple(str(value) for value in sorted(VALID_USB_BAUDS)),
        )
        row += 1
        self._combo(
            outer,
            row,
            "usb_protocol",
            self.usb_protocol,
            ("adalight", "json"),
        )
        row += 1

        self.autostart = tk.BooleanVar(value=False)
        if not _is_steamos() and Path(LAUNCHER).is_file():
            self.autostart_checkbutton = ttk.Checkbutton(
                outer,
                variable=self.autostart,
            )
            self._add_text_widget("autostart", self.autostart_checkbutton).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(8, 4)
            )
            row += 1
            self.has_autostart = True
        else:
            self.has_autostart = False

        self._status_key = "status_checking"
        self._status_values = {}
        self.status = tk.StringVar()
        ttk.Label(outer, textvariable=self.status).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(8, 12)
        )
        row += 1

        buttons = ttk.Frame(outer)
        buttons.grid(row=row, column=0, columnspan=2, sticky="ew")
        buttons.columnconfigure(0, weight=1)
        self.save_button = ttk.Button(buttons, command=self._apply)
        self._add_text_widget("save_apply", self.save_button)
        self.save_button.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.uninstall_button = ttk.Button(buttons, command=self._uninstall)
        self._add_text_widget("uninstall", self.uninstall_button)
        self.uninstall_button.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self._apply_language()

    def _add_text_widget(self, key, widget):
        self._text_widgets[key] = widget
        return widget

    def _entry(self, parent, row, label, variable):
        self._add_text_widget(label, ttk.Label(parent)).grid(
            row=row, column=0, sticky="w", pady=4
        )
        ttk.Entry(parent, textvariable=variable, width=34).grid(
            row=row, column=1, sticky="ew", pady=4
        )

    def _combo(self, parent, row, label, variable, values):
        self._add_text_widget(label, ttk.Label(parent)).grid(
            row=row, column=0, sticky="w", pady=4
        )
        combo = ttk.Combobox(
            parent,
            textvariable=variable,
            values=values,
            state="readonly",
            width=31,
        )
        combo.grid(row=row, column=1, sticky="ew", pady=4)
        return combo

    def _apply_language(self):
        self.title(translate(self.language, "title"))
        for key, widget in self._text_widgets.items():
            widget.configure(text=translate(self.language, key))
        self.language_var.set(LANGUAGE_NAMES[self.language])
        self.output_mode_combo.configure(
            values=tuple(
                translate(self.language, f"mode_{code}")
                for code in OUTPUT_MODE_CODES
            )
        )
        self.output_mode.set(self._output_mode_label(self._output_mode_value))
        self._render_status()

    def _output_mode_label(self, code):
        if code not in OUTPUT_MODE_CODES:
            return code
        return translate(self.language, f"mode_{code}")

    def _output_mode_changed(self, _event=None):
        for code in OUTPUT_MODE_CODES:
            if self.output_mode.get() == self._output_mode_label(code):
                self._output_mode_value = code
                return

    def _language_changed(self, _event=None):
        selected = self.language_var.get()
        language = next(
            code for code, name in LANGUAGE_NAMES.items() if name == selected
        )
        if language == self.language:
            return
        self.language = language
        self._apply_language()
        try:
            save_language_preference(language)
        except (OSError, ValueError) as exc:
            messagebox.showwarning(
                translate(language, "language_save_title"),
                translate(
                    language,
                    "language_save_warning",
                    detail=exc,
                ),
                parent=self,
            )

    def _render_status(self):
        self.status.set(
            translate(
                self.language,
                self._status_key,
                **self._status_values,
            )
        )

    def _load_current(self):
        try:
            settings = load_settings(language=self.language)
        except RuntimeError as exc:
            self._config_load_failed = True
            messagebox.showerror(
                translate(self.language, "load_error_title"),
                str(exc),
                parent=self,
            )
            settings = dict(DEFAULTS)
            settings.update(
                {
                    "usb_device": DEFAULTS["usb_serial_device"],
                    "usb_baud": DEFAULTS["usb_serial_baud"],
                    "usb_protocol": DEFAULTS["usb_serial_protocol"],
                }
            )
        self._output_mode_value = settings["output_mode"]
        self.output_mode.set(
            self._output_mode_label(self._output_mode_value)
        )
        self.wled_host.set(settings["wled_host"])
        self.wled_port.set(settings["wled_port"])
        self.num_leds.set(settings["num_leds"])
        self.usb_device.set(settings["usb_device"])
        self.usb_baud.set(settings["usb_baud"])
        self.usb_protocol.set(settings["usb_protocol"])
        if self._config_load_failed:
            self.save_button.configure(state="disabled")
        if self.has_autostart:
            self.autostart.set(_autostart_enabled())

    def _refresh_status(self):
        try:
            result = subprocess.run(
                ["systemctl", "is-active", SERVICE_NAME],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self._status_key = "status_query_failed"
            self._status_values = {"detail": exc}
            self._render_status()
            return
        state = result.stdout.strip() or translate(self.language, "status_unknown")
        self._status_key = "status"
        self._status_values = {"state": state}
        self._render_status()

    def _settings(self):
        return {
            "output_mode": self._output_mode_value,
            "wled_host": self.wled_host.get(),
            "wled_port": self.wled_port.get(),
            "num_leds": self.num_leds.get(),
            "usb_device": self.usb_device.get(),
            "usb_baud": self.usb_baud.get(),
            "usb_protocol": self.usb_protocol.get(),
        }

    def _admin_command(self, args):
        if not shutil.which("pkexec"):
            raise RuntimeError(translate(self.language, "missing_pkexec"))
        if not Path(ADMIN_HELPER).is_file():
            raise RuntimeError(
                translate(self.language, "missing_helper")
            )
        return subprocess.run(
            ["pkexec", ADMIN_HELPER, *args],
            check=False,
            capture_output=True,
            text=True,
        )

    def _set_busy(self, busy):
        self._busy = busy
        self.save_button.configure(
            state="disabled" if busy or self._config_load_failed else "normal"
        )
        self.uninstall_button.configure(state="disabled" if busy else "normal")
        self.language_combo.configure(
            state="disabled" if busy else "readonly"
        )

    def _close(self):
        if not self._busy:
            self.destroy()

    def _run_async(self, args, success_message, on_success=None):
        self._set_busy(True)

        def worker():
            try:
                result = self._admin_command(args)
                if result.returncode:
                    detail = (result.stderr or result.stdout or "").strip()
                    if not detail:
                        detail = translate(
                            self.language,
                            "operation_failed_fallback",
                            returncode=result.returncode,
                        )
                    self.after(0, self._operation_failed, detail)
                else:
                    self.after(0, self._operation_succeeded, success_message, on_success)
            except (OSError, RuntimeError) as exc:
                self.after(0, self._operation_failed, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _operation_failed(self, detail):
        self._set_busy(False)
        messagebox.showerror(
            translate(self.language, "operation_failed_title"),
            detail,
            parent=self,
        )
        self._refresh_status()

    def _operation_succeeded(self, message, callback):
        self._set_busy(False)
        if message:
            messagebox.showinfo(
                translate(self.language, "success_title"),
                message,
                parent=self,
            )
        if callback is not None:
            callback()
        else:
            self._refresh_status()

    def _apply(self):
        raw = self._settings()
        try:
            validate_settings(raw, language=self.language)
        except (KeyError, ValueError) as exc:
            messagebox.showerror(
                translate(self.language, "validation_error_title"),
                str(exc),
                parent=self,
            )
            return

        args = [
            "apply",
            "--language",
            self.language,
            "--output-mode",
            raw["output_mode"],
            "--wled-host",
            raw["wled_host"],
            "--wled-port",
            raw["wled_port"],
            "--num-leds",
            raw["num_leds"],
            "--usb-device",
            raw["usb_device"],
            "--usb-baud",
            raw["usb_baud"],
            "--usb-protocol",
            raw["usb_protocol"],
        ]
        if self.has_autostart:
            args.extend(
                ["--steam-autostart", "on" if self.autostart.get() else "off"]
            )
        self._run_async(args, translate(self.language, "apply_success"))

    def _uninstall(self):
        confirmed = messagebox.askyesno(
            translate(self.language, "uninstall_confirm_title"),
            translate(self.language, "uninstall_confirm"),
            icon="warning",
            parent=self,
        )
        if not confirmed:
            return
        self._run_async(
            ["uninstall", "--language", self.language],
            translate(self.language, "uninstall_success"),
            on_success=self.destroy,
        )


if __name__ == "__main__":
    Manager().mainloop()
