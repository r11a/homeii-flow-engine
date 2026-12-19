"""Per-listener visual samples. Never forward authentication or raw MA messages."""
from __future__ import annotations

import asyncio
import base64
import time
from typing import Any

from aiohttp import WSMsgType


def decode_frame(data: bytes, full=False) -> tuple[int, dict] | None:
    if len(data) == 1033 and data[0] == 22:
        # Preserve peaks of both polarities at a bounded HA message size.
        if full:
            result = {"samples": base64.b64encode(data[9:]).decode("ascii")}
        else:
            result = {"wave": [max(data[i:i+16], key=lambda x: abs(x-128))-128
                               for i in range(9, 1033, 16)]}
    elif len(data) == 10 and data[0] == 17:
        result = {"beat": True, "down": bool(data[9] & 1)}
    else:
        return None
    return int.from_bytes(data[1:9], "big", signed=True), result


async def stream_frames(client, player: str, emit, valid, full=False):
    """Follow the active MA transport. Schedule buffered frames on its clock."""
    from .ma_client import _websocket_url

    generation = client._generation
    url = _websocket_url(client._base_url).removesuffix("/ws") + "/milkdrop_visualizer"
    if not player or not client._token or not client.snapshot().get("authenticated"):
        raise ValueError("No active connection")
    loop = asyncio.get_running_loop()
    pending = set()
    # MA replays buffered waveform and beat packets before answering client/time.
    replay = []
    last = {}
    offset = None

    def send(frame):
        if generation == client._generation and valid():
            emit(frame)

    def schedule(delay, frame):
        def deliver():
            pending.discard(handle)
            send(frame)
        handle = loop.call_later(delay, deliver)
        pending.add(handle)

    def clear():
        replay.clear()
        for handle in pending:
            handle.cancel()
        pending.clear()
        last.clear()

    def enqueue(stamp, frame):
        key = "beat" if "beat" in frame else "wave"
        delay = stamp / 1e6 + offset - time.monotonic()
        if delay < -.35 or delay > 12 or len(pending) >= 300:
            return
        if stamp - last.get(key, -1000000) < 50000:
            return
        last[key] = stamp
        schedule(max(0, delay), frame)

    try:
        async with client._session.ws_connect(url, params={"player": player},
                                               heartbeat=25, max_msg_size=65536) as ws:
            await ws.send_json({"type":"auth","token":client._token})
            ping = 0
            while generation == client._generation and valid():
                now = time.monotonic()
                if now >= ping:
                    await ws.send_json({"type":"client/time","payload":{"client_transmitted":int(now*1e6)}})
                    ping = now + 30
                try:
                    message = await ws.receive(timeout=3)
                except TimeoutError:
                    continue
                if message.type == WSMsgType.TEXT:
                    obj = message.json()
                    kind = obj.get("type")
                    payload = obj.get("payload") or {}
                    if kind == "server/time":
                        offset = (time.monotonic() + payload["client_transmitted"]/1e6)/2 - payload["server_received"]/1e6
                        # Start with the newest past sample per type rather than
                        # sending a burst of obsolete frames to the WebView.
                        if replay:
                            clock = (time.monotonic() - offset) * 1e6
                            recent = {}
                            for stamp, frame in replay:
                                kind_id = "beat" in frame
                                if stamp <= clock and (kind_id not in recent or stamp > recent[kind_id][0]):
                                    recent[kind_id] = (stamp, frame)
                            for sample in recent.values():
                                enqueue(*sample)
                            for stamp, frame in replay:
                                if stamp > clock:
                                    enqueue(stamp, frame)
                            replay.clear()
                    elif kind in ("stream/clear","stream/end","stream/start"):
                        clear()
                        send({"clear":True})
                    elif kind == "color":
                        for rgb in payload.values():
                            if isinstance(rgb,list) and len(rgb)==3 and all(type(v) is int and 0<=v<=255 for v in rgb):
                                send({"color":rgb})
                                break
                    elif kind == "error":
                        break
                elif message.type == WSMsgType.BINARY:
                    parsed = decode_frame(message.data, full)
                    if not parsed:
                        continue
                    if offset is None:
                        if len(replay) < 300:
                            replay.append(parsed)
                    else:
                        enqueue(*parsed)
                else:
                    break
    finally:
        clear()


async def display_command(runtime, action: str, target: str, mode: str, player: str) -> Any:
    """Keep viewer keys and session URLs on the server."""
    client = runtime._music_assistant_client
    caps = await runtime.async_ma_capabilities()
    async def call(name, args):
        spec = caps.get("commands", {}).get(name)
        if not spec or not spec.get("available") or spec.get("permitted") is False:
            raise PermissionError(name)
        return await client.async_command(name, args, timeout=12)
    if action == "list":
        devices = await call("dashboard/dashboards", {})
        return [{"id":d["dashboard_id"],"name":d.get("name") or d["dashboard_id"],
                 "modes":[m for m in d.get("supported_types",[]) if m in ("now_playing","party")]}
                for d in devices if isinstance(d,dict) and d.get("dashboard_id")]
    if not target:
        raise ValueError("Missing display")
    args = {"dashboard_id":target}
    if action == "show" and mode in ("now_playing","party"):
        args["dashboard"] = mode
        if mode == "now_playing":
            if not player:
                raise ValueError("Missing player")
            args["player_id"] = player
        await call("dashboard/show", args)
    elif action == "hide":
        await call("dashboard/hide", args)
    else:
        raise ValueError("Unknown action")
    return {"ok":True}
