import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

path = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/listening_scenes.py"
spec = importlib.util.spec_from_file_location("listening_scenes", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class SceneTests(IsolatedAsyncioTestCase):
    def runtime(self):
        async def play(payload, *, configure_player):
            await configure_player()
            return {"ok": True}
        return SimpleNamespace(_storage={}, async_save=AsyncMock(),
            _player_readiness=lambda p: {"ready": p != "offline"},
            async_apply_group=AsyncMock(), async_player_command=AsyncMock(),
            async_play_media=AsyncMock(side_effect=play),
            async_record_activity=AsyncMock(), artwork_lighting=SimpleNamespace(configure=AsyncMock(),release_scene=lambda _:None))

    async def test_group_levels_are_opt_in_and_only_affect_joining_members(self):
        r = self.runtime()
        r._resolve_ma_player_id = lambda p: p
        r._player_snapshot_for_entity = lambda p: {"entity_id": p, "attributes": {
            "can_group_with": ["second", "offline"], "volume_level": 0 if p == "first" else .41}}
        item = await m.save_scene(r, {"kind": "speaker_group", "name": "Zone", "player": "first",
                                      "members": ["second", "offline"], "save_levels": True})
        self.assertEqual(item["levels"]["first"], 0)
        r.async_player_command.side_effect = [True, ValueError("offline")]
        result = await m.run_scene(r, {"kind": "speaker_group", "scene_id": item["id"]})
        self.assertEqual(result["volume_failed"], ["second"])
        self.assertEqual([a.args[0]["volume_level"] for a in r.async_player_command.await_args_list], [0, .41])
        r.async_play_media.assert_not_awaited()

    async def test_persistence_profile_and_failed_write_rollback(self):
        r = self.runtime()
        item = await m.save_scene(r, {"name":"Morning", "player":"media_player.kitchen", "media_id":"library://playlist/1"})
        self.assertEqual(m.list_scenes(r), [item])
        self.assertEqual(m.list_scenes(r, "child"), [])
        r.async_save.side_effect = RuntimeError("disk")
        with self.assertRaises(RuntimeError):
            await m.save_scene(r, {**item,"scene_id":item["id"],"name":"Changed"})
        self.assertEqual(m.list_scenes(r), [item])

    async def test_lighting_conflict_reports_busy_room_and_preserves_playback(self):
        r=self.runtime()
        item=await m.save_scene(r,{"name":"Dusk","player":"media_player.kitchen","media_id":"library://playlist/1","lights":["light.desk"]})
        err=ValueError("Occupied")
        err.code="scene_light_busy"
        err.lighting_player="media_player.lounge"
        r.artwork_lighting.configure.side_effect=err
        result=await m.run_scene(r,{"scene_id":item["id"]})
        self.assertEqual(result["code"],"scene_light_busy")
        self.assertEqual(result["lighting_player"],"media_player.lounge")
        self.assertEqual(result["completed"],["playback"])
        r.artwork_lighting.configure.assert_awaited_once_with({"player":"media_player.kitchen","lights":["light.desk"],"enabled":True},scene=True)

    async def test_preflight_prevents_partial_changes_for_unavailable_member(self):
        r = self.runtime()
        item = await m.save_scene(r,{"name":"Party","player":"media_player.kitchen","members":["offline"],"media_id":"library://playlist/1"})
        with self.assertRaises(ValueError): await m.run_scene(r,{"scene_id":item["id"]})
        r.async_apply_group.assert_not_awaited()
        r.async_play_media.assert_not_awaited()

    async def test_volume_before_play_and_single_dispatch(self):
        r = self.runtime(); order=[]
        async def volume(p): order.append(("volume",p["volume_level"]))
        async def play(p, *, configure_player):
            await configure_player()
            order.append(("play",p["media_id"]))
            return {"ok":True}
        r.async_player_command.side_effect=volume;r.async_play_media.side_effect=play
        item=await m.save_scene(r,{"name":"Morning","player":"media_player.kitchen","volume":1,"media_id":"library://playlist/1"})
        result=await m.run_scene(r,{"scene_id":item["id"]})
        self.assertEqual(order,[("volume",.01),("play","library://playlist/1")])
        self.assertTrue(result["ok"])

    async def test_provider_stall_changes_no_speaker_settings(self):
        r=self.runtime()
        item=await m.save_scene(r,{"name":"Morning","player":"media_player.kitchen","members":["media_player.hall"],"media_id":"library://playlist/1","volume":20})
        err=RuntimeError("Slow provider")
        err.code="ma_playlist_delayed"
        r.async_play_media.side_effect=err
        result=await m.run_scene(r,{"scene_id":item["id"]})
        self.assertEqual((result["code"],result["completed"],result["failed_step"]),("ma_playlist_delayed",[],"playback"))
        r.async_apply_group.assert_not_awaited()
        r.async_player_command.assert_not_awaited()

    async def test_failure_reports_completed_steps_without_replaying(self):
        async def timeout(payload, *, configure_player):
            await configure_player()
            raise TimeoutError("MA timeout")
        r=self.runtime();r.async_play_media.side_effect=timeout
        item=await m.save_scene(r,{"name":"Morning","player":"media_player.kitchen","volume":20,"media_id":"library://playlist/1"})
        result=await m.run_scene(r,{"scene_id":item["id"]})
        self.assertFalse(result["ok"]);self.assertEqual(result["failed_step"],"playback")
        self.assertEqual(result["completed"],["volume"])
        self.assertEqual(r.async_play_media.await_count,1)

    async def test_rejects_invalid_volume_and_cross_profile_delete(self):
        r=self.runtime()
        with self.assertRaises(ValueError): await m.save_scene(r,{"name":"Bad","player":"x","volume":101,"media_id":"library://playlist/1"})
        item=await m.save_scene(r,{"name":"Morning","player":"x","media_id":"library://playlist/1"})
        self.assertFalse((await m.delete_scene(r,{"scene_id":item["id"],"profile_id":"other"}))["deleted"])

    async def test_saved_group_recalls_available_members_without_playing_media(self):
        r = self.runtime()
        r._player_snapshot_for_entity = lambda p: {
            "entity_id": p, "attributes": {"can_group_with": ["second", "offline"]}}
        r._resolve_ma_player_id = lambda p: p
        item = await m.save_scene(r, {"kind": "speaker_group", "name": "Downstairs",
                                      "player": "first", "members": ["second", "offline"]})
        self.assertEqual(m.list_scenes(r), [])
        self.assertEqual(m.list_scenes(r, "any", kind="speaker_group"), [item])
        result = await m.run_scene(r, {"kind": "speaker_group", "scene_id": item["id"]})
        self.assertEqual(result["missing"], ["offline"])
        r.async_apply_group.assert_awaited_once_with({"owner": "first", "members": ["second"]})
        r.async_play_media.assert_not_awaited()

    async def test_recall_uses_available_lead_and_validates_saved_members(self):
        r = self.runtime()
        r._player_snapshot_for_entity = lambda p: {
            "entity_id": p, "attributes": {"can_group_with": ["second", "third"]}}
        r._resolve_ma_player_id = lambda p: p
        with self.assertRaisesRegex(ValueError, "Cannot sync"):
            await m.save_scene(r, {"kind": "speaker_group", "name": "Invalid",
                                   "player": "offline", "members": ["incompatible"]})
        item = await m.save_scene(r, {"kind": "speaker_group", "name": "Downstairs",
                                      "player": "offline", "members": ["second", "third"]})
        result = await m.run_scene(r, {"kind": "speaker_group", "scene_id": item["id"]})
        self.assertEqual(result["missing"], ["offline"])
        r.async_apply_group.assert_awaited_once_with({"owner": "second", "members": ["third"]})
