"""Legacy MA 2.10 contracts must preserve baseline playback and local timers."""
import ast
import asyncio
import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path
import runpy
import unittest
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow"
caps = runpy.run_path(str(ROOT / "ma_capabilities.py"))
source = ROOT / "runtime.py"
tree = ast.parse(source.read_text(encoding="utf-8"))
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HomeiiFlowRuntime")
methods = {"_async_execute_play_media", "_music_library_command_attempts", "_media_type_command_roots", "async_native_timer", "async_get_timers", "async_set_timer", "_async_set_timer"}
cls.body = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in methods]
ns = {**caps, "asyncio": asyncio, "copy": copy, "datetime": datetime, "timedelta": timedelta, "UTC": UTC,
      "HomeiiFlowServiceUnavailable": RuntimeError, "DEFAULT_PROFILE_ID": "default",
      "_clean_string": lambda v: str(v or "").strip(), "_dict_first": lambda d, *keys: next((d[k] for k in keys if d.get(k)), ""),
      "_utc_iso": lambda: "now", "_parse_utc_datetime": lambda _: None, "_safe_id_part": lambda v, default: v or default}
ns["cached_playback_track"] = runpy.run_path(str(ROOT / "playback_requests.py"))["cached_playback_track"]
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), cls], type_ignores=[])), str(source), "exec"), ns)


def legacy_capabilities():
    # Official 2.10.0 and 2.10.15 share these parameter signatures.
    commands = {
        "player_queues/play_media": ["queue_id", "media", "option", "radio_mode", "start_item", "sort_by", "start_from_beginning", "shuffle"],
        "players/sleep_timer/set": ["player_id", "seconds"],
        "players/sleep_timer/get": ["player_id"],
        "players/sleep_timer/clear": ["player_id"],
        "music/artists/library_items": ["limit", "offset", "order_by", "album_artists_only"],
    }
    return caps["build_capabilities"]({"server_version": "2.10.15", "schema_version": 65}, [
        {"command": command, "parameters": [{"name": name} for name in parameters]}
        for command, parameters in commands.items()
    ], None, None, [], [])


