"""Exercise real connection/reconnect methods with controllable websocket peers."""
from __future__ import annotations

import ast
import asyncio
import contextlib
import logging
from pathlib import Path
import secrets
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/ma_client.py"
tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
nodes = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Assign))]
messages = SimpleNamespace(TEXT="text", CLOSE="close", CLOSED="closed", CLOSING="closing", ERROR="error")
namespace = dict(asyncio=asyncio, contextlib=contextlib, logging=logging, secrets=secrets,
                 time=time, WSMsgType=messages, MUSIC_ASSISTANT_SCHEMA_MIN=63,
                 MUSIC_ASSISTANT_SCHEMA_VALIDATED=63)
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), *nodes], type_ignores=[])), str(SOURCE), "exec"), namespace)
Client = namespace["MusicAssistantEventClient"]


class Socket:
    def __init__(self, *, greeting=True, auth=True, flood=False, stall_send=False, stall_close=False):
        self.closed = False
        self.auth = auth
        self.flood = flood
        self.stall_send = stall_send
        self.stall_close = stall_close
        self.incoming = asyncio.Queue()
        self.sent = []
        self.close_started = asyncio.Event()
        self.command_sent = asyncio.Event()
        self.close_cancelled = False
        if greeting:
            self.incoming.put_nowait({"server_version": "2.11.0rc1", "schema_version": 63})

    async def receive(self):
        if self.incoming.empty() and self.flood:
            await asyncio.sleep(0)
            value = {"event": "player_updated"}
        else:
            value = await self.incoming.get()
        if value == "disconnect":
            return SimpleNamespace(type=messages.CLOSE)
        return SimpleNamespace(type=messages.TEXT, json=lambda: value)

    async def send_json(self, value):
        self.sent.append(value)
        if self.stall_send:
            await asyncio.Event().wait()
        if value["command"] == "auth" and self.auth:
            self.incoming.put_nowait({"message_id": value["message_id"], "result": {}})
        elif value["command"] != "auth":
            self.command_sent.set()

    async def close(self):
        self.close_started.set()
        try:
            if self.stall_close:
                await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.close_cancelled = True
            raise
        finally:
            self.closed = True


