import io
import os
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from coding_agent_firewall_proxy.cli import APP_IMPORT, main


class CodingAgentFirewallCliTests(unittest.TestCase):
    @patch("uvicorn.run")
    def test_reviewer_selection_is_not_resolved_as_a_file_path(self, run):
        with patch.dict(os.environ):
            main(["--supervisor-model", "llama3.2:1b", "--supervisor-url", "http://127.0.0.1:11434"])
            self.assertEqual(os.environ["SUPERVISOR_MODEL"], "llama3.2:1b")
            self.assertEqual(os.environ["SUPERVISOR_URL"], "http://127.0.0.1:11434")

    @patch("uvicorn.run")
    def test_secure_defaults(self, run):
        with patch.dict(
            os.environ,
            {"MIDDLEWARE_HOST": "127.0.0.1", "MIDDLEWARE_PORT": "8080"},
        ):
            main([])

        run.assert_called_once_with(
            APP_IMPORT,
            host="127.0.0.1",
            port=8080,
            reload=False,
            log_level="info",
        )

    @patch("uvicorn.run")
    def test_explicit_server_options(self, run):
        main(
            [
                "--host",
                "0.0.0.0",
                "--allow-remote",
                "--port",
                "9090",
                "--reload",
                "--log-level",
                "debug",
            ]
        )

        run.assert_called_once_with(
            APP_IMPORT,
            host="0.0.0.0",
            port=9090,
            reload=True,
            log_level="debug",
        )

    @patch("uvicorn.run")
    def test_rejects_non_loopback_without_explicit_acknowledgement(self, run):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(["--host", "0.0.0.0"])
        run.assert_not_called()

    def test_rejects_invalid_port(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(["--port", "70000"])


if __name__ == "__main__":
    unittest.main()
