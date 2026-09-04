import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coding_agent_firewall_proxy.config import load_project_env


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


if __name__ == "__main__":
    unittest.main()