class MA210CompatibilityTests(unittest.IsolatedAsyncioTestCase):
    def test_legacy_sort_is_exposed_by_websocket_and_service_schemas(self):
        ws_tree = ast.parse((ROOT / "websocket_api.py").read_text(encoding="utf-8"))
        handler = next(n for n in ws_tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "websocket_play_media")
        service_tree = ast.parse((ROOT / "__init__.py").read_text(encoding="utf-8"))
        schema = next(n for n in service_tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SERVICE_PLAY_MEDIA_SCHEMA" for t in n.targets))
        for node in (handler.decorator_list[0], schema):
            fields = {n.args[0].value for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in {"Optional", "Required"} and n.args and isinstance(n.args[0], ast.Constant)}
            self.assertTrue({"start_item", "sort_by"} <= fields)

    def runtime(self, discovered=True):
        r = ns["HomeiiFlowRuntime"]()
        r._timer_mutation_lock = asyncio.Lock()
        r._ma_capabilities = legacy_capabilities() if discovered else caps["build_capabilities"]({}, None, None, None, None, None)
        r._resolve_ma_player_id = lambda value: value.removeprefix("media_player.")
        r._player_readiness = lambda _: {"ready": True}
        r._bump_snapshot_revision = Mock()
        r._storage = {"timers": [{"id": "local", "player": "media_player.kitchen"}]}
        r.async_save = AsyncMock()
        r.async_record_activity = AsyncMock()
        r.async_music_assistant_command = AsyncMock(return_value={"data": None})
        r.timers = lambda *_: r._storage["timers"]
        r.timer_summaries = lambda *_: []
        r.next_timer_summary = lambda *_: None
        return r

    async def test_parent_playback_and_legacy_sort_work_with_failed_discovery(self):
        for discovered in (True, False):
            r = self.runtime(discovered)
            r.async_music_assistant_command.return_value = {"data": {"queue_id": "leader"}}
            await r._async_execute_play_media({"player": "kitchen", "media_id": "library://playlist/4", "start_item": "library://track/8", "sort_by": "duration_desc"})
            self.assertEqual(r.async_music_assistant_command.call_args.args[0]["args"], {"queue_id": "leader", "media": ["library://playlist/4"], "option": "replace", "radio_mode": False, "start_item": "library://track/8", "sort_by": "duration_desc"})

    async def test_unsupported_new_playback_arguments_fail_before_queue_mutation(self):
        for discovered in (True, False):
            for key, value in (("start_position", 1.5), ("sort_field", "name"), ("sort_direction", "desc")):
                r = self.runtime(discovered)
                with self.assertRaisesRegex(ValueError, key):
                    await r._async_execute_play_media({"player": "kitchen", "media_id": "library://track/8", key: value})
                r.async_music_assistant_command.assert_not_awaited()

    def test_legacy_library_order_survives_unknown_discovery(self):
        for discovered in (True, False):
            r = self.runtime(discovered)
            request = r._music_library_command_attempts(media_type="artist", limit=50, offset=100, order_by="name_desc", album_artists_only=True)[0]
            self.assertEqual(request["payloads"], [{"limit": 50, "offset": 100, "order_by": "name_desc", "album_artists_only": True}])
            with self.assertRaisesRegex(ValueError, "sort_field"):
                r._music_library_command_attempts(media_type="artist", limit=50, sort_field="name")

    async def test_legacy_duration_omits_mode_and_replaces_local_owner(self):
        for discovered in (True, False):
            r = self.runtime(discovered)
            result = await r.async_set_timer({"player": "kitchen", "scope": "music_assistant", "seconds": 900})
            r.async_music_assistant_command.assert_awaited_once_with({"command": "players/sleep_timer/set", "args": {"player_id": "kitchen", "seconds": 900}})
            self.assertEqual(result["mode"], "duration")
            self.assertEqual(r._storage["timers"], [])

    async def test_end_mode_rejected_before_removing_existing_local_timer(self):
        for discovered in (True, False):
            r = self.runtime(discovered)
            with self.assertRaisesRegex(ValueError, "mode"):
                await r.async_set_timer({"player": "kitchen", "mode": "end_of_item"})
            r.async_music_assistant_command.assert_not_awaited()
            r.async_save.assert_not_awaited()
            self.assertEqual(r._storage["timers"][0]["id"], "local")

    async def test_native_duration_read_does_not_require_new_player_state(self):
        r = self.runtime()
        r.async_music_assistant_command.return_value = {"data": 1800000000.0}
        result = await r.async_get_timers({"player": "kitchen"})
        r.async_music_assistant_command.assert_awaited_once_with({"command": "players/sleep_timer/get", "args": {"player_id": "kitchen"}})
        self.assertTrue(result["native_timer"]["enabled"])
        self.assertEqual(result["native_timer"]["mode"], "duration")

    async def test_optional_native_read_failure_preserves_local_timers_and_error(self):
        for code in (None, 22, 25):
            r = self.runtime(False)
            error = RuntimeError("unavailable")
            error.ma_error_code = code
            error.code = {22: "ma_permission_denied", 25: "ma_rate_limited"}.get(code, "music_assistant_command_failed")
            r.async_music_assistant_command.side_effect = error
            result = await r.async_get_timers({"player": "kitchen"})
            self.assertEqual(result["timers"][0]["id"], "local")
            self.assertEqual(result["native_timer_error"]["code"], error.code)

    async def test_read_only_user_can_observe_paused_modern_timer(self):
        r = self.runtime()
        entry = r._ma_capabilities["commands"]["players/sleep_timer/set"]
        entry["parameters"].append("mode")
        entry["permitted"] = False
        r.async_music_assistant_command.side_effect = [{"data": None}, {"data": {"sleep_timer_mode": "end_of_item"}}]
        result = await r.async_get_timers({"player": "kitchen"})
        self.assertTrue(result["native_timer"]["enabled"])
        self.assertEqual(result["native_timer"]["mode"], "end_of_item")

    async def test_known_absent_native_read_keeps_local_timers_without_dispatch(self):
        r = self.runtime()
        r._ma_capabilities = caps["build_capabilities"]({}, [], None, None, None, None)
        result = await r.async_get_timers({"player": "kitchen"})
        self.assertEqual(result["timers"][0]["id"], "local")
        r.async_music_assistant_command.assert_not_awaited()

    def test_fastmcp_is_detected_without_claiming_configured_endpoint(self):
        result = caps["build_capabilities"]({}, [], None, None, [{"domain": "fastmcp_server", "available": True}], [])
        self.assertTrue(result["features"]["mcp"])
        self.assertIsNone(result["mcp"]["endpoint_path"])
        self.assertEqual(result["mcp"]["default_endpoint_path"], "/mcp/v1")
