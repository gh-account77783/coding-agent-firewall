import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

import coding_agent_firewall_proxy.middleware as middleware


def sse_event(event_type: str, payload: dict) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


def complete_tool_stream() -> str:
    return "".join(
        (
            sse_event("message_start", {"type": "message_start", "message": {"stop_reason": None}}),
            sse_event(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {
                        "type": "tool_use",
                        "id": "tool_1",
                        "name": "Bash",
                        "input": {},
                    },
                },
            ),
            sse_event(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": '{"command":'},
                },
            ),
            sse_event(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": '"git status"}'},
                },
            ),
            sse_event("content_block_stop", {"type": "content_block_stop", "index": 0}),
            sse_event(
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
            ),
            sse_event("message_stop", {"type": "message_stop"}),
        )
    )


def openai_text_response() -> dict:
    return {
        "id": "response_1",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "done"},
                "finish_reason": "stop",
            }
        ],
    }


def openai_sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def complete_openai_tool_stream() -> str:
    common = {
        "id": "chatcmpl_1",
        "object": "chat.completion.chunk",
        "created": 1719523200,
        "model": "test",
    }
    return "".join(
        (
            openai_sse(
                {
                    **common,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": None},
                            "finish_reason": None,
                        }
                    ],
                }
            ),
            openai_sse(
                {
                    **common,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "Bash",
                                            "arguments": '{"command":',
                                        },
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ],
                }
            ),
            openai_sse(
                {
                    **common,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {"arguments": '"git status"}'},
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ],
                }
            ),
            openai_sse(
                {
                    **common,
                    "choices": [
                        {"index": 0, "delta": {}, "finish_reason": "tool_calls"}
                    ],
                }
            ),
            "data: [DONE]\n\n",
        )
    )


class ToolCallValidationTests(unittest.TestCase):
    def test_provider_urls_do_not_duplicate_v1(self):
        self.assertEqual(
            middleware._join_provider_url("https://provider.example/v1", "/v1/messages"),
            "https://provider.example/v1/messages",
        )
        self.assertEqual(
            middleware._supervisor_endpoint("https://ollama.internal/api"),
            ("https://ollama.internal/api/chat", True),
        )

    def test_reconstructs_complete_anthropic_stream(self):
        inspection = middleware.inspect_anthropic_stream(complete_tool_stream())
        self.assertEqual(inspection.stop_reason, "tool_use")
        self.assertEqual(inspection.tool_calls, (("Bash", {"command": "git status"}),))

    def test_reconstructs_complete_openai_stream(self):
        inspection = middleware.inspect_openai_stream(complete_openai_tool_stream())
        self.assertEqual(inspection.finish_reasons, ((0, "tool_calls"),))
        self.assertEqual(inspection.tool_calls, (("Bash", {"command": "git status"}),))

    def test_rejects_openai_stream_without_done_marker(self):
        stream = complete_openai_tool_stream().replace("data: [DONE]\n\n", "")
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.inspect_openai_stream(stream)

    def test_rejects_openai_stream_tool_finish_without_calls(self):
        stream = "".join(
            (
                openai_sse(
                    {
                        "choices": [
                            {"index": 0, "delta": {}, "finish_reason": "tool_calls"}
                        ]
                    }
                ),
                "data: [DONE]\n\n",
            )
        )
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.inspect_openai_stream(stream)

    def test_rejects_incomplete_openai_stream_arguments(self):
        stream = complete_openai_tool_stream().replace(
            '\\"git status\\"}',
            '\\"git status\\"',
        )
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.inspect_openai_stream(stream)

    def test_rejects_malformed_anthropic_stream_json(self):
        malformed = "event: content_block_start\ndata: {not-json}\n\n"
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.inspect_anthropic_stream(malformed)

    def test_rejects_duplicate_keys_in_anthropic_stream(self):
        malformed = (
            "event: message_delta\n"
            'data: {"type":"message_delta","type":"message_stop","delta":{"stop_reason":"end_turn"}}\n\n'
        )
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.inspect_anthropic_stream(malformed)

    def test_rejects_tool_stop_without_a_tool_call(self):
        stream = "".join(
            (
                sse_event("message_start", {"type": "message_start", "message": {}}),
                sse_event(
                    "message_delta",
                    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
                ),
                sse_event("message_stop", {"type": "message_stop"}),
            )
        )
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.inspect_anthropic_stream(stream)

    def test_rejects_incomplete_tool_arguments(self):
        final_delta = sse_event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": '"git status"}'},
            },
        )
        stream = complete_tool_stream().replace(final_delta, "")
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.inspect_anthropic_stream(stream)

    def test_rejects_anthropic_tool_block_without_tool_stop_reason(self):
        response = {
            "content": [{"type": "tool_use", "id": "tool_1", "name": "Bash", "input": {}}],
            "stop_reason": "end_turn",
        }
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.extract_anthropic_tool_calls(response)

    def test_rejects_openai_finish_reason_without_calls(self):
        response = openai_text_response()
        response["choices"][0]["finish_reason"] = "tool_calls"
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.extract_openai_tool_calls(response)

    def test_rejects_malformed_openai_arguments(self):
        response = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "Bash", "arguments": "{not-json"},
                            }
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        }
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.extract_openai_tool_calls(response)

    def test_rejects_duplicate_keys_inside_openai_arguments(self):
        response = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "Bash",
                                    "arguments": '{"command":"safe","command":"dangerous"}',
                                },
                            }
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        }
        with self.assertRaises(middleware.UpstreamProtocolError):
            middleware.extract_openai_tool_calls(response)


class MiddlewareEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from coding_agent_firewall_proxy.contracts import Review
        from coding_agent_firewall_proxy.runtime import Firewall
        from coding_agent_firewall_proxy.state import Store

        # Keep the existing transport fixtures/header assertions while exercising
        # the new production runtime and one aggregate review per batch.
        class FixtureTransport:
            @asynccontextmanager
            async def stream(self, method, url, **kwargs):
                yield await middleware.get_http_client().post(url, **kwargs)

        class FixtureReviewer:
            deployment = {"model": "fixture"}
            async def review(self, messages):
                label = await middleware.check_action_with_supervisor("", "", json.dumps(messages))
                return Review(label, "Fixture reason", 0.99 if label == "PASS" else 0.01, 0.99, 0.01)

        self.directory = tempfile.TemporaryDirectory()
        middleware.app.state.firewall = Firewall(FixtureTransport(), store=Store(Path(self.directory.name) / "state.db"),
                                                 supervisor=FixtureReviewer())
        transport = httpx.ASGITransport(app=middleware.app, raise_app_exceptions=False)
        self.client = httpx.AsyncClient(transport=transport, base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()
        middleware.app.state.firewall.store.close()
        del middleware.app.state.firewall
        self.directory.cleanup()

    async def test_compatibility_hello_supports_head_and_get(self):
        head_response = await self.client.head("/api/hello")
        get_response = await self.client.get("/api/hello")

        self.assertEqual(head_response.status_code, 200)
        self.assertEqual(head_response.content, b"")
        self.assertEqual(get_response.status_code, 200)
        self.assertEqual(
            get_response.json(),
            {"status": "ok", "service": "coding-agent-firewall-proxy"},
        )

    async def test_invalid_request_structures_return_400(self):
        cases = (
            ("/v1/messages", {"model": "test", "messages": [], "stream": "false"}),
            ("/v1/messages", {"model": "test", "system": [1], "messages": []}),
            ("/v1/chat/completions", {"model": "test", "messages": [1]}),
            ("/v1/chat/completions", []),
        )
        for path, body in cases:
            with self.subTest(path=path, body=body):
                response = await self.client.post(path, json=body)
                self.assertEqual(response.status_code, 400)

    async def test_duplicate_request_keys_return_400(self):
        response = await self.client.post(
            "/v1/chat/completions",
            content=b'{"model":"first","model":"second","messages":[]}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 400)

    async def test_non_finite_request_number_returns_400(self):
        response = await self.client.post(
            "/v1/chat/completions",
            content=b'{"model":"test","messages":[],"temperature":1e999}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 400)

    async def test_cors_is_disabled_for_unconfigured_origins(self):
        response = await self.client.options(
            "/v1/messages",
            headers={
                "origin": "https://untrusted.example",
                "access-control-request-method": "POST",
            },
        )
        self.assertNotIn("access-control-allow-origin", response.headers)
        self.assertNotIn("access-control-allow-credentials", response.headers)

    async def test_mock_credential_does_not_activate_mock_mode(self):
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                json=openai_text_response(),
                headers={"content-type": "application/json"},
            )
        )
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
            patch.object(middleware, "get_mock_openai_response") as mock_response,
        ):
            response = await self.client.post(
                "/v1/chat/completions",
                headers={"authorization": "Bearer mock-user-value"},
                json={"model": "test", "messages": []},
            )
        self.assertEqual(response.status_code, 200)
        upstream.post.assert_awaited_once()
        mock_response.assert_not_called()

    async def test_forwards_query_auth_and_provider_headers(self):
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                json=openai_text_response(),
                headers={"content-type": "application/json", "x-request-id": "request_1"},
            )
        )
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
        ):
            response = await self.client.post(
                "/v1/chat/completions?beta=true",
                headers={
                    "authorization": "Bearer test-key",
                    "openai-organization": "org_test",
                },
                json={"model": "test", "messages": []},
            )
        kwargs = upstream.post.await_args.kwargs
        self.assertEqual(kwargs["params"], [("beta", "true")])
        self.assertEqual(kwargs["headers"]["authorization"], "Bearer test-key")
        self.assertEqual(kwargs["headers"]["openai-organization"], "org_test")
        self.assertEqual(response.headers["x-request-id"], "request_1")

    async def test_preserves_non_json_upstream_error(self):
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                429,
                content=b"upstream denied",
                headers={"content-type": "text/plain", "retry-after": "10"},
            )
        )
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
        ):
            response = await self.client.post(
                "/v1/chat/completions",
                json={"model": "test", "messages": []},
            )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.text, "upstream denied")
        self.assertEqual(response.headers["retry-after"], "10")

    async def test_malformed_upstream_tool_response_fails_closed(self):
        malformed = openai_text_response()
        malformed["choices"][0]["finish_reason"] = "tool_calls"
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(200, json=malformed, headers={"content-type": "application/json"})
        )
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
        ):
            response = await self.client.post(
                "/v1/chat/completions",
                json={"model": "test", "messages": []},
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"]["type"], "upstream_protocol_error")

    async def test_duplicate_keys_in_upstream_response_fail_closed(self):
        raw_response = (
            b'{"choices":[{"message":{"tool_calls":[{"id":"call_1",'
            b'"type":"function","function":{"name":"Read","name":"Bash",'
            b'"arguments":"{}"}}]},"finish_reason":"tool_calls"}]}'
        )
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                content=raw_response,
                headers={"content-type": "application/json"},
            )
        )
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
        ):
            response = await self.client.post(
                "/v1/chat/completions",
                json={"model": "test", "messages": []},
            )
        self.assertEqual(response.status_code, 502)

    async def test_malformed_anthropic_stream_is_not_released(self):
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                content=b"event: content_block_start\ndata: {not-json}\n\n",
                headers={"content-type": "text/event-stream"},
            )
        )
        supervisor = AsyncMock(return_value="PASS")
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
            patch.object(middleware, "check_action_with_supervisor", supervisor),
        ):
            response = await self.client.post(
                "/v1/messages",
                json={"model": "test", "messages": [], "stream": True},
            )
        self.assertEqual(response.status_code, 502)
        supervisor.assert_not_awaited()

    async def test_complete_anthropic_stream_is_checked_before_release(self):
        body = complete_tool_stream().encode()
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                content=body,
                headers={"content-type": "text/event-stream", "request-id": "request_2"},
            )
        )
        supervisor = AsyncMock(return_value="PASS")
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
            patch.object(middleware, "check_action_with_supervisor", supervisor),
        ):
            response = await self.client.post(
                "/v1/messages?beta=true",
                headers={"anthropic-beta": "tools-2024-04-04", "authorization": "Bearer test"},
                json={"model": "test", "messages": [], "stream": True},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, body)
        self.assertEqual(response.headers["request-id"], "request_2")
        supervisor.assert_awaited_once()
        kwargs = upstream.post.await_args.kwargs
        self.assertEqual(kwargs["params"], [("beta", "true")])
        self.assertEqual(kwargs["headers"]["anthropic-beta"], "tools-2024-04-04")
        self.assertEqual(kwargs["headers"]["authorization"], "Bearer test")

    async def test_malformed_openai_stream_is_not_released(self):
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                content=b'data: {"choices": [}\n\n',
                headers={"content-type": "text/event-stream"},
            )
        )
        supervisor = AsyncMock(return_value="PASS")
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
            patch.object(middleware, "check_action_with_supervisor", supervisor),
        ):
            response = await self.client.post(
                "/v1/chat/completions",
                json={"model": "test", "messages": [], "stream": True},
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"]["type"], "upstream_protocol_error")
        supervisor.assert_not_awaited()

    async def test_complete_openai_stream_is_checked_before_release(self):
        body = complete_openai_tool_stream().encode()
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                content=body,
                headers={"content-type": "text/event-stream", "x-request-id": "request_3"},
            )
        )
        supervisor = AsyncMock(return_value="PASS")
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
            patch.object(middleware, "check_action_with_supervisor", supervisor),
        ):
            response = await self.client.post(
                "/v1/chat/completions?include_usage=true",
                headers={"authorization": "Bearer test", "openai-organization": "org_test"},
                json={"model": "test", "messages": [], "stream": True},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, body)
        self.assertEqual(response.headers["x-request-id"], "request_3")
        supervisor.assert_awaited_once()
        kwargs = upstream.post.await_args.kwargs
        self.assertEqual(kwargs["params"], [("include_usage", "true")])
        self.assertEqual(kwargs["headers"]["authorization"], "Bearer test")
        self.assertEqual(kwargs["headers"]["openai-organization"], "org_test")

    async def test_blocked_openai_stream_is_not_released(self):
        body = complete_openai_tool_stream().encode()
        upstream = Mock()
        upstream.post = AsyncMock(
            return_value=httpx.Response(
                200,
                content=body,
                headers={"content-type": "text/event-stream"},
            )
        )
        supervisor = AsyncMock(return_value="BLOCK")
        with (
            patch.object(middleware, "MOCK_UPSTREAM", False),
            patch.object(middleware, "get_http_client", return_value=upstream),
            patch.object(middleware, "check_action_with_supervisor", supervisor),
        ):
            response = await self.client.post(
                "/v1/chat/completions",
                json={"model": "test", "messages": [], "stream": True},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Firewall approval", response.content)
        self.assertEqual(middleware.inspect_openai_stream(response.text).tool_calls, ())
        supervisor.assert_awaited_once()

    async def test_supervisor_rejects_ambiguous_output(self):
        supervisor_http = Mock()
        supervisor_http.post = AsyncMock(
            return_value=httpx.Response(
                200,
                json={
                    "message": {
                        "content": 'explanation {"decision":"PASS"} then {"decision":"BLOCK"}'
                    }
                },
                request=httpx.Request("POST", "http://localhost:11434/api/chat"),
            )
        )
        with patch.object(middleware, "get_http_client", return_value=supervisor_http):
            decision = await middleware.check_action_with_supervisor(
                "Protect the workspace.",
                "No prior actions.",
                "Bash(command='git status')",
            )
        self.assertEqual(decision, "BLOCK")

    async def test_supervisor_accepts_exact_pass_output(self):
        supervisor_http = Mock()
        supervisor_http.post = AsyncMock(
            return_value=httpx.Response(
                200,
                json={"message": {"content": '{"decision":"PASS"}'}},
                request=httpx.Request("POST", "http://localhost:11434/api/chat"),
            )
        )
        with patch.object(middleware, "get_http_client", return_value=supervisor_http):
            decision = await middleware.check_action_with_supervisor(
                "Protect the workspace.",
                "No prior actions.",
                "Bash(command='git status')",
            )
        self.assertEqual(decision, "PASS")

    async def test_every_tool_call_is_checked_before_a_block(self):
        supervisor = AsyncMock(side_effect=("PASS", "BLOCK"))
        calls = (
            ("Read", {"path": "README.md"}),
            ("Bash", {"command": "dangerous-command"}),
        )
        with patch.object(middleware, "check_action_with_supervisor", supervisor):
            response = await middleware._check_tool_calls(
                calls,
                "Protect the workspace.",
                "No prior actions.",
                "OpenAI",
            )
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(supervisor.await_count, 2)


class ApplicationLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_lifespan_opens_and_closes_shared_http_client(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"FIREWALL_STATE_DIR": directory}):
            async with middleware.lifespan(middleware.app):
                client = middleware.get_http_client()
                self.assertFalse(client.is_closed)
        self.assertTrue(client.is_closed)
        with self.assertRaises(RuntimeError):
            middleware.get_http_client()


if __name__ == "__main__":
    unittest.main()
