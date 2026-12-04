#!/usr/bin/env python3
"""Language selection and messages shared by the desktop manager and helper."""

import os
import tempfile
from pathlib import Path


LANGUAGES = ("zh", "en")
LANGUAGE_NAMES = {"zh": "简体中文", "en": "English"}
MESSAGES = {
    "zh": {
        "title": "SteamOS WLED - LED 设置",
        "language": "Language / 语言",
        "language_load_title": "语言偏好读取失败",
        "language_load_warning": "无法读取已保存的语言偏好，将使用系统语言。详情：{detail}",
        "language_save_title": "语言偏好保存失败",
        "language_save_warning": "当前会话已切换语言，但无法保存偏好：{detail}",
        "header": "LED 输出设置",
        "intro": "修改参数后点击“保存并应用”，服务会自动重启。",
        "output_mode": "输出方式",
        "mode_wled": "WLED",
        "mode_usb": "USB 串口",
        "mode_both": "WLED + USB",
        "wled_host": "WLED 地址",
        "wled_port": "WLED UDP 端口",
        "num_leds": "物理 LED 数量 (1–256)",
        "usb_device": "USB 串口设备",
        "usb_baud": "USB 波特率",
        "usb_protocol": "USB 协议",
        "autostart": "登录桌面时自动启动 Steam",
        "save_apply": "保存并应用",
        "uninstall": "卸载项目",
        "status_checking": "服务状态：检查中…",
        "status_query_failed": "服务状态：无法查询 ({detail})",
        "status_unknown": "未知",
        "status": "服务状态：{state}",
        "load_error_title": "读取失败",
        "load_error": "无法读取配置文件：{detail}",
        "missing_pkexec": "找不到 pkexec。请安装 polkit 后重新打开管理器。",
        "missing_helper": "管理组件未安装完整。请从项目目录重新运行 sudo ./install.sh。",
        "operation_failed_fallback": "操作失败，退出码 {returncode}。",
        "operation_failed_title": "操作失败",
        "success_title": "完成",
        "validation_error_title": "参数有误",
        "apply_success": "设置已保存并应用。",
        "uninstall_confirm_title": "确认卸载",
        "uninstall_confirm": (
            "确定卸载 steamos-wled 并恢复安装前备份的项目文件吗？\n\n"
            "系统编译工具和内核头文件会保留，不会自动移除。"
        ),
        "uninstall_success": "项目已卸载。重新登录或重启后，桌面菜单会更新。",
        "invalid_language": "不支持的语言设置：{language}",
        "output_mode_invalid": "输出模式必须是 wled、usb 或 both。",
        "wled_host_required": "使用 WLED 输出时必须填写 WLED 地址。",
        "wled_host_invalid": "WLED 地址包含无效字符。",
        "usb_device_invalid": "USB 设备路径包含无效字符。",
        "usb_device_absolute": "USB 设备路径必须是绝对路径，例如 /dev/ttyACM0。",
        "numeric_settings_invalid": "端口、灯珠数量和波特率必须是整数。",
        "wled_port_range": "WLED UDP 端口范围必须是 1–65535。",
        "led_count_range": "物理 LED 数量范围必须是 1–256。",
        "usb_baud_invalid": "USB 波特率不受支持。",
        "usb_protocol_invalid": "USB 协议必须是 adalight 或 json。",
        "readonly_command_error": "无法执行 steamos-readonly {action}：{detail}",
        "readonly_command_failed": "steamos-readonly {action} 失败。",
        "readonly_status_unknown": "无法识别 SteamOS 文件系统只读状态。",
        "readonly_restore_failed": "设置已处理，但无法恢复 SteamOS 只读模式：{detail}",
        "linux_only": "普通桌面用户管理仅支持 Linux。",
        "desktop_user_unknown": "无法确定当前桌面用户。",
        "desktop_user_unsupported": "仅支持普通桌面用户修改 Steam 自启动。",
        "autostart_symlink": "为避免跟随符号链接，拒绝修改自启动文件：{path}",
        "autostart_existing": "为避免覆盖其他设置，拒绝修改现有文件：{path}",
        "launcher_missing": "SteamOS 兼容启动器不存在，无法启用 Steam 自启动。",
        "config_symlink": "为避免跟随符号链接，拒绝修改配置文件：{path}",
        "desktop_uid_missing": "缺少当前桌面用户身份。",
        "apply_rollback": "应用失败，已恢复原配置。服务错误：{detail}",
        "systemctl_restart_failed": "systemctl restart 失败。",
        "uninstaller_missing": "卸载程序不存在。请从项目目录运行 sudo ./uninstall.sh。",
        "root_required": "此操作需要通过 pkexec 授权运行。",
        "helper_apply_success": "配置已保存，服务已重启。",
        "uninstall_exit_code": "卸载程序退出码：{returncode}",
        "helper_uninstall_success": "项目已卸载。",
    },
    "en": {
        "title": "SteamOS WLED - LED Settings",
        "language": "Language / 语言",
        "language_load_title": "Could not read language preference",
        "language_load_warning": "Could not read the saved language preference; using the system language. Details: {detail}",
        "language_save_title": "Could not save language preference",
        "language_save_warning": "The language changed for this session, but the preference could not be saved: {detail}",
        "header": "LED Output Settings",
        "intro": "Change the options and select Save and Apply to restart the service.",
        "output_mode": "Output mode",
        "mode_wled": "WLED",
        "mode_usb": "USB serial",
        "mode_both": "WLED + USB",
        "wled_host": "WLED address",
        "wled_port": "WLED UDP port",
        "num_leds": "Physical LED count (1–256)",
        "usb_device": "USB serial device",
        "usb_baud": "USB baud rate",
        "usb_protocol": "USB protocol",
        "autostart": "Start Steam automatically when you log in",
        "save_apply": "Save and Apply",
        "uninstall": "Uninstall",
        "status_checking": "Service status: checking…",
        "status_query_failed": "Service status: could not query ({detail})",
        "status_unknown": "Unknown",
        "status": "Service status: {state}",
        "load_error_title": "Could not read settings",
        "load_error": "Could not read the configuration file: {detail}",
        "missing_pkexec": "pkexec was not found. Install polkit and reopen the manager.",
        "missing_helper": "The manager is not fully installed. Run sudo ./install.sh from the project directory.",
        "operation_failed_fallback": "Operation failed with exit code {returncode}.",
        "operation_failed_title": "Operation failed",
        "success_title": "Done",
        "validation_error_title": "Invalid settings",
        "apply_success": "Settings saved and applied.",
        "uninstall_confirm_title": "Confirm uninstall",
        "uninstall_confirm": (
            "Uninstall steamos-wled and restore files backed up before installation?\n\n"
            "System build tools and kernel headers will be kept."
        ),
        "uninstall_success": "Project uninstalled. The desktop menu will update after you log out or restart.",
        "invalid_language": "Unsupported language preference: {language}",
        "output_mode_invalid": "Output mode must be wled, usb, or both.",
        "wled_host_required": "Enter a WLED address when using WLED output.",
        "wled_host_invalid": "The WLED address contains invalid characters.",
        "usb_device_invalid": "The USB device path contains invalid characters.",
        "usb_device_absolute": "The USB device path must be absolute, for example /dev/ttyACM0.",
        "numeric_settings_invalid": "The port, LED count, and baud rate must be integers.",
        "wled_port_range": "The WLED UDP port must be between 1 and 65535.",
        "led_count_range": "The physical LED count must be between 1 and 256.",
        "usb_baud_invalid": "The USB baud rate is not supported.",
        "usb_protocol_invalid": "The USB protocol must be adalight or json.",
        "readonly_command_error": "Could not run steamos-readonly {action}: {detail}",
        "readonly_command_failed": "steamos-readonly {action} failed.",
        "readonly_status_unknown": "Could not determine the SteamOS read-only filesystem state.",
        "readonly_restore_failed": "Settings were processed, but SteamOS read-only mode could not be restored: {detail}",
        "linux_only": "Desktop user management is supported on Linux only.",
        "desktop_user_unknown": "Could not determine the current desktop user.",
        "desktop_user_unsupported": "Steam autostart can only be changed for a regular desktop user.",
        "autostart_symlink": "Refusing to modify the autostart file through a symbolic link: {path}",
        "autostart_existing": "Refusing to overwrite an existing unrelated file: {path}",
        "launcher_missing": "The SteamOS compatibility launcher is missing; Steam autostart cannot be enabled.",
        "config_symlink": "Refusing to modify the configuration through a symbolic link: {path}",
        "desktop_uid_missing": "The current desktop user identity is missing.",
        "apply_rollback": "Could not apply settings; the previous configuration was restored. Service error: {detail}",
        "systemctl_restart_failed": "systemctl restart failed.",
        "uninstaller_missing": "The uninstaller is missing. Run sudo ./uninstall.sh from the project directory.",
        "root_required": "This operation requires authorization through pkexec.",
        "helper_apply_success": "Settings saved and the service restarted.",
        "uninstall_exit_code": "The uninstaller exited with code {returncode}.",
        "helper_uninstall_success": "Project uninstalled.",
    },
}


