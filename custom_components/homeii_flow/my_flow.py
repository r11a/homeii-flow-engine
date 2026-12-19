"""On-demand account mixes and optional, bounded room listening history."""
from __future__ import annotations

import asyncio
import random
import re
from collections import Counter
from datetime import timedelta

TRACK = re.compile(r"[\w.-]+://track/[^?#\s]{1,400}$")


def track(row):
    if not isinstance(row, dict):
        return None
    item = row.get("item") or row
    if not isinstance(item, dict) or item.get("available") is False:
        return None
    uri = str(item.get("uri") or "")
    if not uri and item.get("item_id") is not None and item.get("provider"):
        uri = f"{item['provider']}://{item.get('media_type', 'track')}/{item['item_id']}"
    if not TRACK.fullmatch(uri) or uri.startswith(("http:", "https:", "file:")):
        return None
    image = item.get("homeii_artwork_url") or item.get("image_url") or item.get("image")
    artist = item.get("artist") or ", ".join(str(a.get("name") or "") for a in
                                               item.get("artists") or [] if isinstance(a, dict))
    return {"uri": uri, "media_type": "track", "name": str(item.get("name") or item.get("title") or uri),
            "artist": artist if isinstance(artist, str) else "", "image": image if isinstance(image, (dict, str)) else ""}


def observe(runtime, playing, now):
    """Use the existing 30-second tick. Never log a transient, buffering or paused item."""
    rooms = runtime._storage.get("my_flow_rooms")
    if not rooms:
        return
    current = {}
    previous = getattr(runtime, "_my_flow_observed", {})
    today = now.date().isoformat()
    cutoff = (now.date() - timedelta(days=89)).isoformat()
    for player in playing:
        entity = player.get("entity_id")
        if entity not in rooms or player.get("state") != "playing":
            continue
        attrs = player.get("attributes") or {}
        uri = str(player.get("media_content_id") or attrs.get("media_content_id") or "")
        if not TRACK.fullmatch(uri) or uri.startswith(("file:", "http:", "https:")):
            continue
        key = (entity, uri)
        start, recorded = previous.get(key, (now, False))
        if not recorded and (now-start).total_seconds() > 75:
            start = now
        if not recorded and (now-start).total_seconds() >= 25:
            row = {"uri": uri, "name": str(attrs.get("media_title") or player.get("media_title") or uri)[:160],
                   "artist": str(attrs.get("media_artist") or player.get("media_artist") or "")[:100],
                   "day": today, "hour": now.hour}
            rooms[entity] = [row, *rooms[entity][:499]]
            runtime._playback_stats_dirty = True
            recorded = True
        current[key] = (start, recorded)
    runtime._my_flow_observed = current
    for entity, rows in rooms.items():
        if rows and rows[-1]["day"] < cutoff:
            rooms[entity] = [r for r in rows if r["day"] >= cutoff]
            runtime._playback_stats_dirty = True


def summary(days, now, allowed):
    """Rolling week of player minutes, including simultaneous players."""
    totals = Counter()
    series = []
    for offset in reversed(range(14)):
        date = (now.date()-timedelta(days=offset)).isoformat()
        players = days.get(date, {}).get("players", {})
        seconds = 0
        for entity, data in players.items():
            if not allowed(entity):
                continue
            duration = max(0, float(data.get("total_seconds") or 0))
            seconds += duration
            if offset < 7:
                totals[entity] += duration
        series.append({"date": date, "minutes": round(seconds/60, 1)})
    return {"days": series[-7:], "previous": round(sum(d["minutes"] for d in series[:7]), 1),
            "rooms": [{"entity_id": k, "minutes": round(v/60, 1)} for k,v in totals.most_common(5) if v]}


def build_mixes(sources, room, today):
    catalog = {}
    def ids(rows):
        result = []
        for row in rows:
            item = track(row)
            if item:
                uri = item["uri"]
                catalog.setdefault(uri, item)
                result.append(uri)
        return list(dict.fromkeys(result))

    def ranked(rows):
        counts = Counter(r["uri"] for r in rows)
        return sorted(ids(rows), key=lambda uri: -counts[uri])

    library = ids(sources.get("library", []))
    recent = ids(sources.get("recent", []))
    top = ids(sources.get("top", []))
    classics = ids(sources.get("classics", []))
    favorites = ids(sources.get("favorites", []))
    seen = set(recent + top)
    mixes = {}
    def add(name, items):
        if items:
            mixes[name] = items[:24]

    add("repeat", top)
    add("recent", recent)
    if "recent" in sources:
        add("forgotten", [u for u in favorites if u not in seen])
        add("rediscover", [u for u in classics if u not in seen and u not in favorites])
    fresh = [u for u in library if u not in seen and u not in favorites]
    add("fresh", fresh)
    add("favorites", favorites)
    pool = list(dict.fromkeys(top+favorites+library+recent))
    random.Random(today).shuffle(pool)
    if len(pool) >= 3:
        add("surprise", pool)
    if room:
        add("room", ranked(room))
        add("morning", ranked([r for r in room if 5 <= r["hour"] < 12]))
        add("night", ranked([r for r in room if r["hour"] >= 19 or r["hour"] < 5]))
    selected = list(dict.fromkeys(u for group in mixes.values() for u in group))
    indexes = {uri:i for i,uri in enumerate(selected)}
    return {"tracks": [catalog[u] for u in selected],
            "mixes": {k:[indexes[u] for u in group] for k,group in mixes.items()}}


async def dashboard(runtime, now, profile, entity, allowed, timezone, admin):
    caps = getattr(runtime, "_ma_capabilities", None)
    if not caps and hasattr(runtime, "async_ma_capabilities"):
        try:
            async with asyncio.timeout(3):
                caps = await runtime.async_ma_capabilities()
        except Exception:
            caps = {}
    commands = (caps or {}).get("commands", {})
    sources = {}
    failed = []
    async def load(key, command=None, **args):
        if command:
            cap = commands.get(command) or {}
            if not cap.get("available") or cap.get("permitted") is False:
                return
        try:
            async with asyncio.timeout(9):
                if command:
                    result = await runtime.async_music_assistant_command({"command": command, "args": args})
                    rows = result.get("data")
                else:
                    result = await runtime.async_get_library({"media_type":"track", "limit":80,
                        "compact":True, "profile_id":profile, "order_by":"random", **args})
                    rows = result.get("items")
                if isinstance(rows, list):
                    sources[key] = rows
                else:
                    failed.append(key)
        except Exception:
            failed.append(key)

    await asyncio.gather(
        load("library"), load("favorites", favorite=True),
        load("recent", "statistics/play_history", media_types=["track"], limit=80),
        load("top", "statistics/top_items", media_type="track", period="month", timezone=timezone, limit=24),
        load("classics", "statistics/top_items", media_type="track", period="all_time", timezone=timezone, limit=80))
    rooms = runtime._storage.get("my_flow_rooms", {})
    room = rooms.get(entity, []) if admin else []
    return {**summary(runtime._storage.get("playback_stats", {}).get("days", {}), now, allowed),
            **build_mixes(sources, room, now.date().isoformat()), "partial": bool(failed),
            "tracking": entity in rooms if admin and entity else None, "entity": entity}
