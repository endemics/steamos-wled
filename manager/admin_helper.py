#!/usr/bin/env python3
"""Privileged operations for the unprivileged Tk configuration manager."""

import argparse
import configparser
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import pwd
except ImportError:
    pwd = None

if __package__:
    from .i18n import LANGUAGES, get_system_language, translate
elif Path(__file__).with_name("steamos_wled_manager_i18n.py").is_file():
    from steamos_wled_manager_i18n import LANGUAGES, get_system_language, translate
else:
    from i18n import LANGUAGES, get_system_language, translate


CONFIG_PATH = Path("/etc/steamos-wled.conf")
SERVICE_NAME = "steamos-wled.service"
UNINSTALL_PATH = Path("/opt/steamos-wled/uninstall.sh")
AUTOSTART_NAME = "steam-steamos-wled.desktop"
VALID_OUTPUT_MODES = {"wled", "usb", "both"}
VALID_USB_BAUDS = {9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600}
VALID_USB_PROTOCOLS = {"adalight", "json"}


def validate_settings(settings, language="zh"):
    """Validate settings received over argv before writing privileged files."""
    mode = str(settings["output_mode"]).strip().lower()
    host = str(settings["wled_host"]).strip()
    device = str(settings["usb_device"]).strip()
    protocol = str(settings["usb_protocol"]).strip().lower()

    if mode not in VALID_OUTPUT_MODES:
        raise ValueError(translate(language, "output_mode_invalid"))
    if mode != "usb" and not host:
        raise ValueError(translate(language, "wled_host_required"))
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in host):
        raise ValueError(translate(language, "wled_host_invalid"))
    if any(ord(char) < 32 or ord(char) == 127 for char in device):
        raise ValueError(translate(language, "usb_device_invalid"))
    if not device.startswith("/"):
        raise ValueError(translate(language, "usb_device_absolute"))
    try:
        port = int(settings["wled_port"])
        led_count = int(settings["num_leds"])
        baud = int(settings["usb_baud"])
    except (TypeError, ValueError) as exc:
        raise ValueError(
            translate(language, "numeric_settings_invalid")
        ) from exc
    if not 1 <= port <= 65535:
        raise ValueError(translate(language, "wled_port_range"))
    if not 1 <= led_count <= 256:
        raise ValueError(translate(language, "led_count_range"))
    if baud not in VALID_USB_BAUDS:
        raise ValueError(translate(language, "usb_baud_invalid"))
    if protocol not in VALID_USB_PROTOCOLS:
        raise ValueError(translate(language, "usb_protocol_invalid"))

    return {
        "output_mode": mode,
        "wled_host": host,
        "wled_port": port,
        "num_leds": led_count,
        "usb_device": device,
        "usb_baud": baud,
        "usb_protocol": protocol,
    }


