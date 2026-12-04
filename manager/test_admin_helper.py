import configparser
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from manager import admin_helper
from manager import i18n
from manager import steamos_wled_manager


class ValidateSettingsTests(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "output_mode": "both",
            "wled_host": "192.168.1.50",
            "wled_port": "21324",
            "num_leds": "64",
            "usb_device": "/dev/ttyACM0",
            "usb_baud": "115200",
            "usb_protocol": "adalight",
        }

    def test_accepts_valid_settings_and_normalizes_case(self):
        self.settings["output_mode"] = "BOTH"
        result = admin_helper.validate_settings(self.settings)
        self.assertEqual(result["output_mode"], "both")
        self.assertEqual(result["wled_port"], 21324)
        self.assertEqual(result["num_leds"], 64)

    def test_usb_only_does_not_require_wled_host(self):
        self.settings["output_mode"] = "usb"
        self.settings["wled_host"] = ""
        self.assertEqual(
            admin_helper.validate_settings(self.settings)["wled_host"], ""
        )

    def test_rejects_bad_port_and_led_count(self):
        self.settings["wled_port"] = "65536"
        with self.assertRaises(ValueError):
            admin_helper.validate_settings(self.settings)

    def test_validation_errors_use_the_selected_language(self):
        self.settings["output_mode"] = "invalid"
        with self.assertRaisesRegex(ValueError, "Output mode must be"):
            admin_helper.validate_settings(self.settings, language="en")

        self.settings["wled_port"] = "21324"
        self.settings["num_leds"] = "257"
        with self.assertRaises(ValueError):
            admin_helper.validate_settings(self.settings)

    def test_rejects_relative_usb_path_and_unsupported_baud(self):
        self.settings["usb_device"] = "ttyACM0"
        with self.assertRaises(ValueError):
            admin_helper.validate_settings(self.settings)
        self.settings["usb_device"] = "/dev/ttyACM0"
        self.settings["usb_baud"] = "12345"
        with self.assertRaises(ValueError):
            admin_helper.validate_settings(self.settings)

    def test_rejects_whitespace_in_wled_host(self):
        self.settings["wled_host"] = "wled room"
        with self.assertRaises(ValueError):
            admin_helper.validate_settings(self.settings)


