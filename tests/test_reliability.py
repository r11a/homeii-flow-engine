"""Execute real Engine methods with fake MA/HA boundaries, without installing HA.

These tests cover adapter behavior, not a running HA integration or real speakers.
"""
from __future__ import annotations

import ast
import asyncio
import copy
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "custom_components/homeii_flow/runtime.py"
if not SOURCE.exists():
    SOURCE = Path(__file__).with_name("runtime.py")
tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
helpers = {"_dict_first", "_clean_string", "_safe_list", "_maybe_number", "_first_non_empty", "_safe_id_part", "_utc_iso", "_playback_snapshot_changed"}
methods = {"_music_assistant_command_allowed", "_music_assistant_command_cacheable", "_music_assistant_command_cache_key", "async_music_assistant_command", "cached_stats", "stats", "_ha_entity_for_ma_player", "_normalize_ma_player", "_player_readiness", "async_players_snapshot", "async_play_media", "_try_music_queue_command_bridge", "normalize_queue_response", "_queue_payload_root", "_queue_payload_items", "_queue_payload_expected_count", "_resolve_ma_player_id", "is_music_assistant_player"}
methods.update({"_media_type_command_roots", "_music_library_command_attempts", "_try_music_library_command_bridge", "_library_cache_entry", "_library_response", "async_get_library"})
methods.update({"async_transfer_queue", "async_player_command"})
methods.update({"async_now_playing_snapshot", "async_get_queue", "_read_players_snapshot", "_read_now_playing", "_share_snapshot_read"})
methods.add("_compact_queue_snapshot")
methods.update({"_async_execute_play_media", "_async_verify_playback_result"})
methods.update({"normalize_media_item", "_mark_library_cache_stale", "_mark_media_command_cache_stale"})
methods.update({"_artwork_source_candidates", "_looks_like_artwork_source", "_normalize_artwork_source"})
helpers.add("_append_unique")
nodes = [ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)]
nodes.extend(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in helpers)
runtime_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "HomeiiFlowRuntime")
runtime_class.decorator_list = []
runtime_class.body = [node for node in runtime_class.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in methods]
nodes.append(runtime_class)
registry = SimpleNamespace(entities={}, async_get=lambda _: None)
namespace = {"time": time, "DEFAULT_PROFILE_ID": "default", "asyncio": asyncio, "copy": copy, "Any": Any, "datetime": datetime, "UTC": UTC,
             "HomeiiFlowServiceUnavailable": RuntimeError, "er": SimpleNamespace(async_get=lambda _: registry)}
namespace["quote"] = quote
exec((ROOT / "custom_components/homeii_flow/ma_capabilities.py").read_text(encoding="utf-8"), namespace)
exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(SOURCE), "exec"), namespace)
exec((ROOT / "custom_components/homeii_flow/player_timing.py").read_text(encoding="utf-8"), namespace)
exec((ROOT / "custom_components/homeii_flow/playback_requests.py").read_text(encoding="utf-8"), namespace)
Runtime = namespace["HomeiiFlowRuntime"]

def init_reads(runtime):
    runtime._snapshot_reads = {}
    runtime._snapshot_revisions = {"players": 1, "queue": 1}
    runtime._media_cache_metrics = defaultdict(int)
    runtime.hass = SimpleNamespace(async_create_task=asyncio.create_task)

Runtime.__init__ = init_reads


