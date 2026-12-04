"""Native timers own execution; Engine must not create a second local stop."""
import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import unittest
import runpy
from unittest.mock import AsyncMock, Mock

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/runtime.py"
tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HomeiiFlowRuntime")
cls.body = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in {"async_set_timer", "_async_set_timer", "async_delete_timer", "_async_delete_timer", "async_native_timer", "async_get_timers", "async_run_due_timers", "_async_claim_timer"}]
ns = {"datetime": datetime, "timedelta": timedelta, "UTC": UTC, "DEFAULT_PROFILE_ID": "default", "_parse_utc_datetime": lambda value: datetime.fromisoformat(value) if value else None, "_utc_iso": lambda: "now", "_safe_id_part": lambda value, default: value or default}
ns.update(runpy.run_path(str(SOURCE.with_name("ma_capabilities.py"))))
ns["HomeiiFlowServiceUnavailable"] = RuntimeError
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), cls], type_ignores=[])), str(SOURCE), "exec"), ns)
switch_source = SOURCE.with_name("switch.py")
switch_tree = ast.parse(switch_source.read_text(encoding="utf-8"))
switch_cls = next(node for node in switch_tree.body if isinstance(node, ast.ClassDef) and node.name == "HomeiiFlowTimerSwitch")
switch_cls.bases = []
switch_cls.body = [node for node in switch_cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {"_async_fire", "_handle_engine_update", "_cancel_timer", "remove_from_registry", "async_will_remove_from_hass"}]
remove_entity = next(node for node in switch_tree.body if isinstance(node, ast.FunctionDef) and node.name == "_async_remove_entity")
ns["callback"] = lambda fn: fn
ns["async_get_entity_registry"] = lambda _: SimpleNamespace(async_get=lambda _: None)
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), remove_entity, switch_cls], type_ignores=[])), str(switch_source), "exec"), ns)