def atomic_write(path, data, mode=0o644, owner=None):
    """Atomically replace a file and optionally set its ownership."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_name, mode)
        if owner is not None:
            os.chown(temp_name, owner[0], owner[1])
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def _is_steamos():
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("ID="):
                return line.partition("=")[2].strip().strip('"') == "steamos"
    except OSError:
        return False
    return False


def _run_readonly_command(action, language="zh"):
    try:
        result = subprocess.run(
            ["steamos-readonly", action],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(
            translate(
                language,
                "readonly_command_error",
                action=action,
                detail=exc,
            )
        ) from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(
            detail
            or translate(
                language,
                "readonly_command_failed",
                action=action,
            )
        )
    return result


def _temporarily_make_writable(language="zh"):
    if not _is_steamos() or not shutil.which("steamos-readonly"):
        return False
    status = _run_readonly_command("status", language)
    state = f"{status.stdout}\n{status.stderr}".lower()
    if "enabled" not in state:
        if "disabled" in state:
            return False
        raise RuntimeError(translate(language, "readonly_status_unknown"))
    _run_readonly_command("disable", language)
    return True


def _restore_readonly(was_readonly, language="zh"):
    if not was_readonly:
        return
    try:
        _run_readonly_command("enable", language)
    except RuntimeError as exc:
        raise RuntimeError(
            translate(
                language,
                "readonly_restore_failed",
                detail=exc,
            )
        ) from exc


def _config_bytes(settings, original):
    config = configparser.ConfigParser(interpolation=None)
    if original is not None:
        config.read_string(original.decode("utf-8"))
    section = "steamos-wled"
    if not config.has_section(section):
        config.add_section(section)
    values = {
        "output_mode": settings["output_mode"],
        "wled_host": settings["wled_host"],
        "wled_port": str(settings["wled_port"]),
        "num_leds": str(settings["num_leds"]),
        "usb_serial_device": settings["usb_device"],
        "usb_serial_baud": str(settings["usb_baud"]),
        "usb_serial_protocol": settings["usb_protocol"],
    }
    for key, value in values.items():
        config.set(section, key, value)
    from io import StringIO

    output = StringIO()
    config.write(output)
    return output.getvalue().encode("utf-8")


def _autostart_path(uid, language="zh"):
    if pwd is None:
        raise RuntimeError(translate(language, "linux_only"))
    try:
        user = pwd.getpwuid(uid)
    except KeyError as exc:
        raise ValueError(translate(language, "desktop_user_unknown")) from exc
    if uid < 1000 or uid >= 60000:
        raise ValueError(translate(language, "desktop_user_unsupported"))
    return user, Path(user.pw_dir) / ".config" / "autostart" / AUTOSTART_NAME


def _set_autostart(enabled, uid, language="zh"):
    user, path = _autostart_path(uid, language)
    if path.is_symlink():
        raise ValueError(
            translate(language, "autostart_symlink", path=path)
        )
    current = path.read_text(encoding="utf-8") if path.exists() else None
    owned = current is not None and (
        "X-SteamOS-WLED-Managed=true" in current
        or any(
            line.strip()
            in {
                "Exec=/usr/local/bin/steam-steamos-wled",
                "Exec=/usr/local/bin/steam-steamos-wled -silent",
            }
            for line in current.splitlines()
        )
    )
    if current is not None and not owned:
        raise ValueError(
            translate(language, "autostart_existing", path=path)
        )

    if enabled:
        launcher = "/usr/local/bin/steam-steamos-wled"
        if not Path(launcher).is_file():
            raise ValueError(translate(language, "launcher_missing"))
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Steam (SteamOS LED compatibility)\n"
            "Comment=Start Steam with the SteamOS LED compatibility shim\n"
            f"Exec={launcher}\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n"
            "X-SteamOS-WLED-Managed=true\n"
        ).encode("utf-8")
        atomic_write(path, content, owner=(user.pw_uid, user.pw_gid))
    elif owned:
        path.unlink()


def apply_settings(
    settings,
    autostart=None,
    uid=None,
    runner=subprocess.run,
    language="zh",
):
    """Write configuration and restart service, rolling back on failure."""
    validated = validate_settings(settings, language)
    if CONFIG_PATH.is_symlink():
        raise ValueError(
            translate(language, "config_symlink", path=CONFIG_PATH)
        )
    old_exists = CONFIG_PATH.exists()
    old_bytes = CONFIG_PATH.read_bytes() if old_exists else None
    old_mode = CONFIG_PATH.stat().st_mode & 0o777 if old_exists else 0o644
    old_autostart = None
    autostart_path = None

    if autostart is not None:
        if uid is None:
            raise ValueError(translate(language, "desktop_uid_missing"))
        user, autostart_path = _autostart_path(uid, language)
        if autostart_path.is_symlink():
            raise ValueError(
                translate(
                    language,
                    "autostart_symlink",
                    path=autostart_path,
                )
            )
        old_autostart = (
            autostart_path.read_bytes() if autostart_path.exists() else None
        )

    readonly_was_enabled = _temporarily_make_writable(language)
    try:
        atomic_write(CONFIG_PATH, _config_bytes(validated, old_bytes), mode=old_mode)
        try:
            if autostart is not None:
                _set_autostart(autostart, uid, language)
            result = runner(
                ["systemctl", "restart", SERVICE_NAME],
                check=False,
                capture_output=True,
                text=True,
            )
            if result.returncode:
                detail = (result.stderr or result.stdout or "").strip()
                raise RuntimeError(
                    detail or translate(language, "systemctl_restart_failed")
                )
        except Exception as exc:
            if old_exists:
                atomic_write(CONFIG_PATH, old_bytes, mode=old_mode)
            else:
                CONFIG_PATH.unlink(missing_ok=True)
            if autostart_path is not None:
                if old_autostart is None:
                    autostart_path.unlink(missing_ok=True)
                else:
                    atomic_write(
                        autostart_path,
                        old_autostart,
                        owner=(user.pw_uid, user.pw_gid),
                    )
            runner(
                ["systemctl", "restart", SERVICE_NAME],
                check=False,
                capture_output=True,
                text=True,
            )
            raise RuntimeError(
                translate(language, "apply_rollback", detail=exc)
            ) from exc
    finally:
        _restore_readonly(readonly_was_enabled, language)


def run_uninstaller(
    remove_config=False,
    runner=subprocess.run,
    language="zh",
):
    if not UNINSTALL_PATH.is_file():
        raise FileNotFoundError(translate(language, "uninstaller_missing"))
    command = ["/usr/bin/bash", str(UNINSTALL_PATH)]
    if remove_config:
        command.append("--remove-config")
    return runner(command, check=False)


def _require_root(language="zh"):
    if os.geteuid() != 0:
        raise PermissionError(translate(language, "root_required"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="steamos-wled privileged helper")
    subparsers = parser.add_subparsers(dest="action", required=True)

    apply_parser = subparsers.add_parser("apply")
    apply_parser.add_argument(
        "--language",
        choices=LANGUAGES,
        default=get_system_language(),
    )
    apply_parser.add_argument("--output-mode", required=True)
    apply_parser.add_argument("--wled-host", default="")
    apply_parser.add_argument("--wled-port", required=True)
    apply_parser.add_argument("--num-leds", required=True)
    apply_parser.add_argument("--usb-device", required=True)
    apply_parser.add_argument("--usb-baud", required=True)
    apply_parser.add_argument("--usb-protocol", required=True)
    apply_parser.add_argument("--steam-autostart", choices=("on", "off"))

    uninstall_parser = subparsers.add_parser("uninstall")
    uninstall_parser.add_argument("--remove-config", action="store_true")
    uninstall_parser.add_argument(
        "--language",
        choices=LANGUAGES,
        default=get_system_language(),
    )

    args = parser.parse_args(argv)
    try:
        _require_root(args.language)
        if args.action == "apply":
            settings = vars(args)
            uid = None
            if args.steam_autostart is not None:
                try:
                    uid = int(os.environ["PKEXEC_UID"])
                except (KeyError, ValueError) as exc:
                    raise ValueError(
                        translate(args.language, "desktop_user_unknown")
                    ) from exc
            apply_settings(
                settings,
                autostart=(
                    None
                    if args.steam_autostart is None
                    else args.steam_autostart == "on"
                ),
                uid=uid,
                language=args.language,
            )
            print(translate(args.language, "helper_apply_success"))
        elif args.action == "uninstall":
            result = run_uninstaller(
                args.remove_config,
                language=args.language,
            )
            if result.returncode:
                raise RuntimeError(
                    translate(
                        args.language,
                        "uninstall_exit_code",
                        returncode=result.returncode,
                    )
                )
            print(translate(args.language, "helper_uninstall_success"))
    except (OSError, ValueError, RuntimeError, PermissionError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
