"""Real loopback WebSockets with MA 2.10 wire fixtures, never device discovery.

The peer is a contract fixture, not a full Music Assistant server. No Home
Assistant import or credentials are needed; the production client is unchanged.
"""
from __future__ import annotations

import ast
import asyncio
import copy
from pathlib import Path
import time
from types import SimpleNamespace
import unittest

from aiohttp import ClientSession, web


ROOT = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow"
client_tree = ast.parse((ROOT / "ma_client.py").read_text(encoding="utf-8"))
client_tree.body = [node for node in client_tree.body if not (isinstance(node, ast.ImportFrom) and node.level)]
client_ns = {"__name__": __name__, "MUSIC_ASSISTANT_SCHEMA_MIN": 63, "MUSIC_ASSISTANT_SCHEMA_VALIDATED": 63}
exec(compile(client_tree, str(ROOT / "ma_client.py"), "exec"), client_ns)
Client = client_ns["MusicAssistantEventClient"]

runtime_tree = ast.parse((ROOT / "runtime.py").read_text(encoding="utf-8"))
runtime_class = next(node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "HomeiiFlowRuntime")
runtime_methods = {"_music_assistant_command_allowed", "_music_assistant_command_cacheable", "_music_assistant_command_cache_key", "async_music_assistant_command"}
runtime_class.body = [node for node in runtime_class.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in runtime_methods]
runtime_ns = {"asyncio": asyncio, "copy": copy, "time": time, "HomeiiFlowServiceUnavailable": RuntimeError, "_utc_iso": lambda: "now"}
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), runtime_class], type_ignores=[])), str(ROOT / "runtime.py"), "exec"), runtime_ns)