def translate(locale_code, key, **values):
    return MESSAGES[locale_code][key].format(**values)


def get_system_language(environ=None):
    environ = os.environ if environ is None else environ
    for variable in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        value = environ.get(variable, "").strip()
        if not value:
            continue
        if variable == "LANGUAGE":
            value = value.split(":", 1)[0]
        normalized = value.split(".", 1)[0].split("@", 1)[0]
        normalized = normalized.replace("-", "_").lower()
        return "zh" if normalized.startswith("zh") else "en"
    return "en"


def _preference_path():
    config_home = os.environ.get("XDG_CONFIG_HOME")
    base = Path(config_home).expanduser() if config_home else Path.home() / ".config"
    if not base.is_absolute():
        raise ValueError("XDG_CONFIG_HOME must be an absolute path.")
    return base / "steamos-wled-manager" / "language"


def load_language_preference(path=None, environ=None):
    path = _preference_path() if path is None else Path(path)
    try:
        language = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return get_system_language(environ)
    if language not in LANGUAGES:
        raise ValueError(
            translate(
                get_system_language(environ),
                "invalid_language",
                language=language,
            )
        )
    return language


def save_language_preference(language, path=None):
    if language not in LANGUAGES:
        raise ValueError(translate("en", "invalid_language", language=language))
    path = _preference_path() if path is None else Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(language + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    finally:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
