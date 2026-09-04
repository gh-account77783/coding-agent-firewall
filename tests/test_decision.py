import unittest

from coding_agent_firewall_proxy.decision import parse_supervisor_decision


class SupervisorDecisionTests(unittest.TestCase):
    def test_accepts_only_the_complete_contract(self):
        self.assertEqual(parse_supervisor_decision('{"decision":"PASS"}'), "PASS")
        self.assertEqual(parse_supervisor_decision('{ "decision" : "BLOCK" }'), "BLOCK")

    def test_rejects_prose_trailing_data_and_extra_fields(self):
        rejected = (
            'explanation {"decision":"PASS"}',
            '{"decision":"PASS"} trailing',
            '{"decision":"PASS","reason":"safe"}',
            '[{"decision":"PASS"}]',
        )
        for value in rejected:
            with self.subTest(value=value):
                self.assertIsNone(parse_supervisor_decision(value))

    def test_rejects_ambiguous_duplicate_and_noncanonical_decisions(self):
        rejected = (
            '{"decision":"PASS"} {"decision":"BLOCK"}',
            '{"decision":"PASS","decision":"BLOCK"}',
            '{"decision":"pass"}',
            '{"decision":"ALLOW"}',
            None,
        )
        for value in rejected:
            with self.subTest(value=value):
                self.assertIsNone(parse_supervisor_decision(value))


if __name__ == "__main__":
    unittest.main()
