import tempfile
import unittest
from pathlib import Path
from string import Formatter

from manager.i18n import (
    LANGUAGES,
    MESSAGES,
    get_system_language,
    load_language_preference,
    save_language_preference,
    translate,
)


class LanguageDetectionTests(unittest.TestCase):
    def test_detects_chinese_and_english_locales(self):
        self.assertEqual(
            get_system_language({"LC_MESSAGES": "zh_CN.UTF-8"}),
            "zh",
        )
        self.assertEqual(get_system_language({"LANG": "en_US.UTF-8"}), "en")
        self.assertEqual(get_system_language({"LANG": "C.UTF-8"}), "en")

    def test_honors_locale_precedence(self):
        self.assertEqual(
            get_system_language(
                {
                    "LC_ALL": "en_US.UTF-8",
                    "LC_MESSAGES": "zh_CN.UTF-8",
                }
            ),
            "en",
        )
        self.assertEqual(
            get_system_language({"LANGUAGE": "zh_CN:en_US", "LANG": "C"}),
            "zh",
        )


class LanguagePreferenceTests(unittest.TestCase):
    def test_missing_preference_uses_detected_system_language(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "language"
            self.assertEqual(
                load_language_preference(
                    path,
                    environ={"LANG": "zh_TW.UTF-8"},
                ),
                "zh",
            )

    def test_saved_preference_is_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings" / "language"
            save_language_preference("en", path)
            self.assertEqual(
                load_language_preference(path, environ={"LANG": "zh_CN"}),
                "en",
            )

    def test_invalid_preference_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "language"
            path.write_text("fr\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unsupported language"):
                load_language_preference(path, environ={"LANG": "en_US"})


class TranslationTests(unittest.TestCase):
    def test_translation_catalogs_have_the_same_message_keys(self):
        self.assertEqual(set(MESSAGES["zh"]), set(MESSAGES["en"]))
        self.assertEqual(set(LANGUAGES), set(MESSAGES))

    def test_translations_use_the_same_format_fields(self):
        for key in MESSAGES["zh"]:
            fields = {
                language: {
                    field
                    for _, field, _, _ in Formatter().parse(MESSAGES[language][key])
                    if field is not None
                }
                for language in LANGUAGES
            }
            self.assertEqual(fields["zh"], fields["en"], key)

    def test_helper_error_can_be_translated(self):
        self.assertEqual(
            translate("en", "output_mode_invalid"),
            "Output mode must be wled, usb, or both.",
        )


if __name__ == "__main__":
    unittest.main()