class ConnectionRecoveryTests(IsolatedAsyncioTestCase):
    def setUp(self):
        namespace["asyncio"] = asyncio
        namespace["_CONNECT_TIMEOUT"] = .02
        namespace["_HANDSHAKE_TIMEOUT"] = .02
        namespace["_CLOSE_TIMEOUT"] = .02
        namespace["_LOGGER"] = logging.getLogger("homeii.tests.connection")
        namespace["_LOGGER"].disabled = True

    def client(self, sockets):
        session = SimpleNamespace(ws_connect=AsyncMock(side_effect=sockets))
        client = Client(session, lambda _: None)
        client._base_urls = ["http://first", "http://second"]
        client._base_url = client._base_urls[0]
        client._token = "test-token"
        client._generation = 1
        return client

    async def assert_handshake_timeout(self, socket):
        client = self.client([socket])
        try:
            with self.assertRaisesRegex(RuntimeError, "handshake timed out"):
                await asyncio.wait_for(client._connect_and_listen(1), .3)
            self.assertFalse(client._authenticated)
            self.assertFalse(client._ready_event.is_set())
        finally:
            await client._close_ws()
        return client

    async def test_connect_stall_expires_instead_of_pinning_the_retry_loop(self):
        client = self.client([])
        cancelled = asyncio.Event()
        async def stalled_connect(*_, **__):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        client._session.ws_connect.side_effect = stalled_connect
        with self.assertRaisesRegex(RuntimeError, "connect timed out"):
            await asyncio.wait_for(client._connect_and_listen(1), .3)
        self.assertTrue(cancelled.is_set())
        self.assertIsNone(client._ws)

    async def test_silent_greeting_expires(self):
        await self.assert_handshake_timeout(Socket(greeting=False))

    async def test_unrelated_auth_events_do_not_extend_the_handshake_deadline(self):
        socket = Socket(auth=False, flood=True)
        client = await self.assert_handshake_timeout(socket)
        self.assertGreater(client._event_count, 0)
        self.assertEqual([item["command"] for item in socket.sent], ["auth"])

    async def test_stalled_auth_write_expires(self):
        await self.assert_handshake_timeout(Socket(stall_send=True))

    async def test_successful_handshake_removes_deadline_from_idle_event_listener(self):
        client = self.client([Socket()])
        task = asyncio.create_task(client._connect_and_listen(1))
        try:
            await asyncio.wait_for(client._ready_event.wait(), .3)
            await asyncio.sleep(.04)
            self.assertFalse(task.done(), "An authenticated idle socket has no handshake deadline")
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await client._close_ws()

    async def test_stalled_first_server_is_closed_before_connecting_to_next_url(self):
        first, second = Socket(greeting=False), Socket()
        client = self.client([first, second])
        sleeps = []
        async def retry_sleep(delay):
            sleeps.append(delay)
            await asyncio.sleep(0)
        namespace["asyncio"] = SimpleNamespace(**{name: getattr(asyncio, name) for name in dir(asyncio) if name != "sleep"}, sleep=retry_sleep)
        task = asyncio.create_task(client._run(1))
        try:
            await asyncio.wait_for(client._ready_event.wait(), .3)
            self.assertTrue(first.closed)
            self.assertEqual([call.args[0] for call in client._session.ws_connect.call_args_list], ["ws://first/ws", "ws://second/ws"])
            self.assertEqual(sleeps, [1])
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def test_pending_commands_fail_before_a_stalled_close_and_cleanup_is_bounded(self):
        client = self.client([])
        socket = Socket(stall_close=True)
        client._ws = socket
        future = asyncio.get_running_loop().create_future()
        client._pending_commands["request"] = future
        client._partial_results["request"] = ["partial"]
        task = asyncio.create_task(client._close_ws())
        try:
            await asyncio.wait_for(socket.close_started.wait(), .3)
            self.assertTrue(future.done(), "Pending commands must fail before waiting for network close")
            self.assertFalse(client._pending_commands)
            self.assertFalse(client._partial_results)
            await asyncio.wait_for(task, .3)
            self.assertTrue(socket.close_cancelled)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            if future.done():
                future.exception()

    async def test_cancel_during_close_keeps_pending_commands_and_readiness_cleared(self):
        client = self.client([])
        socket = Socket(stall_close=True)
        client._ws = socket
        client._ready_event.set()
        client._authenticated = True
        future = asyncio.get_running_loop().create_future()
        client._pending_commands["request"] = future
        client._partial_results["request"] = ["partial"]
        task = asyncio.create_task(client._close_ws())
        await asyncio.wait_for(socket.close_started.wait(), .3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(client._ready_event.is_set())
        self.assertFalse(client._authenticated)
        self.assertIsNone(client._ws)
        self.assertFalse(client._pending_commands)
        self.assertFalse(client._partial_results)
        self.assertIsInstance(future.exception(), RuntimeError)

    async def test_disconnect_rejects_pending_mutation_without_replaying_on_reconnect(self):
        first, second = Socket(), Socket()
        client = self.client([first, second])
        reconnected = asyncio.Event()
        def on_message(message):
            if message.get("kind") == "connection" and message["connection"]["authenticated"] and message["connection"]["active_url_index"] == 1:
                reconnected.set()
        client._on_message = on_message
        async def retry_sleep(_):
            await asyncio.sleep(0)
        namespace["asyncio"] = SimpleNamespace(**{name: getattr(asyncio, name) for name in dir(asyncio) if name != "sleep"}, sleep=retry_sleep)
        task = asyncio.create_task(client._run(1))
        command = None
        try:
            await asyncio.wait_for(client._ready_event.wait(), .3)
            command = asyncio.create_task(client.async_command("player_queues/play_media", {"media": ["library://track/1"]}))
            await asyncio.wait_for(first.command_sent.wait(), .3)
            first.incoming.put_nowait("disconnect")
            with self.assertRaisesRegex(RuntimeError, "disconnected") as caught:
                await asyncio.wait_for(command, .3)
            self.assertTrue(caught.exception.uncertain)
            await asyncio.wait_for(reconnected.wait(), .3)
            self.assertEqual([item["command"] for item in first.sent], ["auth", "player_queues/play_media"])
            self.assertEqual([item["command"] for item in second.sent], ["auth"])
            self.assertFalse(client._pending_commands)
            self.assertFalse(client._partial_results)
        finally:
            if command and not command.done():
                command.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await command
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def test_transport_write_failure_is_uncertain_after_dispatch_attempt(self):
        socket = Socket(greeting=False)
        client = self.client([])
        client._ws = socket
        client._authenticated = True
        socket.send_json = AsyncMock(side_effect=ConnectionResetError("connection reset during write"))
        with self.assertRaisesRegex(RuntimeError, "connection reset") as caught:
            await client.async_command("players/cmd/play_announcement")
        self.assertTrue(caught.exception.uncertain)
        self.assertFalse(client._pending_commands)

    async def test_disconnect_before_dispatch_is_certain(self):
        socket = Socket(greeting=False)
        client = self.client([])
        client._ws = socket
        client._authenticated = True
        await client._send_lock.acquire()
        command = asyncio.create_task(client.async_command("players/cmd/play_announcement"))
        await asyncio.sleep(0)
        self.assertTrue(client._pending_commands)
        await client._close_ws()
        client._send_lock.release()
        with self.assertRaises(RuntimeError) as caught:
            await command
        self.assertFalse(caught.exception.uncertain)
        self.assertEqual(socket.sent, [])

    async def test_explicit_server_rejection_is_certain_with_or_without_error_code(self):
        for rejection in ({"error_code": 22, "details": "denied"}, {"error": "invalid request"}):
            socket = Socket(greeting=False)
            client = self.client([])
            client._ws = socket
            client._authenticated = True
            async def respond(payload):
                client._dispatch_command_response({"message_id": payload["message_id"], **rejection})
            socket.send_json = respond
            with self.assertRaises(RuntimeError) as caught:
                await client.async_command("players/cmd/play_announcement")
            self.assertFalse(caught.exception.uncertain)
            self.assertEqual(caught.exception.ma_error_code, rejection.get("error_code"))

    async def test_sent_announcement_disconnect_remains_unconfirmed_through_runtime(self):
        runtime_source = SOURCE.with_name("runtime.py")
        parsed = ast.parse(runtime_source.read_text(encoding="utf-8"))
        cls = next(n for n in parsed.body if isinstance(n, ast.ClassDef) and n.name == "HomeiiFlowRuntime")
        names = {"async_send_announcement", "async_music_assistant_command", "_music_assistant_command_allowed", "_music_assistant_command_cacheable"}
        cls.body = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
        ns = {"asyncio": asyncio, "time": time, "HomeiiFlowServiceUnavailable": RuntimeError, "DEFAULT_PROFILE_ID": "default", "_utc_iso": lambda: "now"}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), cls], type_ignores=[])), str(runtime_source), "exec"), ns)
        runtime = ns["HomeiiFlowRuntime"]()
        socket = Socket(greeting=False)
        client = self.client([])
        client._ws = socket
        client._authenticated = True
        runtime._music_assistant_client = client
        runtime._ma_http_health = {}
        runtime.hass = SimpleNamespace(states=SimpleNamespace(get=lambda _: None))
        runtime._announcement_targets = lambda p: p["players"]
        runtime._resolve_ma_player_id = lambda value: value
        runtime.async_record_announcement = AsyncMock(return_value={"announcement": {}})
        runtime.async_record_activity = AsyncMock()
        task = asyncio.create_task(runtime.async_send_announcement({"players": ["kitchen"], "message": "https://example.test/clip.mp3"}))
        await asyncio.wait_for(socket.command_sent.wait(), .3)
        await client._close_ws()
        result = await asyncio.wait_for(task, .3)
        self.assertEqual(result["status"], "unconfirmed")
        self.assertIsNone(result["ok"])
        self.assertEqual(result["results"][0]["status"], "unconfirmed")
        self.assertEqual(len(socket.sent), 1)
        self.assertEqual(runtime.async_record_activity.call_args.args[0], "announcement_unconfirmed")

    async def test_reconnect_delay_resets_after_a_healthy_session_but_not_auth_flaps(self):
        client = self.client([])
        sleeps = []
        attempts = 0
        async def connect(_):
            nonlocal attempts
            attempts += 1
            client._authenticated = attempts > 5
            client._authenticated_at = time.monotonic() - (60 if attempts == 7 else 0)
            if attempts == 8:
                client._generation += 1
            raise RuntimeError("controlled disconnect")
        async def retry_sleep(delay):
            sleeps.append(delay)
        client._connect_and_listen = connect
        namespace["asyncio"] = SimpleNamespace(**{name: getattr(asyncio, name) for name in dir(asyncio) if name != "sleep"}, sleep=retry_sleep)
        await client._run(1)
        self.assertEqual(sleeps, [1, 2, 4, 8, 16, 30, 1])
