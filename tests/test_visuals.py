"""Regression tests for the optional MA visual transport."""
import asyncio
import base64
import sys
import time
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import WSMsgType

MODULE = runpy.run_path(str(Path(__file__).parents[1] / "custom_components/homeii_flow/visuals.py"))


class VisualTests(unittest.IsolatedAsyncioTestCase):
    async def test_replayed_audio_waits_for_clock_and_never_crosses_a_clear(self):
        stream = MODULE["stream_frames"]
        now = int(time.monotonic() * 1e6)
        def wave(stamp, value):
            return SimpleNamespace(type=WSMsgType.BINARY,
                data=b"\x16" + stamp.to_bytes(8, "big") + bytes([value]) * 1024)
        def message(kind, **payload):
            return SimpleNamespace(type=WSMsgType.TEXT, json=lambda: {"type":kind,"payload":payload})
        incoming = [
            wave(now, 0), message("stream/clear"), wave(now - 900000, 2),
            wave(now, 151), wave(now, 152), wave(now + 75000, 160),
            message("server/time", client_transmitted=now, server_received=now),
            wave(now + 900000, 172),
        ]
        sent = []
        async def receive(**kwargs):
            if incoming:
                return incoming.pop(0)
            await asyncio.sleep(.16)
            return SimpleNamespace(type=WSMsgType.CLOSED)
        ws = SimpleNamespace(receive=receive, send_json=AsyncMock())
        socket = AsyncMock()
        socket.__aenter__.return_value = ws
        client = SimpleNamespace(_generation=1, _base_url="http://example.invalid", _token="mock",
            snapshot=lambda: {"authenticated":True}, _session=SimpleNamespace(ws_connect=lambda *a, **k:socket))
        with patch.dict(stream.__globals__, {"__package__":"mock_flow"}), patch.dict(sys.modules,
                {"mock_flow.ma_client": SimpleNamespace(_websocket_url=lambda _: "ws://example.invalid/ws")}):
            await stream(client, "room", sent.append, lambda:True)
        self.assertEqual(sent, [{"clear":True}, {"wave":[23]*64}, {"wave":[32]*64}])

    def test_binary_protocol(self):
        decode = MODULE["decode_frame"]
        stamp = (987654321).to_bytes(8, "big")
        samples = bytes([128, 246, 3, 128] * 256)
        data = bytes([22]) + stamp + samples
        self.assertEqual(decode(data), (987654321, {"wave": [-125] * 64}))
        self.assertEqual(base64.b64decode(decode(data, True)[1]["samples"]), samples)
        self.assertIsNone(decode(data[:-1]))
        self.assertIsNone(decode(b""))
        self.assertEqual(decode(bytes([17])+stamp+b"\1")[1], {"beat": True, "down": True})

    async def test_displays(self):
        command = MODULE["display_command"]
        call = AsyncMock(return_value=[{"dashboard_id":"tv","name":"Room","secret":"unused",
                                        "supported_types":["party","now_playing","other"]}])
        commands = {"dashboard/"+key:{"available":True} for key in ["dashboards","show","hide"]}
        runtime = SimpleNamespace(_music_assistant_client=SimpleNamespace(async_command=call),
                                  async_ma_capabilities=AsyncMock(return_value={"commands":commands}))
        self.assertEqual(await command(runtime, "list", "", "", ""),
                         [{"id":"tv","name":"Room","modes":["party","now_playing"]}])
        await command(runtime, "show", "tv", "now_playing", "room")
        call.assert_called_with("dashboard/show", {"dashboard_id":"tv","dashboard":"now_playing","player_id":"room"}, timeout=12)
        await command(runtime, "show", "tv", "party", "room")
        call.assert_called_with("dashboard/show", {"dashboard_id":"tv","dashboard":"party"}, timeout=12)
        commands["dashboard/show"]["permitted"]=False
        with self.assertRaises(PermissionError):
            await command(runtime,"show","tv","party","room")
        with self.assertRaises(ValueError):
            await command(runtime,"show","tv","now_playing","")
        self.assertEqual(call.await_count, 3)
        await command(runtime,"hide","tv","","")
        call.assert_called_with("dashboard/hide", {"dashboard_id":"tv"}, timeout=12)
        with self.assertRaises(ValueError):
            await command(runtime, "show", "tv", "invalid", "room")