class ReliabilityTests(unittest.IsolatedAsyncioTestCase):
    def test_rc1_bridge_admits_scoped_media_actions_without_server_admin(self):
        for command in ("music/remove_bookmark", "music/playlists/remove_playlist_tracks", "music/playlists/move_playlist_tracks", "providers/invoke_menu_action", "smart_playlists/list", "smart_playlists/create"):
            self.assertTrue(Runtime._music_assistant_command_allowed(command), command)
        for command in ("auth/user/delete", "config/providers/save", "logging/get", "music/remove_provider_mapping"):
            self.assertFalse(Runtime._music_assistant_command_allowed(command), command)

    def test_dislike_is_not_changed_to_like_by_library_membership(self):
        runtime = Runtime()
        runtime._media_artists_text = lambda _: ""
        runtime._proxied_artwork_url = lambda *_: ""
        for favorite in (False, None):
            item = runtime.normalize_media_item({"media_item": {"uri": "library://track/8", "favorite": favorite, "in_library": True}})
            self.assertIs(item["favorite"], favorite)
            self.assertTrue(item["in_library"])

    async def test_playlist_write_expires_stale_detail_pages_before_readback(self):
        runtime = Runtime()
        runtime.hass = SimpleNamespace(async_create_task=asyncio.create_task)
        runtime._music_assistant_client = SimpleNamespace(snapshot=lambda: {"configured": True}, async_command=AsyncMock(return_value=None))
        runtime._ma_http_health = {}
        runtime._library_cache = {}
        runtime._media_command_cache = {"page": {"fresh_until": 100, "stale_until": 9999999999}}
        runtime._media_command_inflight = {}
        runtime._schedule_media_cache_save = Mock()
        runtime.decorate_artwork_urls = lambda value: value
        await runtime.async_music_assistant_command({"command": "music/playlists/move_playlist_track", "args": {"db_playlist_id": "1", "from_position": 1, "to_position": 3, "uri": "library://track/8"}})
        self.assertFalse(runtime._media_command_cache, "Pre-edit detail pages must not be persisted for reuse after restart")

    async def test_endless_mix_starts_on_active_group_queue_and_requires_playback_change(self):
        runtime = Runtime()
        runtime._player_readiness = lambda _: {"ready": True}
        runtime._resolve_ma_player_id = lambda _: "child"
        runtime._bump_snapshot_revision = Mock()
        for kind in ("artist", "album", "track", "playlist", "genre"):
            uri = f"radio_playlist://playlist/library://{kind}/42"
            before = {"queue_id":"independent", "state":"playing", "current_item":{"queue_item_id":"old"}}
            after = {**before, "current_item":{"queue_item_id":"new"}}
            call = runtime.async_music_assistant_command = AsyncMock(side_effect=[
                {"data":before}, {}, {"data":before}, {"data":after}])
            result = await runtime._async_execute_play_media({
                "player":"room", "media_id":uri, "media_type":"playlist", "enqueue":"play", "verify_playback":True})
            self.assertTrue(result["verified"])
            self.assertEqual(call.await_count, 4)
            self.assertEqual(call.await_args_list[1].args[0], {"command":"player_queues/play_media",
                "args":{"queue_id":"independent", "media":[uri], "option":"replace", "radio_mode":False}})

    async def test_play_from_here_keeps_parent_sort_duplicate_position_and_fraction(self):
        runtime = Runtime()
        runtime._ma_capabilities = namespace["build_capabilities"]({}, [{"command": "player_queues/play_media", "parameters": [{"name": key} for key in ("start_item", "sort_field", "sort_direction", "start_position")]}], None, None, [], [])
        runtime._player_readiness = lambda _: {"ready": True}
        runtime._resolve_ma_player_id = lambda _: "child"
        runtime._bump_snapshot_revision = Mock()
        runtime.async_music_assistant_command = AsyncMock(return_value={"data": {"queue_id": "leader"}})
        start = {"uri": "library://track/8", "position": 18}
        await runtime._async_execute_play_media({"player": "child", "media_id": "library://playlist/4", "start_item": start, "sort_field": "position", "sort_direction": "desc", "start_position": 0.25, "radio_mode": True, "enqueue": "shuffle"})
        self.assertEqual(runtime.async_music_assistant_command.await_count, 2)
        self.assertEqual(runtime.async_music_assistant_command.call_args.args[0]["args"], {"queue_id": "leader", "media": ["library://playlist/4"], "option": "replace", "radio_mode": True, "start_item": start, "sort_field": "position", "sort_direction": "desc", "start_position": 0.25})

    def test_queue_capability_missing_is_unknown_and_explicit_false_preserved(self):
        runtime = Runtime()
        runtime.normalize_media_item = lambda value, **_: value
        runtime.decorate_artwork_urls = lambda value: value
        runtime._queue_item_from_player = lambda _: None
        for value in (False, True, None):
            raw = {"queue_id": "q", "items": [], "crossfade_enabled": True}
            if value is not None:
                raw["crossfade_available"] = value
            normalized = runtime.normalize_queue_response(raw)
            self.assertIs(normalized.get("crossfade_available"), value)

    def test_compact_queue_preserves_chapters_and_bookmark_copy_without_credentials(self):
        result = Runtime._compact_queue_snapshot({"normalized": {"current_item": {"media_item": {
            "media_type": "audiobook", "resume_position_ms": 2550,
            "metadata": {"chapters": [{"chapter_id": 2, "name": "Chapter", "start": 2.5, "end": 9.7}], "description": "large"},
            "provider_mappings": [{"provider_instance": "books--1", "provider_domain": "books", "item_id": "copy", "available": True, "in_library": True, "details": "secret"}],
        }}}})["normalized"]["current_item"]["media_item"]
        self.assertEqual(result["metadata"]["chapters"][0]["start"], 2.5)
        self.assertEqual(result["provider_mappings"][0]["provider_instance"], "books--1")
        self.assertNotIn("secret", repr(result))

    async def test_permission_or_rate_limit_never_becomes_empty_library_results(self):
        runtime = Runtime()
        for code in (22, 25):
            error = RuntimeError("denied")
            error.ma_error_code = code
            runtime.async_music_assistant_command = AsyncMock(side_effect=error)
            with self.assertRaisesRegex(RuntimeError, "denied"):
                await runtime._try_music_library_command_bridge(media_type="track", limit=50, offset=0, order_by="name", profile_id="default")
            self.assertEqual(runtime.async_music_assistant_command.await_count, 1)

    def test_spotify_artwork_prefers_music_assistant_proxy(self):
        runtime = Runtime()
        image = {
            "type": "thumb",
            "provider": "spotify--account",
            "path": "https://i.scdn.co/image/cover",
            "remotely_accessible": True,
            "proxy_id": "a" * 64,
        }
        proxy = "/imageproxy/" + image["proxy_id"]
        self.assertEqual(runtime._artwork_source_candidates({"image": image}), [proxy, image["path"]])
        self.assertEqual(runtime._artwork_source_candidates({"image": {**image, "proxy_id": ""}}), [image["path"]])
        self.assertEqual(runtime._artwork_source_candidates({"image": {**image, "provider": "radiobrowser", "path": "https://example.com/logo.png"}}), ["https://example.com/logo.png", proxy])

    def test_library_filter_and_typed_sort_reach_music_assistant(self):
        runtime = Runtime()
        runtime._ma_capabilities = namespace["build_capabilities"]({}, [{"command": "music/artists/library_items", "parameters": [{"name": key} for key in ("sort_field", "sort_direction")]}], None, None, [], [])
        attempts = runtime._music_library_command_attempts(
            media_type="artist", limit=50, offset=100, order_by="name",
            sort_field="name", sort_direction="desc", album_artists_only=True,
        )
        self.assertEqual(attempts[0]["command"], "music/artists/library_items")
        self.assertEqual(attempts[0]["payloads"][0], {
            "limit": 50, "offset": 100, "sort_field": "name",
            "sort_direction": "desc", "album_artists_only": True,
        })

    async def test_transfer_preserves_pause_and_honors_overrides(self):
        for state, override, expected in (("paused", None, False), ("playing", None, True), ("playing", False, False), ("paused", True, True)):
            r = self.runtime
            async def command(request):
                return {"data": {"queue_id": request["args"].get("player_id"), "state": state}}
            r.async_music_assistant_command = AsyncMock(side_effect=command)
            payload = {"source_player": "a", "target_player": "b"}
            if override is not None:
                payload["auto_play"] = override
            result = await r.async_transfer_queue(payload)
            self.assertIs(result["auto_play"], expected)
            self.assertIs(r.async_music_assistant_command.call_args.args[0]["args"]["auto_play"], expected)

    def test_group_level_is_distinct_and_autoplay_origin_survives_compaction(self):
        r = self.runtime
        player = r._normalize_ma_player({"player_id": "leader", "volume_level": 1, "group_volume": 64})
        self.assertEqual(player["volume_level"], .01)
        self.assertEqual(player["attributes"]["group_volume"], .64)
        del r.normalize_media_item
        r._media_artists_text = lambda _: ""
        r._proxied_artwork_url = lambda *_: ""
        queue = r.normalize_queue_response({"current_index": 0, "items": [
            {"queue_item_id": "auto", "name": "Track", "added_by_autoplay": True},
            {"queue_item_id": "user", "name": "Track", "added_by_autoplay": False},
        ]})
        compact = r._compact_queue_snapshot({"normalized": queue})["normalized"]
        self.assertIs(compact["current_item"]["added_by_autoplay"], True)
        self.assertIs(compact["items"][1]["added_by_autoplay"], False)

    async def test_group_controls_target_leader_preserve_limits_and_enforce_role(self):
        r = self.runtime
        r._ma_capabilities = {"discovery": {"commands": True}, "commands": {
            "players/cmd/group_volume": {"parameters": ["player_id", "volume_level"]},
            "players/cmd/group_volume_mute": {"parameters": ["player_id", "muted"]},
        }}
        r._ma_players_by_id["child"] = {"raw_player_id": "child", "synced_to": "leader"}
        r.active_volume_rule_summaries = lambda: []
        r.async_music_assistant_command = AsyncMock(return_value={"data": {"group_members": ["leader", "child"]}})
        payload = {"command": "group_volume", "player": "child", "volume_level": .68}
        await r.async_player_command(payload)
        r.async_music_assistant_command.assert_awaited_once_with({"command": "players/cmd/group_volume", "args": {"player_id": "leader", "volume_level": 68}})
        await r.async_player_command({"command": "group_volume_mute", "player": "child", "is_volume_muted": False})
        self.assertEqual(r.async_music_assistant_command.call_args.args[0], {"command": "players/cmd/group_volume_mute", "args": {"player_id": "leader", "muted": False}})
        r.active_volume_rule_summaries = lambda: [{"player": "child", "max_volume": 31}]
        await r.async_player_command(payload)
        self.assertEqual(r.async_music_assistant_command.call_args.args[0]["args"]["volume_level"], 31)
        await r.async_player_command({**payload, "command": "volume"})
        self.assertEqual(r.async_music_assistant_command.call_args.args[0]["args"], {"player_id": "child", "volume_level": 31})
        r.async_music_assistant_command.reset_mock()
        r._ma_capabilities["commands"]["players/cmd/group_volume"]["permitted"] = False
        with self.assertRaises(ValueError):
            await r.async_player_command(payload)
        r.async_music_assistant_command.assert_not_awaited()

    async def test_play_all_starts_first_then_batches_in_order_with_native_shuffle(self):
        r = self.runtime
        r._ma_capabilities = {"discovery": {"commands": True}, "commands": {
            "player_queues/play_media": {"parameters": ["queue_id", "media", "shuffle"]},
        }}
        r.async_music_assistant_command = AsyncMock(return_value={"data": {"queue_id": "leader"}})
        tail = [f"library://track/{i}" for i in range(1, 135)]
        await r.async_play_media({"player": "child", "media_id": "library://track/0", "enqueue": "shuffle", "append_uris": tail})
        writes = [c.args[0]["args"] for c in r.async_music_assistant_command.call_args_list if c.args[0]["command"] == "player_queues/play_media"]
        self.assertEqual(writes[0], {"queue_id": "leader", "option": "replace", "media": ["library://track/0"], "shuffle": True, "radio_mode": False})
        self.assertEqual(writes[1:], [{"queue_id": "leader", "option": "add", "media": tail[:100]},
                                      {"queue_id": "leader", "option": "add", "media": tail[100:]}])
        self.assertFalse(any(c.args[0]["command"] == "player_queues/shuffle" for c in r.async_music_assistant_command.call_args_list))

    async def test_play_all_stops_when_group_changes_or_new_selection_replaces_it(self):
        for action in ("new_selection", "changed_queue"):
            r = self.runtime
            wait, resume = asyncio.Event(), asyncio.Event()
            async def command(payload):
                if payload["command"] == "player_queues/play_media" and payload["args"]["media"] == ["first"]:
                    wait.set()
                    await resume.wait()
                return {"data": {"queue_id": "new_owner" if action == "changed_queue" and resume.is_set() else "leader"}}
            r.async_music_assistant_command = AsyncMock(side_effect=command)
            first = asyncio.create_task(r.async_play_media({"player": "child", "media_id": "first", "append_uris": ["tail"]}))
            await asyncio.wait_for(wait.wait(), .5)
            if action == "new_selection":
                await r.async_play_media({"player": "leader", "media_id": "replacement"})
            resume.set()
            with self.assertRaises(namespace["PlaybackSuperseded"]):
                await first
            self.assertFalse(any(c.args[0]["args"].get("option") == "add" for c in r.async_music_assistant_command.call_args_list))

    async def test_slow_follower_resolution_cannot_overwrite_a_newer_leader_selection(self):
        r = self.runtime
        started, resume = asyncio.Event(), asyncio.Event()

        async def command(request):
            if request["args"].get("player_id") == "child":
                started.set()
                await resume.wait()
            return {"data": {"queue_id": "leader"}}

        r.async_music_assistant_command = AsyncMock(side_effect=command)
        first = asyncio.create_task(r.async_play_media({"player": "child", "media_id": "old", "append_uris": ["old_tail"]}))
        await asyncio.wait_for(started.wait(), .5)
        await r.async_play_media({"player": "leader", "media_id": "new"})
        resume.set()
        with self.assertRaises(namespace["PlaybackSuperseded"]):
            await first
        self.assertEqual([c.args[0]["args"]["media"] for c in r.async_music_assistant_command.call_args_list
                          if c.args[0]["command"] == "player_queues/play_media"], [["new"]])

    async def test_transfer_reads_source_and_target_queues_concurrently(self):
        runtime = Runtime()
        runtime._resolve_ma_player_id = lambda player: player
        runtime._bump_snapshot_revision = Mock()
        runtime._stats_cache = None
        started = []
        both_started = asyncio.Event()

        async def command(payload):
            if payload["command"] == "player_queues/get_active_queue":
                started.append(payload["args"]["player_id"])
                if len(started) == 2:
                    both_started.set()
                await both_started.wait()
                return {"data": {"queue_id": payload["args"]["player_id"]}}
            return {"data": None}

        runtime.async_music_assistant_command = AsyncMock(side_effect=command)
        result = await asyncio.wait_for(runtime.async_transfer_queue({
            "source_player": "source", "target_player": "target",
        }), timeout=0.5)
        self.assertEqual(set(started), {"source", "target"})
        self.assertTrue(result["ok"])
        self.assertEqual(runtime.async_music_assistant_command.call_args_list[-1].args[0]["command"], "player_queues/transfer")

    def test_compact_queue_keeps_all_control_ids_without_duplicate_provider_payload(self):
        import json
        item = {"queue_item_id": "queue-control-id", "sort_index": 73, "uri": "library://track/1", "duration": 210,
                "homeii_artwork_url": "/api/homeii_flow/artwork/item/cover", "origin": {"name": "Playlist", "uri": "library://playlist/1"},
                "media_item": {"name": "Track", "uri": "library://track/1", "favorite": True,
                               "artists": [{"name": "Artist", "uri": "library://artist/1"}], "metadata": {"description": "x"*20000}},
                "streamdetails": {"path": "private-provider-path", "data": "x"*20000}}
        original = {"normalized": {"items": [item]*100, "current_item": item, "items_count": 100, "current_index": 73},
                    "items": [item]*100, "snapshot": {"revision": 4}, "coverage": {"complete": True}}
        compact = Runtime._compact_queue_snapshot(original)
        self.assertNotIn("items", compact)
        self.assertEqual(len(compact["normalized"]["items"]), 100)
        self.assertEqual(compact["normalized"]["current_item"]["queue_item_id"], "queue-control-id")
        self.assertEqual(compact["normalized"]["current_item"]["sort_index"], 73)
        self.assertEqual(compact["normalized"]["current_item"]["homeii_artwork_url"], item["homeii_artwork_url"])
        self.assertTrue(compact["normalized"]["current_item"]["media_item"]["favorite"])
        self.assertEqual(compact["normalized"]["current_item"]["origin"]["uri"], "library://playlist/1")
        self.assertLess(len(json.dumps(compact)),len(json.dumps(original))//10)
        self.assertIn("metadata", original["normalized"]["current_item"]["media_item"])

    async def test_concurrent_reads_share_one_complete_queue_and_ignore_cancelled_listener(self):
        runtime = Runtime()
        runtime._resolve_ma_player_id = lambda entity: "speaker"
        runtime.decorate_artwork_urls = lambda value: value
        started, release = asyncio.Event(), asyncio.Event()
        async def command(payload):
            self.assertEqual(payload["command"], "player_queues/get_active_queue")
            started.set()
            await release.wait()
            return {"data": {"queue_id":"speaker", "state":"playing", "items":4,
                             "current_item":{"queue_item_id":"id"}, "elapsed_time":3, "current_index":0}}
        runtime.async_music_assistant_command = AsyncMock(side_effect=command)
        first = asyncio.create_task(runtime.async_now_playing_snapshot("media_player.a"))
        await asyncio.wait_for(started.wait(), 1)
        second = asyncio.create_task(runtime.async_now_playing_snapshot("media_player.a"))
        await asyncio.sleep(0)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        runtime._snapshot_revisions["queue"] += 1
        third = asyncio.create_task(runtime.async_now_playing_snapshot("media_player.a"))
        release.set()
        for result in await asyncio.gather(second, third):
            self.assertEqual(result["queue_state"]["current_item"]["queue_item_id"], "id")
        self.assertEqual(runtime.async_music_assistant_command.await_count, 2)
        self.assertEqual(runtime._media_cache_metrics["coalesced"], 1)
        self.assertFalse(runtime._snapshot_reads)

    async def test_stop_during_lookup_does_not_start_play_or_startup_pause_window(self):
        requests = namespace["PlaybackRequests"]()
        started, release = asyncio.Event(), asyncio.Event()
        play, stop = AsyncMock(), AsyncMock()

        async def dispatch(check):
            started.set()
            await release.wait()
            check()
            await play()

        first = asyncio.create_task(requests.run("room", dispatch, guarded=True))
        await asyncio.wait_for(started.wait(), 1)
        stopping = asyncio.create_task(requests.transport("room", "stop", stop, AsyncMock()))
        await asyncio.sleep(0)
        release.set()
        with self.assertRaisesRegex(RuntimeError, "newer"):
            await first
        await stopping
        play.assert_not_awaited()
        stop.assert_awaited_once()
        self.assertNotIn("room", requests._started)

    async def test_new_selection_during_queue_lookup_drops_first_before_dispatch(self):
        r = self.runtime
        r._player_readiness = lambda _: {"ready":True}
        r._resolve_ma_player_id = lambda entity: "speaker"
        r._bump_snapshot_revision = Mock()
        started, release = asyncio.Event(), asyncio.Event()
        sent = []
        async def command(payload):
            if payload["command"] == "player_queues/get_active_queue":
                started.set()
                await release.wait()
                return {"data":{"queue_id":"speaker"}}
            sent.extend(payload["args"]["media"])
        r.async_music_assistant_command = command
        def play(name):
            return asyncio.create_task(r.async_play_media({"player":"speaker", "media_id":name}))
        first = play("old")
        await asyncio.wait_for(started.wait(), 1)
        second = play("new")
        await asyncio.sleep(0)
        release.set()
        with self.assertRaisesRegex(RuntimeError, "newer"):
            await first
        self.assertTrue((await second)["ok"])
        self.assertEqual(sent, ["new"])

    async def test_now_playing_does_not_wait_for_full_queue_or_unrelated_revision(self):
        runtime = Runtime()
        runtime._resolve_ma_player_id = lambda entity: "native"
        runtime.decorate_artwork_urls = lambda value: value
        runtime.async_music_assistant_command = AsyncMock(side_effect=[
            {"data": {"queue_id": "group-owner"}},
            {"data": {"queue_id": "group-owner", "state": "playing", "items": 4000,
                      "current_item": {"queue_item_id": "new-track"}}},
        ])
        result = await runtime.async_get_queue({"entity_id": "native", "state_only": True})
        self.assertEqual(result["queue_state"]["current_item"]["queue_item_id"], "new-track")
        self.assertTrue(result["state_only"])
        self.assertEqual([c.args[0]["command"] for c in runtime.async_music_assistant_command.call_args_list],
                         ["player_queues/get_active_queue", "player_queues/get"])
        self.assertEqual(runtime.async_music_assistant_command.call_args_list[1].args[0]["args"]["queue_id"], "group-owner")

    def test_playlist_append_is_allowed_without_opening_playlist_administration(self):
        self.assertTrue(Runtime._music_assistant_command_allowed("music/playlists/add_playlist_tracks"))
        self.assertTrue(Runtime._music_assistant_command_allowed("music/playlists/create_playlist"))
        self.assertTrue(Runtime._music_assistant_command_allowed("music/playlists/remove_playlist_tracks"))
        self.assertFalse(Runtime._music_assistant_command_allowed("config/providers/save"))

    async def test_command_waits_for_configured_websocket_authentication(self):
        runtime = Runtime()
        runtime.hass = SimpleNamespace(async_create_task=asyncio.create_task)
        runtime._music_assistant_client = SimpleNamespace(
            snapshot=lambda: {"configured": True, "authenticated": False, "schema_supported": False},
            async_command=AsyncMock(return_value=[{"player_id": "kitchen"}]),
        )
        runtime._media_command_cache = {}
        runtime._media_command_inflight = {}
        runtime._media_cache_metrics = defaultdict(int)
        runtime._ma_http_health = {}
        runtime.decorate_artwork_urls = lambda value: value
        result = await runtime.async_music_assistant_command({"command": "players/all", "args": {}})
        self.assertEqual(result["data"], [{"player_id": "kitchen"}])
        runtime._music_assistant_client.async_command.assert_awaited_once()

    def test_playback_statistics_read_does_not_mutate_storage(self):
        source_text = SOURCE.read_text(encoding="utf-8")
        source = source_text.split("    def playback_statistics(", 1)[1].split("\n    def ", 1)[0]
        self.assertNotIn("_sync_playback_statistics", source)
        self.assertNotIn("generated_at", source)

    def test_recorder_entities_do_not_force_or_embed_full_diagnostics(self):
        sensor_source = SOURCE.with_name("sensor.py").read_text(encoding="utf-8")
        binary_source = SOURCE.with_name("binary_sensor.py").read_text(encoding="utf-8")
        self.assertNotIn("force_update=True", sensor_source)
        self.assertNotIn("attrs_fn=lambda runtime, entry: runtime.context(", sensor_source)
        self.assertIn("_compact_required_connections", sensor_source)
        self.assertIn("_required_connection_attrs", binary_source)

    def setUp(self):
        registry.entities = {}
        self.runtime = Runtime()
        self.runtime.hass = SimpleNamespace(states=SimpleNamespace(get=lambda _: None), async_create_task=asyncio.create_task)
        self.runtime._ma_players_by_entity = {}
        self.runtime._ma_players_by_id = {}
        self.runtime._ma_http_health = {}
        self.runtime._snapshot_revisions = {"queue": 1, "players": 1}
        self.runtime.media_players_snapshot = lambda **_: []
        self.runtime.normalize_media_item = lambda item, **_: dict(item) if isinstance(item, dict) else None
        self.runtime.decorate_artwork_urls = lambda value: value
        self.runtime._snapshot_meta = lambda *_, **__: {}
        self.runtime._bump_snapshot_revision = Mock()
        self.runtime._queue_item_from_player = lambda _: {"name": "Old stale song"}

    async def test_library_pages_have_distinct_offsets_and_cache_entries(self):
        runtime = self.runtime
        runtime._library_cache = {}
        runtime._library_inflight = {}
        runtime._media_cache_metrics = defaultdict(int)
        runtime._snapshot_revisions = {"library": 1}
        runtime._schedule_media_cache_save = Mock()
        runtime._normalize_library_command_items = lambda data, **_: data
        items = [{"uri": f"library://playlist/{index}"} for index in range(691)]
        async def command(payload):
            args = payload["args"]
            self.assertEqual(payload["command"], "music/playlists/library_items")
            return {"data": items[args["offset"]:args["offset"] + args["limit"]]}
        runtime.async_music_assistant_command = AsyncMock(side_effect=command)
        base = {"media_type": "playlist", "limit": 500, "compact": True, "_singleflight_owner": True}
        first = await runtime.async_get_library(base)
        second = await runtime.async_get_library({**base, "offset": 500})
        self.assertEqual(len(first["items"]), 500)
        self.assertEqual(len(second["items"]), 191)
        self.assertEqual(second["items"][0]["uri"], "library://playlist/500")
        self.assertNotIn("data", second)
        self.assertEqual((await runtime.async_get_library({**base, "offset": 500}))["items"], second["items"])
        self.assertEqual(runtime.async_music_assistant_command.await_count, 2)
        self.assertEqual(len(runtime._library_cache), 2)

    def test_entity_stats_skip_artwork_generation_and_share_snapshot(self):
        self.runtime._stats_cache = None
        self.runtime._stats_cache_at = 0
        self.runtime.media_players_snapshot = Mock(return_value=[])
        self.runtime.services_snapshot = lambda: {}
        first = self.runtime.cached_stats()
        self.assertIs(first, self.runtime.cached_stats())
        self.runtime.media_players_snapshot.assert_called_once_with(include_artwork=False)
        self.runtime._stats_cache = None
        self.runtime.cached_stats()
        self.assertEqual(self.runtime.media_players_snapshot.call_count, 2)

    def test_registry_identity_wins_over_shared_queue(self):
        registry.entities = {"leader": SimpleNamespace(platform="music_assistant", unique_id="leader", entity_id="media_player.leader")}
        self.runtime.media_players_snapshot = lambda **_: [{"entity_id": "media_player.child", "active_queue": "leader"}]
        self.assertEqual(self.runtime._ha_entity_for_ma_player({"player_id": "leader"}), "media_player.leader")
        registry.entities = {}
        self.assertNotEqual(self.runtime._ha_entity_for_ma_player({"player_id": "leader"}), "media_player.child")

    def test_native_player_is_ready_without_ha_entity(self):
        self.runtime._ma_players_by_entity["media_player.native"] = {"available": True, "state": "idle"}
        self.assertTrue(self.runtime._player_readiness("media_player.native")["ready"])
        self.runtime._ma_players_by_entity["media_player.native"]["available"] = False
        self.assertFalse(self.runtime._player_readiness("media_player.native")["ready"])

    def test_one_percent_volume_and_external_source(self):
        player = self.runtime._normalize_ma_player({"player_id": "native", "volume_level": 1, "active_source": "airplay"})
        self.assertEqual(player["volume_level"], 0.01)
        self.assertEqual(player["active_source"], "airplay")
        self.assertEqual(player["active_queue"], "")
        self.assertFalse(player["queue_active"])

    def test_offline_player_is_not_normalized_as_idle(self):
        player = self.runtime._normalize_ma_player({"player_id": "native", "available": False, "playback_state": "idle"})
        self.assertEqual(player["state"], "unavailable")

    def test_schedule_does_not_confirm_unchanged_or_buffering_playback(self):
        changed = namespace["_playback_snapshot_changed"]
        before = {"exists": True, "state": "playing", "media_content_id": "old"}
        self.assertFalse(changed(before, before))
        self.assertFalse(changed(before, {**before, "state": "buffering", "media_content_id": "new"}))
        self.assertTrue(changed(before, {**before, "media_content_id": "new"}))

    async def test_group_members_are_mapped_to_card_entities_leader_first(self):
        self.runtime._ha_entity_for_ma_player = lambda raw: "media_player." + raw["player_id"]
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=[
            {"data": [{"player_id": "leader", "group_members": ["child"], "active_source": "leader"}, {"player_id": "child", "synced_to": "leader", "active_source": "leader"}]},
            {"data": [{"queue_id": "leader"}]},
        ])
        result = await self.runtime.async_players_snapshot()
        for player in result["players"]:
            self.assertEqual(player["attributes"]["group_members"], ["media_player.leader", "media_player.child"])

    async def test_catalog_validates_queue_ownership(self):
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=[
            {"data": [{"player_id": "child", "active_source": "leader"}, {"player_id": "external", "active_source": "airplay"}]},
            {"data": [{"queue_id": "leader"}, {"queue_id": "external"}]},
        ])
        result = await self.runtime.async_players_snapshot()
        self.assertEqual(result["players"][0]["active_queue"], "leader")
        self.assertFalse(result["players"][1]["queue_active"])

    async def test_player_snapshot_uses_active_queue_clock_after_seek(self):
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=[
            {"data": [{"player_id": "wiim", "active_source": "wiim", "playback_state": "playing", "elapsed_time": 0, "elapsed_time_last_updated": 1788992091, "current_media": {"queue_item_id": "same-item"}},
                      {"player_id": "external", "active_source": "airplay", "elapsed_time": 8, "elapsed_time_last_updated": 1788992091}]},
            {"data": [{"queue_id": "wiim", "active": True, "elapsed_time": 12.5, "elapsed_time_last_updated": 1788992090, "current_item": {"queue_item_id": "same-item"}},
                      {"queue_id": "external", "active": True, "elapsed_time": 99, "elapsed_time_last_updated": 1788992090}]},
        ])
        players = (await self.runtime.async_players_snapshot())["players"]
        self.assertEqual(players[0]["media_position"], 12.5)
        self.assertEqual(players[0]["attributes"]["media_position_updated_at"], "2026-09-09T22:14:50+00:00")
        self.assertEqual(players[1]["media_position"], 8)
        self.assertEqual(self.runtime.async_music_assistant_command.await_count, 2)

    async def queue(self, command):
        self.runtime.async_music_assistant_command = command
        return await self.runtime._try_music_queue_command_bridge(entity_id="native", queue_id="stale-before-grouping", player=None, limit_before=50, limit_after=450)

    async def test_queue_loads_beyond_500_and_uses_current_owner(self):
        items = [{"queue_item_id": str(index), "name": str(index)} for index in range(701)]
        state = {"queue_id": "leader", "items": 701, "current_index": 700}
        async def command(payload):
            if payload["command"] == "player_queues/get_active_queue":
                return {"data": state}
            self.assertEqual(payload["args"]["queue_id"], "leader")
            if payload["command"] == "player_queues/get":
                return {"data": state}
            offset = payload["args"]["offset"]
            return {"data": items[offset:offset + 500]}
        result = (await self.queue(command))[-1]
        self.assertTrue(result["complete"])
        self.assertEqual(result["expected_items"], 701)
        self.assertEqual(result["normalized"]["current_item"]["queue_item_id"], "700")

    async def test_queue_read_error_does_not_become_empty_success(self):
        async def command(payload):
            if payload["command"] == "player_queues/items":
                raise RuntimeError("connection lost")
            return {"data": {"queue_id": "native", "items": 1}}
        with self.assertRaisesRegex(RuntimeError, "connection lost"):
            await self.queue(command)

    async def test_same_length_queue_mutation_during_paging_is_rejected(self):
        async def command(payload):
            if payload["command"] == "player_queues/items":
                self.runtime._snapshot_revisions["queue"] += 1
                return {"data": [{"queue_item_id": "new"}]}
            return {"data": {"queue_id": "native", "items": 1}}
        with self.assertRaisesRegex(RuntimeError, "changed while loading"):
            await self.queue(command)

    async def test_empty_queue_does_not_invent_old_player_track(self):
        result = (await self.queue(AsyncMock(return_value={"data": {"queue_id": "native", "items": 0, "current_index": None}})))[-1]
        self.assertEqual(result["normalized"]["items"], [])
        self.assertIsNone(result["normalized"]["current_item"])
        self.assertIsNone(result["normalized"]["current_index"])
        self.assertTrue(result["complete"])

    def test_partial_queue_preserves_current_index_and_explicit_item(self):
        result = self.runtime.normalize_queue_response({"items": [{"name": "first"}], "items_count": 900, "current_index": 700, "current_item": {"name": "playing"}})
        self.assertEqual(result["current_index"], 700)
        self.assertEqual(result["items_count"], 900)
        self.assertEqual(result["current_item"]["name"], "playing")

    async def play(self, enqueue, after):
        self.runtime._ma_players_by_entity["native"] = {"available": True, "state": "idle", "raw_player_id": "native"}
        async def command(payload):
            if payload["command"] == "player_queues/get_active_queue":
                return {"data": {"queue_id": "native", "state": "playing", "current_item": {"queue_item_id": "old"}}}
            if payload["command"] == "player_queues/get":
                return {"data": after}
            return {"data": None}
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=command)
        with patch.object(asyncio, "sleep", new=AsyncMock()):
            return await self.runtime.async_play_media({"player": "native", "media_id": "library://track/new", "enqueue": enqueue, "verify_playback": True})

    async def test_enqueue_does_not_require_playback_change(self):
        result = await self.play("add", {})
        self.assertTrue(result["ok"])
        self.assertFalse(result["verified"])
        self.assertNotIn("player_queues/get", [call.args[0]["command"] for call in self.runtime.async_music_assistant_command.call_args_list])

    async def test_native_playback_verifies_new_queue_item(self):
        result = await self.play("play", {"state": "playing", "current_item": {"queue_item_id": "new"}})
        self.assertTrue(result["verified"])

    async def test_playlist_playback_matches_native_ma_without_prerequisite_library_reads(self):
        async def command(payload):
            return {"data": {"queue_id": "native"}}
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=command)
        await self.runtime.async_play_media({"player": "native", "media_id": "library://playlist/12", "media_type": "playlist"})
        calls = [call.args[0] for call in self.runtime.async_music_assistant_command.call_args_list]
        self.assertEqual([call["command"] for call in calls], ["player_queues/get_active_queue", "player_queues/play_media"])
        self.assertEqual(calls[-1]["args"]["media"], ["library://playlist/12"])
        self.assertEqual(calls[-1]["args"]["option"], "replace")

    def spotify_playlist(self):
        self.runtime._ma_capabilities = {"discovery":{"commands":True}, "commands":{
            "music/playlists/playlist_tracks":{"parameters":["limit","offset"]}}}
        uri = "library://playlist/318"
        self.runtime._library_cache = {"playlists":{"result":{"items":[
            {"uri":uri,"provider_mappings":[{"provider_domain":"spotify"}]}
        ]}}}
        return {"player":"native", "media_id":uri, "media_type":"playlist"}

    async def test_delayed_spotify_read_never_dispatches_late_or_configures_scene(self):
        payload = self.spotify_playlist()
        playlist = asyncio.get_running_loop().create_future()
        configure = AsyncMock()
        async def read(probe):
            self.assertEqual(probe["command"],"music/playlists/playlist_tracks")
            return await playlist
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=read)
        requests = self.runtime._playback_requests = namespace["PlaybackRequests"]()
        requests.playlist_timeout = .01
        for _ in range(2):
            with self.assertRaises(namespace["PlaylistNotReady"]):
                await self.runtime.async_play_media(payload, configure_player=configure)
        self.assertFalse(playlist.cancelled())
        playlist.set_result({"data":[{"name":"Song"}]})
        await asyncio.sleep(.01)
        self.runtime.async_music_assistant_command.assert_awaited_once()
        configure.assert_not_awaited()
        self.assertFalse(requests._playlist_reads)

    async def test_available_spotify_playlist_retains_native_uri_and_all_pages(self):
        payload = self.spotify_playlist()
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=[
            {"data":[{"name":"Song"}]*100},{"data":{"queue_id":"native"}},{"data":None}])
        await self.runtime.async_play_media(payload)
        calls = [call.args[0] for call in self.runtime.async_music_assistant_command.call_args_list]
        self.assertEqual(calls[0]["args"],{"item_id":"318","provider_instance_id_or_domain":"library","force_refresh":False,"offset":0,"limit":100})
        self.assertEqual(calls[-1]["args"]["media"],[payload["media_id"]])
        self.assertEqual(len(calls),3)

    async def test_newer_choice_during_spotify_read_plays_immediately(self):
        payload=self.spotify_playlist()
        ready=asyncio.Event()
        finish=asyncio.Event()
        async def command(request):
            if request["command"]=="music/playlists/playlist_tracks":
                ready.set()
                await finish.wait()
                return {"data":[{"name":"Song"}]}
            return {"data":{"queue_id":"native"}}
        self.runtime.async_music_assistant_command=AsyncMock(side_effect=command)
        old=asyncio.create_task(self.runtime.async_play_media(payload))
        await asyncio.wait_for(ready.wait(),.3)
        await asyncio.wait_for(self.runtime.async_play_media(dict(payload,media_id="library://track/2",media_type="track")),.3)
        finish.set()
        with self.assertRaises(namespace["PlaybackSuperseded"]):
            await old
        writes=[call.args[0]["args"]["media"] for call in self.runtime.async_music_assistant_command.call_args_list if call.args[0]["command"]=="player_queues/play_media"]
        self.assertEqual(writes,[["library://track/2"]])

    async def test_empty_playlist_or_transport_during_read_never_dispatches(self):
        payload=self.spotify_playlist()
        self.runtime.async_music_assistant_command=AsyncMock(return_value={"data":[]})
        with self.assertRaises(namespace["PlaylistNotReady"]):
            await self.runtime.async_play_media(payload)
        for cmd in ("stop","next","pause"):
            self.runtime._playback_requests=namespace["PlaybackRequests"]()
            async def change(_):
                await self.runtime._playback_requests.transport("native",cmd,AsyncMock(),AsyncMock())
                return {"data":[{"name":"Song"}]}
            self.runtime.async_music_assistant_command=AsyncMock(side_effect=change)
            with self.assertRaises(namespace["PlaybackSuperseded"]):
                await self.runtime.async_play_media(payload)
            self.runtime.async_music_assistant_command.assert_awaited_once()

    async def test_legacy_or_dynamic_playlist_bypasses_probe(self):
        payload=self.spotify_playlist()
        for flag in ("legacy","dynamic","radio","scheduled","other"):
            self.runtime.async_music_assistant_command=AsyncMock(return_value={"data":{"queue_id":"native"}})
            self.runtime._ma_capabilities["discovery"]["commands"]=flag!="legacy"
            row=self.runtime._library_cache["playlists"]["result"]["items"][0]
            row["is_dynamic"]=flag=="dynamic"
            if flag=="other":
                row["provider_mappings"][0]["provider_domain"]="local"
            await self.runtime.async_play_media(dict(payload,radio_mode=flag=="radio",_scheduled_playback=flag=="scheduled"))
            self.assertEqual(self.runtime.async_music_assistant_command.await_count,2)

    async def test_track_selection_reuses_full_ma_item_without_provider_lookup(self):
        track = {"uri": "spotify://track/123", "item_id": "123", "provider": "spotify", "media_type": "track", "name": "Selected song", "provider_mappings": [{"item_id": "123", "provider_instance": "spotify--1", "provider_domain": "spotify"}], "artists": []}
        self.runtime._media_command_cache = {"search": {"fresh_until": time.monotonic() + 60, "result": {"data": {"tracks": [track]}}}}
        self.runtime.async_music_assistant_command = AsyncMock(return_value={"data": {"queue_id": "native"}})
        await self.runtime.async_play_media({"player": "native", "media_id": track["uri"], "media_type": "track"})
        calls = [call.args[0] for call in self.runtime.async_music_assistant_command.call_args_list]
        self.assertEqual([call["command"] for call in calls], ["player_queues/get_active_queue", "player_queues/play_media"])
        self.assertEqual(calls[-1]["args"]["media"], [track])
        self.assertIsNot(calls[-1]["args"]["media"][0], track)

    async def test_cached_track_never_changes_radio_or_invalidated_selection(self):
        track = {"uri": "spotify://track/123", "item_id": "123", "provider": "spotify", "media_type": "track", "name": "Selected song", "provider_mappings": [{"item_id": "123"}]}
        for invalidated, fresh, radio in [(True, 60, False), (False, -1, False), (False, 60, True)]:
            self.runtime._media_command_cache = {"search": {"invalidated": invalidated, "fresh_until": time.monotonic() + fresh, "result": {"data": [track]}}}
            self.runtime.async_music_assistant_command = AsyncMock(return_value={"data": {"queue_id": "native"}})
            await self.runtime.async_play_media({"player": "native", "media_id": track["uri"], "media_type": "track", "radio_mode": radio})
            self.assertEqual(self.runtime.async_music_assistant_command.call_args.args[0]["args"]["media"], [track["uri"]])

    def test_cached_track_ignores_partial_items_and_never_matches_another_uri(self):
        find = namespace["cached_playback_track"]
        uri = "spotify://track/123"
        item = {"uri": uri, "item_id": "123", "provider": "spotify", "media_type": "track", "name": "Selected song"}
        cache = {"result": {"fresh_until": time.monotonic() + 60, "result": {"data": [item]}}}
        self.assertEqual(find(uri, [cache]), uri)
        item["provider_mappings"] = [{"item_id": "123"}]
        self.assertEqual(find("spotify://track/other", [cache]), "spotify://track/other")
        item["available"] = False
        self.assertEqual(find(uri, [cache]), uri)

    def test_cached_track_can_reuse_current_queue_item_without_a_cached_page(self):
        item = {"uri": "library://track/1", "item_id": "1", "provider": "library", "media_type": "track", "name": "Song", "provider_mappings": [{"item_id": "a"}]}
        found = namespace["cached_playback_track"](item["uri"], [], {"current_item": {"media_item": item}})
        self.assertEqual(found, item)
        self.assertIsNot(found, item)

    async def test_failed_queue_lookup_never_mutates_or_replays_queue(self):
        async def command(payload):
            raise RuntimeError("Queue unavailable")
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=command)
        with self.assertRaisesRegex(RuntimeError, "Queue unavailable"):
            await self.runtime.async_play_media({"player": "native", "media_id": "library://playlist/12", "media_type": "playlist"})
        self.assertNotIn("player_queues/play_media", [call.args[0]["command"] for call in self.runtime.async_music_assistant_command.call_args_list])

    async def test_intermediate_selection_is_cancelled_before_dispatch_to_ma(self):
        waiting = asyncio.Event()
        release = asyncio.Event()
        async def command(payload):
            if payload["command"] == "player_queues/play_media" and payload["args"]["media"] == ["library://playlist/old"]:
                waiting.set()
                await release.wait()
            return {"data": {"queue_id": "native"}}
        self.runtime.async_music_assistant_command = AsyncMock(side_effect=command)
        old = asyncio.create_task(self.runtime.async_play_media({"player": "native", "media_id": "library://playlist/old", "media_type": "playlist"}))
        await waiting.wait()
        middle = asyncio.create_task(self.runtime.async_play_media({"player": "native", "media_id": "library://track/middle", "media_type": "track"}))
        await asyncio.sleep(0)
        latest = asyncio.create_task(self.runtime.async_play_media({"player": "native", "media_id": "library://track/new", "media_type": "track"}))
        await asyncio.sleep(0)
        release.set()
        await old
        with self.assertRaisesRegex(RuntimeError, "newer media selection"):
            await middle
        await latest
        mutations = [call.args[0] for call in self.runtime.async_music_assistant_command.call_args_list if call.args[0]["command"] == "player_queues/play_media"]
        self.assertEqual([call["args"]["media"] for call in mutations], [["library://playlist/old"], ["library://track/new"]])

    async def test_old_playing_track_does_not_confirm_new_request(self):
        with self.assertRaisesRegex(RuntimeError, "did not confirm"):
            await self.play("play", {"state": "playing", "current_item": {"queue_item_id": "old"}})
        self.runtime._bump_snapshot_revision.assert_called_once()
        mutations = [call for call in self.runtime.async_music_assistant_command.call_args_list if call.args[0]["command"] == "player_queues/play_media"]
        self.assertEqual(len(mutations), 1)


if __name__ == "__main__":
    unittest.main()
