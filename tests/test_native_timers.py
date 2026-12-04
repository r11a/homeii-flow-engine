"""Native timers own execution; Engine must not create a second local stop."""
import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import unittest
import runpy
from unittest.mock import AsyncMock

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/runtime.py"
tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HomeiiFlowRuntime")
cls.body = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in {"async_set_timer", "async_delete_timer", "async_native_timer", "async_get_timers"}]
ns = {"datetime": datetime, "timedelta": timedelta, "UTC": UTC, "DEFAULT_PROFILE_ID": "default", "_parse_utc_datetime": lambda _: None, "_utc_iso": lambda: "now", "_safe_id_part": lambda value, default: value or default}
ns.update(runpy.run_path(str(SOURCE.with_name("ma_capabilities.py"))))
ns["HomeiiFlowServiceUnavailable"] = RuntimeError
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), cls], type_ignores=[])), str(SOURCE), "exec"), ns)


class NativeTimerTests(unittest.IsolatedAsyncioTestCase):
    def runtime(self):
        r = ns["HomeiiFlowRuntime"]()
        r._ma_capabilities = ns["build_capabilities"]({}, [
            {"command": f"players/sleep_timer/{operation}", "parameters": [{"name": "player_id"}, {"name": "mode"}, {"name": "seconds"}]}
            for operation in ("set", "get", "clear")
        ], None, None, [], [])
        r._resolve_ma_player_id = lambda value: value.removeprefix("media_player.")
        r._storage = {"timers": []}
        r.async_save = AsyncMock()
        r.async_record_activity = AsyncMock()
        r.async_music_assistant_command = AsyncMock(return_value={"data": None})
        r.timers = lambda *_: r._storage["timers"]
        r.timer_summaries = lambda *_: []
        r.next_timer_summary = lambda *_: None
        return r

    async def test_end_item_is_server_owned_even_while_paused(self):
        r = self.runtime()
        result = await r.async_set_timer({"player": "media_player.kitchen", "mode": "end_of_item"})
        self.assertEqual(r.async_music_assistant_command.call_args.args[0], {"command": "players/sleep_timer/set", "args": {"player_id": "kitchen", "mode": "end_of_item"}})
        self.assertEqual(result["scope"], "music_assistant")
        self.assertTrue(result["enabled"])
        self.assertIsNone(result["ends_at"])
        self.assertEqual(r._storage["timers"], [])

    async def test_native_delete_uses_clear_and_native_identifier(self):
        r = self.runtime()
        result = await r.async_delete_timer({"timer_id": "ma:kitchen"})
        self.assertEqual(r.async_music_assistant_command.call_args.args[0], {"command": "players/sleep_timer/clear", "args": {"player_id": "kitchen"}})
        self.assertFalse(result["enabled"])

    async def test_native_duration_rejects_invalid_seconds_before_dispatch(self):
        for seconds in (True, 0, -1, "20", float("inf")):
            r = self.runtime()
            with self.assertRaises(ValueError):
                await r.async_set_timer({"player": "kitchen", "scope": "music_assistant", "seconds": seconds})
            r.async_music_assistant_command.assert_not_awaited()

    async def test_native_timer_replaces_all_legacy_timers_for_same_player(self):
        r = self.runtime()
        r._storage["timers"] = [{"id": "old", "player": "media_player.kitchen"}, {"id": "other", "player": "media_player.office"}]
        await r.async_set_timer({"player": "kitchen", "mode": "end_of_item"})
        self.assertEqual(r._storage["timers"], [{"id": "other", "player": "media_player.office"}])

    async def test_legacy_timer_clears_supported_native_timer_before_storage(self):
        r = self.runtime()
        r._ma_capabilities = {"features": {"sleep_timer": True}}
        await r.async_set_timer({"player": "media_player.kitchen", "minutes": 15})
        r.async_music_assistant_command.assert_awaited_once_with({"command": "players/sleep_timer/clear", "args": {"player_id": "kitchen"}})
        self.assertEqual(len(r._storage["timers"]), 1)

    async def test_paused_native_timer_remains_visible_without_an_expiry(self):
        r = self.runtime()
        r.async_music_assistant_command.side_effect = [{"data": None}, {"data": {"sleep_timer_mode": "end_of_chapter"}}]
        result = await r.async_get_timers({"player": "kitchen"})
        self.assertEqual(result["timers"][0]["mode"], "end_of_chapter")
        self.assertTrue(result["timers"][0]["enabled"])