class NativeTimerTests(unittest.IsolatedAsyncioTestCase):
    def runtime(self):
        r = ns["HomeiiFlowRuntime"]()
        r._timer_mutation_lock = asyncio.Lock()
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

    async def test_invalid_legacy_duration_preserves_native_owner(self):
        r = self.runtime()
        with self.assertRaises(ValueError):
            await r.async_set_timer({"player": "kitchen", "minutes": "invalid"})
        r.async_music_assistant_command.assert_not_awaited()
        self.assertEqual(r._storage["timers"], [])

    async def test_concurrent_native_and_legacy_requests_leave_one_owner(self):
        r = self.runtime()
        native_started = asyncio.Event()
        release_native = asyncio.Event()
        native_enabled = False

        async def command(payload):
            nonlocal native_enabled
            if payload["command"].endswith("/set"):
                native_started.set()
                await release_native.wait()
                native_enabled = True
            elif payload["command"].endswith("/clear"):
                native_enabled = False
            return {"data": None}

        r.async_music_assistant_command.side_effect = command
        native = asyncio.create_task(r.async_set_timer({"player": "kitchen", "scope": "music_assistant", "seconds": 900}))
        await native_started.wait()
        legacy = asyncio.create_task(r.async_set_timer({"player": "media_player.kitchen", "minutes": 15}))
        await asyncio.sleep(0)
        release_native.set()
        await asyncio.gather(native, legacy)
        self.assertFalse(native_enabled, "The last legacy request must clear the earlier native owner")
        self.assertEqual(len(r._storage["timers"]), 1)

    async def test_uncertain_native_write_never_restores_former_local_owner(self):
        r = self.runtime()
        r._storage["timers"] = [{"id": "old", "player": "media_player.kitchen"}]
        error = RuntimeError("Disconnected after dispatch")
        error.uncertain = True
        r.async_music_assistant_command.side_effect = error
        with self.assertRaises(RuntimeError):
            await r.async_set_timer({"player": "kitchen", "scope": "music_assistant", "seconds": 900})
        self.assertEqual(r._storage["timers"], [])
        self.assertEqual(r.async_music_assistant_command.await_count, 1)

    async def test_delete_waits_for_native_set_before_clearing_the_owner(self):
        r = self.runtime()
        native_started = asyncio.Event()
        release_native = asyncio.Event()
        native_enabled = False

        async def command(payload):
            nonlocal native_enabled
            if payload["command"].endswith("/set"):
                native_started.set()
                await release_native.wait()
                native_enabled = True
            else:
                native_enabled = False
            return {"data": None}

        r.async_music_assistant_command.side_effect = command
        native = asyncio.create_task(r.async_set_timer({"player": "kitchen", "scope": "music_assistant", "seconds": 900}))
        await native_started.wait()
        deleting = asyncio.create_task(r.async_delete_timer({"timer_id": "ma:kitchen"}))
        await asyncio.sleep(0)
        release_native.set()
        await asyncio.gather(native, deleting)
        self.assertFalse(native_enabled)
        self.assertEqual(r._storage["timers"], [])

    async def test_known_permission_denial_preserves_existing_local_timer(self):
        r = self.runtime()
        r._ma_capabilities["commands"]["players/sleep_timer/set"]["permitted"] = False
        r._storage["timers"] = [{"id": "old", "player": "media_player.kitchen"}]
        with self.assertRaisesRegex(ValueError, "not permitted"):
            await r.async_set_timer({"player": "kitchen", "scope": "music_assistant", "seconds": 900})
        self.assertEqual(r._storage["timers"], [{"id": "old", "player": "media_player.kitchen"}])
        r.async_music_assistant_command.assert_not_awaited()
        r.async_save.assert_not_awaited()

    async def test_failed_native_clear_does_not_install_a_local_owner(self):
        r = self.runtime()
        for uncertain in (False, True):
            error = RuntimeError("Native clear rejected or unconfirmed")
            error.uncertain = uncertain
            r.async_music_assistant_command.side_effect = error
            with self.assertRaises(RuntimeError):
                await r.async_set_timer({"player": "kitchen", "minutes": 15})
            self.assertEqual(r._storage["timers"], [])
            r.async_save.assert_not_awaited()

    async def test_due_runner_keeps_new_and_replacement_timers_during_dispatch(self):
        for replacement_id in ("new", "due"):
            for failed in (False, True):
                with self.subTest(replacement_id=replacement_id, failed=failed):
                    r = self.runtime()
                    now = datetime.now(UTC)
                    old = {"id": "due", "profile_id": "default", "player": "kitchen", "ends_at": (now - timedelta(seconds=1)).isoformat()}
                    r._storage["timers"] = [old]
                    started, release = asyncio.Event(), asyncio.Event()
                    async def execute(timer):
                        started.set()
                        await release.wait()
                        if failed:
                            raise TimeoutError("Unconfirmed stop")
                        return {"ok": True, "timer_id": timer["id"]}
                    r.async_execute_timer = AsyncMock(side_effect=execute)
                    running = asyncio.create_task(r.async_run_due_timers(now))
                    await asyncio.wait_for(started.wait(), .5)
                    replacement = await asyncio.wait_for(r.async_set_timer({"id": replacement_id, "player": "kitchen", "minutes": 15}), .5)
                    release.set()
                    result = await running
                    self.assertEqual(r._storage["timers"], [replacement])
                    self.assertEqual(result[0]["ok"], not failed)
                    self.assertEqual(r._last_timer_action, result[0])
                    await r.async_run_due_timers(now)
                    self.assertEqual(r.async_execute_timer.await_count, 1)

    async def test_due_runner_skips_timer_deleted_while_another_stop_is_pending(self):
        r = self.runtime()
        now = datetime.now(UTC)
        r._storage["timers"] = [{"id": timer_id, "profile_id": "default", "player": "kitchen", "ends_at": (now - timedelta(seconds=1)).isoformat()} for timer_id in ("first", "second")]
        started, release = asyncio.Event(), asyncio.Event()
        async def execute(timer):
            started.set()
            await release.wait()
            return {"ok": True, "timer_id": timer["id"]}
        r.async_execute_timer = AsyncMock(side_effect=execute)
        running = asyncio.create_task(r.async_run_due_timers(now))
        await asyncio.wait_for(started.wait(), .5)
        await r.async_delete_timer({"timer_id": "second"})
        release.set()
        result = await running
        self.assertEqual([item["timer_id"] for item in result], ["first"])
        self.assertEqual(r._storage["timers"], [])

    async def test_due_claim_save_failure_restores_timer_without_dispatch(self):
        r = self.runtime()
        now = datetime.now(UTC)
        timer = {"id": "due", "player": "kitchen", "ends_at": (now - timedelta(seconds=1)).isoformat()}
        r._storage["timers"] = [timer]
        r.async_save.side_effect = RuntimeError("Storage unavailable")
        r.async_execute_timer = AsyncMock(return_value={"ok": True})
        with self.assertRaisesRegex(RuntimeError, "Storage unavailable"):
            await r.async_run_due_timers(now)
        self.assertEqual(r._storage["timers"], [timer])
        r.async_execute_timer.assert_not_awaited()

    async def test_timer_switch_does_not_delete_replacement_after_dispatch(self):
        r = self.runtime()
        now = datetime.now(UTC)
        timer = {"id": "due", "profile_id": "default", "player": "kitchen", "ends_at": (now - timedelta(seconds=1)).isoformat()}
        r._storage["timers"] = [timer]
        started, release = asyncio.Event(), asyncio.Event()
        async def execute(_):
            started.set()
            await release.wait()
            return {"ok": True}
        r.async_execute_timer = AsyncMock(side_effect=execute)
        switch = ns["HomeiiFlowTimerSwitch"]()
        switch._runtime = r
        switch._timer_id = "due"
        switch._profile_id = "default"
        switch._last_triggered_at = ""
        switch._timer = lambda: next(iter(r._storage["timers"]), None)
        switch.remove_from_registry = Mock()
        running = asyncio.create_task(switch._async_fire(now, "timer_switch"))
        await asyncio.wait_for(started.wait(), .5)
        replacement = await r.async_set_timer({"id": "due", "player": "kitchen", "minutes": 15})
        release.set()
        await running
        self.assertEqual(r._storage["timers"], [replacement])
        switch.remove_from_registry.assert_not_called()

    async def test_concurrent_due_runners_claim_the_timer_once(self):
        r = self.runtime()
        now = datetime.now(UTC)
        r._storage["timers"] = [{"id": "due", "player": "kitchen", "ends_at": (now - timedelta(seconds=1)).isoformat()}]
        started, release = asyncio.Event(), asyncio.Event()
        async def execute(_):
            started.set()
            await release.wait()
            return {"ok": True}
        r.async_execute_timer = AsyncMock(side_effect=execute)
        first = asyncio.create_task(r.async_run_due_timers(now))
        await asyncio.wait_for(started.wait(), .5)
        self.assertEqual(await asyncio.wait_for(r.async_run_due_timers(now), .5), [])
        release.set()
        await first
        self.assertEqual(r.async_execute_timer.await_count, 1)

    async def test_stale_switch_callback_does_not_claim_disabled_or_future_replacement(self):
        for enabled, seconds in ((False, -1), (True, 900)):
            r = self.runtime()
            now = datetime.now(UTC)
            timer = {"id": "due", "player": "kitchen", "enabled": enabled, "ends_at": (now + timedelta(seconds=seconds)).isoformat()}
            r._storage["timers"] = [timer]
            r.async_execute_timer = AsyncMock()
            switch = ns["HomeiiFlowTimerSwitch"]()
            switch._runtime = r
            switch._last_triggered_at = ""
            switch._timer = lambda: timer
            await switch._async_fire(now, "stale_callback")
            self.assertEqual(r._storage["timers"], [timer])
            r.async_execute_timer.assert_not_awaited()
            r.async_save.assert_not_awaited()

    async def test_entity_removal_during_claim_save_does_not_cancel_dispatch(self):
        r = self.runtime()
        now = datetime.now(UTC)
        timer = {"id": "due", "player": "kitchen", "ends_at": (now - timedelta(seconds=1)).isoformat()}
        r._storage["timers"] = [timer]
        switch = ns["HomeiiFlowTimerSwitch"]()
        switch._runtime = r
        switch._timer_id = "due"
        switch._profile_id = "default"
        switch._last_triggered_at = ""
        switch._timer = lambda: next(iter(r._storage["timers"]), None)
        switch.entity_id = "switch.due"
        switch._removed = False
        removals = []
        def create_task(coro):
            task = asyncio.create_task(coro)
            removals.append(task)
            return task
        switch.hass = SimpleNamespace(async_create_task=create_task)
        # HA's point-in-time unsubscribe cancels its TimerHandle, not the
        # independently created _async_fire task (core helpers/event.py).
        handle = asyncio.get_running_loop().call_later(60, lambda: None)
        switch._timer_unsub = handle.cancel
        async def remove(*, force_remove):
            self.assertTrue(force_remove)
            await switch.async_will_remove_from_hass()
        switch.async_remove = remove
        async def save():
            switch._handle_engine_update()
            await asyncio.gather(*removals)
        r.async_save.side_effect = save
        async def execute(_):
            self.assertTrue(switch._removed)
            self.assertTrue(handle.cancelled())
            return {"ok": True}
        r.async_execute_timer = AsyncMock(side_effect=execute)
        firing = asyncio.create_task(switch._async_fire(now, "timer_switch"))
        await asyncio.wait_for(firing, .5)
        self.assertFalse(firing.cancelled())
        self.assertTrue(r._last_timer_action["ok"])
        self.assertEqual(r.async_execute_timer.await_count, 1)
