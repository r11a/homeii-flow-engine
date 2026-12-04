"""MCP protocol fixtures; real-server verification runs inside Home Assistant.

The desktop host rewrites MCP HTTP framing even on loopback, so unit tests
supply responses at the session boundary rather than testing that proxy.
"""
import asyncio
import json
from pathlib import Path
import runpy
import unittest

probe = runpy.run_path(str(Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/ma_mcp.py"))["probe_mcp"]

class Session:
    def __init__(self, mode="ok"):
        self.mode, self.calls = mode, []
    def post(self, url, *, json, headers, allow_redirects):
        assert not allow_redirects
        self.calls.append(json)
        return Response(json, self.mode)

class Response:
    def __init__(self, message, mode):
        self.message, self.mode, self.content = message, mode, self
        self.status = 401 if mode == "auth" else 202 if "id" not in message else 200
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        return False
    async def iter_chunked(self, size):
        if self.mode == "hang":
            await asyncio.sleep(60)
        result = {"protocolVersion": "2025-11-25", "serverInfo": {"name": "Music Assistant"}, "capabilities": {"tools": {}}} if self.message["method"] == "initialize" else {"tools": [{"name": "search_music"}]}
        body = json.dumps({"ok": True} if self.mode == "invalid" else {"jsonrpc": "2.0", "id": self.message["id"], "result": result}).encode()
        yield body[:12]
        yield body[12:]

class McpTests(unittest.IsolatedAsyncioTestCase):
    async def test_initialize_and_tools_list_are_required_and_no_tools_are_called(self):
        session = Session()
        result = await probe(session, "http://ma.local:8095", "private-token")
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["tool_count"], 1)
        self.assertEqual([m["method"] for m in session.calls], ["initialize", "notifications/initialized", "tools/list"])
        self.assertNotIn("private-token", repr(result))
    async def test_http_200_with_missing_body_is_timeout_not_ready(self):
        result = await probe(Session("hang"), "http://ma.local:8095", "private-token", timeout=.02)
        self.assertEqual(result["status"], "timeout")
    async def test_invalid_protocol_is_not_healthy(self):
        self.assertEqual((await probe(Session("invalid"), "http://ma.local:8095", "private-token"))["status"], "invalid_response")
    async def test_authentication_failure_does_not_retry_or_leak_credentials(self):
        session = Session("auth")
        result = await probe(session, "http://ma.local:8095", "private-token")
        self.assertEqual(result["status"], "authentication_required")
        self.assertEqual(len(session.calls), 1)
        self.assertNotIn("private-token", repr(result))
    async def test_credential_urls_are_not_requested(self):
        session = Session()
        result = await probe(session, "https://user:secret@ma.local", "private-token")
        self.assertEqual(result["status"], "not_configured")
        self.assertFalse(session.calls)