class WireContractTests(unittest.IsolatedAsyncioTestCase):
    # HA runs a selector loop; avoid Windows Proactor teardown callbacks after
    # deliberately closing a socket while the production reader is pending.
    loop_factory = asyncio.SelectorEventLoop

    async def asyncSetUp(self):
        self.version, self.schema = "2.10.0", 63
        self.received = []
        self.events = []
        self.clients = []
        self.sockets = []
        self.connections = 0
        self.reconnected = asyncio.Event()
        self.reply = self.default_reply
        app = web.Application()
        app.router.add_get("/ws", self.peer)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{self.runner.addresses[0][1]}"
        self.session = ClientSession()

    async def asyncTearDown(self):
        for client in self.clients:
            await client.async_stop()
        for socket in self.sockets:
            await socket.close()
        await self.session.close()
        await self.runner.cleanup()

    async def peer(self, request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.sockets.append(socket)
        self.connections += 1
        await socket.send_json({"server_id": "isolated-fixture", "server_version": self.version, "schema_version": self.schema})
        async for frame in socket:
            data = frame.json()
            self.received.append(data)
            if data["command"] == "auth":
                self.assertEqual(data["args"], {"token": "wire-test-token", "device_name": "HOMEii Flow Engine"})
                await socket.send_json({"message_id": data["message_id"], "result": {}})
                if self.connections > 1:
                    self.reconnected.set()
            else:
                await self.reply(socket, data)
        return socket

    async def default_reply(self, socket, data):
        await socket.send_json({"message_id": data["message_id"], "result": [{"player_id": "fixture-player"}]})

    async def connect(self):
        client = Client(self.session, self.events.append)
        self.clients.append(client)
        client.configure(self.url, "wire-test-token")
        await asyncio.wait_for(client._ready_event.wait(), 2)
        runtime = runtime_ns["HomeiiFlowRuntime"]()
        runtime._music_assistant_client = client
        runtime._ma_http_health = {}
        runtime._media_command_cache = {}
        runtime._media_command_inflight = {}
        runtime._media_cache_metrics = {}
        runtime.hass = SimpleNamespace(async_create_task=asyncio.create_task)
        runtime.decorate_artwork_urls = lambda value: value
        return client, runtime

    async def test_legacy_handshake_stream_and_events_cross_actual_socket(self):
        async def stream(socket, data):
            self.assertEqual(data["args"], {"item_id": "4", "provider_instance_id_or_domain": "library"})
            for index in (1, 2):
                await socket.send_json({"message_id": data["message_id"], "result": [{"uri": f"library://track/{index}"}], "partial": True})
                await socket.send_json({"event": "player_updated", "object_id": "fixture-player", "data": {"private": "not-forwarded"}})
            await socket.send_json({"message_id": data["message_id"], "result": [], "partial": False})
        self.reply = stream
        for version, schema in (("2.10.0", 63), ("2.10.15", 65)):
            with self.subTest(version=version):
                self.version, self.schema = version, schema
                client, _ = await self.connect()
                result = await client.async_command("music/playlists/playlist_tracks", {"item_id": "4", "provider_instance_id_or_domain": "library"})
                self.assertEqual(result, [{"uri": "library://track/1"}, {"uri": "library://track/2"}])
                self.assertTrue(client.snapshot()["schema_supported"])
                self.assertEqual(client.snapshot()["schema_version"], schema)
                self.assertFalse(client._pending_commands)
                self.assertFalse(client._partial_results)
                await client.async_stop()
        events = [event for event in self.events if event["kind"] == "event"]
        self.assertEqual(len(events), 4)
        self.assertNotIn("private", repr(events))

    async def test_family_role_is_confirmed_by_the_authenticated_socket(self):
        async def role(socket, data):
            self.assertEqual(data["command"], "auth/me")
            await socket.send_json({"message_id": data["message_id"], "result": {"role": "guest", "username": "private"}})
        self.reply = role
        for version, schema in [("2.10.15", 65), ("2.11.0", 66)]:
            self.version, self.schema = version, schema
            client = Client(self.session, self.events.append)
            self.clients.append(client)
            client.family_session = True
            client.configure(self.url, "wire-test-token")
            await asyncio.wait_for(client._ready_event.wait(), 2)
            self.assertEqual(client.family_role, "guest")
            self.assertNotIn("private", repr(client.snapshot()))
            await client.async_stop()
            self.assertIsNone(client.family_role)

    async def test_guest_and_member_denials_remain_explicit_without_retry(self):
        client, runtime = await self.connect()
        for role, command, args in (
            ("guest", "players/cmd/play", {"player_id": "fixture-player"}),
            ("user", "music/playlists/move_playlist_track", {"db_playlist_id": "4", "from_position": 1, "to_position": 2, "uri": "library://track/1"}),
        ):
            with self.subTest(role=role):
                async def deny(socket, data):
                    await socket.send_json({"message_id": data["message_id"], "error_code": 22, "details": f"{role} does not have access"})
                self.reply = deny
                before = len(self.received)
                with self.assertRaises(RuntimeError) as caught:
                    await runtime.async_music_assistant_command({"command": command, "args": args})
                self.assertEqual(caught.exception.code, "ma_permission_denied")
                self.assertEqual(caught.exception.ma_error_code, 22)
                self.assertFalse(caught.exception.uncertain)
                self.assertEqual(len(self.received) - before, 1)
                self.assertTrue(client.snapshot()["authenticated"])
        self.reply = self.default_reply
        self.assertEqual((await runtime.async_music_assistant_command({"command": "players/all"}))["data"], [{"player_id": "fixture-player"}])

    async def test_disconnect_after_mutation_is_uncertain_and_never_replayed(self):
        mutation = "music/playlists/move_playlist_track"
        async def disconnect(socket, data):
            if data["command"] == mutation:
                await socket.close()
            else:
                await self.default_reply(socket, data)
        self.reply = disconnect
        client, runtime = await self.connect()
        with self.assertLogs(__name__, level="WARNING"), self.assertRaises(RuntimeError) as caught:
            await runtime.async_music_assistant_command({"command": mutation, "args": {"db_playlist_id": "4", "from_position": 1, "to_position": 2, "uri": "library://track/1"}})
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual(caught.exception.code, "music_assistant_command_failed")
        await asyncio.wait_for(self.reconnected.wait(), 3)
        result = await runtime.async_music_assistant_command({"command": "players/all"})
        self.assertEqual(result["data"], [{"player_id": "fixture-player"}])
        self.assertEqual(sum(item["command"] == mutation for item in self.received), 1)
        self.assertFalse(client._pending_commands)
        self.assertFalse(client._partial_results)
