import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coding_agent_firewall_proxy.config import (
    comma_separated_env,
    load_project_env,
    positive_float_from_env,
)


class ProjectEnvironmentTests(unittest.TestCase):
    def test_loads_dotenv_without_overriding_real_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text(
                'EXISTING_SETTING="file value"\nNEW_SETTING="quoted value"\n',
                encoding="utf-8",
            )

            with patch.dict(
                os.environ,
                {"EXISTING_SETTING": "real value"},
                clear=False,
            ):
                os.environ.pop("NEW_SETTING", None)
                self.assertTrue(load_project_env(env_path))
                self.assertEqual(os.environ["EXISTING_SETTING"], "real value")
                self.assertEqual(os.environ["NEW_SETTING"], "quoted value")

    def test_explicit_env_variable_selects_dotenv_path(self):
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / "settings.env"
            env_path.write_text('SELECTED_SETTING="selected"\n', encoding="utf-8")
            with patch.dict(
                os.environ,
                {"CODING_AGENT_FIREWALL_ENV_FILE": str(env_path)},
                clear=False,
            ):
                os.environ.pop("SELECTED_SETTING", None)
                self.assertTrue(load_project_env())
                self.assertEqual(os.environ["SELECTED_SETTING"], "selected")

    def test_positive_float_rejects_invalid_timeout(self):
        for value in ("zero", "0", "-1", "nan", "inf"):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"TEST_TIMEOUT": value}, clear=False):
                    with self.assertRaises(ValueError):
                        positive_float_from_env("TEST_TIMEOUT", 1.0)

    def test_comma_separated_values_are_trimmed(self):
        with patch.dict(
            os.environ,
            {"TEST_ORIGINS": "https://one.example, https://two.example, "},
            clear=False,
        ):
            self.assertEqual(
                comma_separated_env("TEST_ORIGINS"),
                ["https://one.example", "https://two.example"],
            )


if __name__ == "__main__":
    unittest.main()
