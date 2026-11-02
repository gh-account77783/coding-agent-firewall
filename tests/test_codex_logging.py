"""Real local gateway logging, without native login or model inference."""
import json
import os
import queue
import subprocess
import sys
import threading

import httpx

from coding_agent_firewall_proxy.harnesses.codex.launcher import stop_owned


def test_gateway_logs_requests_without_polling_or_secrets(tmp_path):
    key = "synthetic-gateway-key-01234567890123456789"
    state = tmp_path / "state"
    env = dict(os.environ, FIREWALL_STATE_DIR=str(state), FIREWALL_CODEX_SUBSCRIPTION="1",
               FIREWALL_CODEX_RUN_KEY=key, CODING_AGENT_FIREWALL_NO_ENV="1",
               FIREWALL_RULES="", FIREWALL_POLICY="", SUPERVISOR_CALIBRATION="")
    process = subprocess.Popen([sys.executable, "-m", "coding_agent_firewall_proxy.harnesses.codex.server"],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        ready = queue.Queue()
        threading.Thread(target=lambda: ready.put(process.stdout.readline()), daemon=True).start()
        port = json.loads(ready.get(timeout=20))["port"]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as client:
            assert client.get("/firewall/status", headers={"x-firewall-key": key}).status_code == 200
            assert client.get("/backend-api/codex/models?secret=do-not-log-query").status_code == 401
            headers = {"x-firewall-key": key, "authorization": "Bearer do-not-log-bearer", "thread-id": "fixture-thread"}
            response = client.post("/backend-api/codex/responses", headers=headers,
                                   json={"model": "fixture-model", "input": [{"role": "user", "content": "N"}]})
            assert response.status_code == 200
            assert "No firewall approval is pending" in response.text
        content = (state / "backend.log").read_text(encoding="utf-8")
        assert '"POST /backend-api/codex/responses HTTP/1.1" 200' in content
        assert '"GET /backend-api/codex/models HTTP/1.1" 401' in content
        assert "/firewall/status" not in content
        assert key not in content and "do-not-log-bearer" not in content
        assert "do-not-log-query" not in content
    finally:
        stop_owned(process)
        process.stdout.close()
        process.stderr.close()