class HelperLocalizationImportTests(unittest.TestCase):
    def test_installed_helper_can_import_its_localization_module(self):
        with tempfile.TemporaryDirectory() as directory:
            helper_path = Path(directory) / "admin_helper.py"
            translations_path = Path(directory) / "steamos_wled_manager_i18n.py"
            shutil.copyfile(admin_helper.__file__, helper_path)
            shutil.copyfile(i18n.__file__, translations_path)

            result = subprocess.run(
                [sys.executable, str(helper_path), "apply", "--help"],
                check=False,
                capture_output=True,
                text=True,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--language", result.stdout)


class SteamAutostartTests(unittest.TestCase):
    def test_autostart_launches_visible_steam_window(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "autostart" / "steam-steamos-wled.desktop"
            user = SimpleNamespace(pw_uid=1000, pw_gid=1000)

            def write_file(target, data, mode=0o644, owner=None):
                Path(target).parent.mkdir(parents=True, exist_ok=True)
                Path(target).write_bytes(data)

            with mock.patch.object(
                admin_helper,
                "_autostart_path",
                return_value=(user, path),
            ):
                with mock.patch.object(
                    admin_helper.Path,
                    "is_file",
                    return_value=True,
                ):
                    with mock.patch.object(
                        admin_helper,
                        "atomic_write",
                        side_effect=write_file,
                    ):
                        admin_helper._set_autostart(
                            True,
                            user.pw_uid,
                            language="en",
                        )

            content = path.read_text(encoding="utf-8")
            self.assertIn(
                "Exec=/usr/local/bin/steam-steamos-wled\n",
                content,
            )
            self.assertNotIn("-silent", content)

    def test_manager_recognizes_new_and_legacy_autostart_entries(self):
        user = SimpleNamespace(pw_dir="")
        for command in (
            "Exec=/usr/local/bin/steam-steamos-wled",
            "Exec=/usr/local/bin/steam-steamos-wled -silent",
        ):
            with self.subTest(command=command):
                with tempfile.TemporaryDirectory() as directory:
                    user.pw_dir = directory
                    path = (
                        Path(directory)
                        / ".config"
                        / "autostart"
                        / steamos_wled_manager.AUTOSTART_NAME
                    )
                    path.parent.mkdir(parents=True)
                    path.write_text(
                        f"[Desktop Entry]\n{command}\n",
                        encoding="utf-8",
                    )
                    with mock.patch.object(
                        steamos_wled_manager,
                        "pwd",
                        SimpleNamespace(getpwuid=mock.Mock(return_value=user)),
                    ):
                        with mock.patch.object(
                            steamos_wled_manager,
                            "os",
                            SimpleNamespace(getuid=lambda: 1000),
                        ):
                            self.assertTrue(
                                steamos_wled_manager._autostart_enabled()
                            )


class SteamOSReadonlyTests(unittest.TestCase):
    @mock.patch.object(admin_helper, "_is_steamos", return_value=True)
    @mock.patch.object(
        admin_helper.shutil,
        "which",
        return_value="/usr/bin/steamos-readonly",
    )
    @mock.patch.object(
        admin_helper.subprocess,
        "run",
        side_effect=[
            SimpleNamespace(returncode=0, stdout="enabled", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
        ],
    )
    def test_temporarily_unlocks_and_restores_readonly_state(
        self, run, _which, _is_steamos
    ):
        was_readonly = admin_helper._temporarily_make_writable()
        admin_helper._restore_readonly(was_readonly)

        self.assertTrue(was_readonly)
        self.assertEqual(
            [call.args[0] for call in run.call_args_list],
            [
                ["steamos-readonly", "status"],
                ["steamos-readonly", "disable"],
                ["steamos-readonly", "enable"],
            ],
        )


class ApplySettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_path = Path(self.temp_dir.name) / "steamos-wled.conf"
        self.config_patch = mock.patch.object(
            admin_helper, "CONFIG_PATH", self.config_path
        )
        self.config_patch.start()
        self.settings = {
            "output_mode": "wled",
            "wled_host": "192.168.1.50",
            "wled_port": "21324",
            "num_leds": "17",
            "usb_device": "/dev/ttyACM0",
            "usb_baud": "115200",
            "usb_protocol": "adalight",
        }

    def tearDown(self):
        self.config_patch.stop()
        self.temp_dir.cleanup()

    def test_writes_configuration_and_restarts_service(self):
        runner = mock.Mock(return_value=SimpleNamespace(returncode=0, stderr=""))
        admin_helper.apply_settings(self.settings, runner=runner)

        parser = configparser.ConfigParser(interpolation=None)
        parser.read(self.config_path)
        self.assertEqual(
            parser.get("steamos-wled", "wled_host"), "192.168.1.50"
        )
        runner.assert_called_once_with(
            ["systemctl", "restart", admin_helper.SERVICE_NAME],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_restart_failure_restores_previous_configuration(self):
        original = b"[steamos-wled]\nwled_host = old-host\n"
        self.config_path.write_bytes(original)
        runner = mock.Mock(
            side_effect=[
                SimpleNamespace(returncode=1, stderr="restart failed"),
                SimpleNamespace(returncode=0, stderr=""),
            ]
        )

        with self.assertRaisesRegex(RuntimeError, "已恢复原配置"):
            admin_helper.apply_settings(self.settings, runner=runner)

        self.assertEqual(self.config_path.read_bytes(), original)
        self.assertEqual(runner.call_count, 2)

    def test_restart_failure_removes_new_config_when_none_existed(self):
        runner = mock.Mock(
            side_effect=[
                SimpleNamespace(returncode=1, stderr="restart failed"),
                SimpleNamespace(returncode=0, stderr=""),
            ]
        )
        with self.assertRaises(RuntimeError):
            admin_helper.apply_settings(self.settings, runner=runner)
        self.assertFalse(self.config_path.exists())

    def test_invalid_settings_do_not_touch_config(self):
        self.settings["num_leds"] = "0"
        runner = mock.Mock()
        with self.assertRaises(ValueError):
            admin_helper.apply_settings(self.settings, runner=runner)
        runner.assert_not_called()
        self.assertFalse(self.config_path.exists())


if __name__ == "__main__":
    unittest.main()
