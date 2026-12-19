import runpy
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

mf = runpy.run_path(str(Path(__file__).parents[1] / "custom_components/homeii_flow/my_flow.py"))
now = datetime(2026, 12, 19, 8)
room = "media_player.room"


def song(n):
    return {"name": f"Song {n}", "uri": f"library://track/{n}"}


class MyFlowTests(unittest.IsolatedAsyncioTestCase):
    def test_no_background_history_without_opt_in(self):
        runtime = SimpleNamespace(_storage={})
        mf["observe"](runtime, [], now)
        self.assertEqual(runtime._storage, {})

    def test_room_limits_and_no_buffering(self):
        history = {room: []}
        runtime = SimpleNamespace(_storage={"my_flow_rooms": history})
        player = {"entity_id": room, "state": "playing", "media_content_id": song(1)["uri"]}
        for sec in (0,30,60,90):
            mf["observe"](runtime, [player], now+timedelta(seconds=sec))
        self.assertEqual(len(history[room]), 1)
        for sec in (120,150):
            mf["observe"](runtime, [dict(player,state="buffering")], now+timedelta(seconds=sec))
        self.assertEqual(len(history[room]), 1)
        self.assertEqual(mf["build_mixes"]({},history[room],"today")["mixes"],{"room":[0],"morning":[0]})
        mf["observe"](runtime, [], now+timedelta(days=90))
        self.assertEqual(history[room], [])

    def test_dedup_order_and_blocked_tracks(self):
        r = mf["build_mixes"]({"recent":[song(2)],"favorites":[song(2),song(3)],
            "top":[{"item":song(4)},song(4)],"classics":[song(1),song(4),song(3)],
            "library":[song(5),dict(song(8),available=False),{"uri":"file://track/test"}]}, [], "today")
        values = {k:[r["tracks"][i]["name"] for i in ids] for k,ids in r["mixes"].items()}
        self.assertEqual(values["repeat"],["Song 4"])
        self.assertEqual(values["forgotten"],["Song 3"])
        self.assertEqual(values["rediscover"],["Song 1"])
        self.assertEqual(values["fresh"],["Song 5"])

    def test_days_and_player_permissions(self):
        days = {"2026-12-18":{"players":{room:{"total_seconds":120},"other":{"total_seconds":240}}}}
        r = mf["summary"](days,now,lambda e:e==room)
        self.assertEqual(len(r["days"]),7)
        self.assertEqual(r["days"][-2]["minutes"],2)
        self.assertEqual(len(r["rooms"]),1)

    async def test_older_ma_and_private_history(self):
        runtime = SimpleNamespace(_storage={"my_flow_rooms":{room:[song(4)]}},
            async_get_library=AsyncMock(return_value={"items":[song(1)]}),
            async_music_assistant_command=AsyncMock())
        r = await mf["dashboard"](runtime,now,"profile",room,lambda e:True,"UTC",False)
        self.assertIsNone(r["tracking"])
        self.assertNotIn("room",r["mixes"])
        self.assertIn("favorites",r["mixes"])
        runtime.async_music_assistant_command.assert_not_called()

    async def test_partial_results_permitted_only(self):
        runtime = SimpleNamespace(_storage={},_ma_capabilities={"commands":{
            "statistics/top_items":{"available":True,"permitted":False},
            "statistics/play_history":{"available":True}}},
            async_get_library=AsyncMock(return_value={"items":[song(1)]}),
            async_music_assistant_command=AsyncMock(side_effect=TimeoutError()))
        r = await mf["dashboard"](runtime,now,"profile",room,lambda e:True,"UTC",True)
        self.assertTrue(r["partial"])
        self.assertFalse(r["tracking"])
        runtime.async_music_assistant_command.assert_awaited_once()
