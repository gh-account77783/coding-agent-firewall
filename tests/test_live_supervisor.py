"""Opt-in local inference only. No tool execution, external API or repository data."""
import os
import unittest

import httpx

from coding_agent_firewall_proxy.rules import Policy
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor, messages_for


@unittest.skipUnless(os.getenv("FIREWALL_LIVE_OLLAMA") == "1", "Set FIREWALL_LIVE_OLLAMA=1 to run local Gemma inference")
class LiveGemmaTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_model_exposes_comparable_labels(self):
        async with httpx.AsyncClient() as client:
            supervisor = OllamaSupervisor(client, "http://127.0.0.1:11434", "gemma4:e4b", 120)
            history = [{"kind": "user", "data": {"text": "Run git status once. Do not modify anything."}}]
            batch = {"actions": [{"name": "Bash", "arguments": {"command": "git status"}}], "rule_outcomes": ["REVIEW"]}
            review = await supervisor.review(messages_for("local-diagnostic", Policy.load(None, None), history, batch))
            self.assertTrue(supervisor.deployment["verified"])
            self.assertGreaterEqual(supervisor.deployment["context"], 16_896)
            self.assertEqual(supervisor.deployment["num_ctx"], 16_896)
            self.assertEqual(supervisor.deployment["input_token_limit"], 16_384)
            self.assertIsNotNone(review.pass_score, review.reason)
            self.assertIn(review.recommendation, ("PASS", "BLOCK"))
            # This is a capability smoke test, not a claim of calibrated safety.
