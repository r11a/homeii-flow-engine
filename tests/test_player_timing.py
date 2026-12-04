from pathlib import Path
import runpy
import unittest
pair = runpy.run_path(str(Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/player_timing.py"))["playback_position_pair"]

class PlayerTimingTests(unittest.TestCase):
    def test_current_media_clock_replaces_stale_wiim_clock(self):
        raw = {"elapsed_time":0,"elapsed_time_last_updated":1788988205,"current_media":{"elapsed_time":2,"elapsed_time_last_updated":1788992080}}
        position, stamp = pair(raw)
        self.assertEqual(position, 2)
        self.assertEqual(stamp, "2026-09-09T22:14:40+00:00")
        raw["current_media"]["elapsed_time"] = 0
        self.assertEqual(pair(raw)[0], 0)

    def test_iso_and_milliseconds_keep_position_from_matching_snapshot(self):
        raw = {"elapsed_time":14,"elapsed_time_last_updated":1788992090000,"current_media":{"elapsed_time":2,"elapsed_time_last_updated":"2026-09-09T22:14:40Z"}}
        self.assertEqual(pair(raw), (14, "2026-09-09T22:14:50+00:00"))
        self.assertEqual(pair({"elapsed_time":float("nan")}), (0, None))

    def test_active_queue_media_clock_wins_over_newer_stream_relative_player_clock(self):
        raw = {"elapsed_time": 0, "elapsed_time_last_updated": 1788992091, "current_media": {"queue_item_id": "same-item", "uri": "library://track/1"}}
        queue = {"active": True, "elapsed_time": 12.5, "elapsed_time_last_updated": 1788992090, "current_item": {"queue_item_id": "same-item", "media_item": {"uri": "library://track/1"}}}
        self.assertEqual(pair(raw, queue=queue), (12.5, "2026-09-09T22:14:50+00:00"))
        queue["elapsed_time"] = 0
        self.assertEqual(pair(raw, queue=queue), (0, "2026-09-09T22:14:50+00:00"))

    def test_inactive_or_incomplete_queue_cannot_replace_player_clock(self):
        raw = {"elapsed_time": 8, "elapsed_time_last_updated": 1788992091, "current_media": {"queue_item_id": "same-item"}}
        for queue in (
            {"active": False, "elapsed_time": 12.5, "elapsed_time_last_updated": 1788992092},
            {"active": True, "elapsed_time": 12.5},
            {"active": True, "elapsed_time": float("nan"), "elapsed_time_last_updated": 1788992092},
        ):
            self.assertEqual(pair(raw, queue={**queue, "current_item": {"queue_item_id": "same-item"}}), (8, "2026-09-09T22:14:51+00:00"))

    def test_mismatched_or_unknown_queue_item_keeps_existing_player_clock(self):
        raw = {"elapsed_time": 8, "elapsed_time_last_updated": 1788992091, "current_media": {"queue_item_id": "new-item", "uri": "library://track/1"}}
        for item in ({}, {"queue_item_id": "old-item", "media_item": {"uri": "library://track/1"}}, {"media_item": {"uri": "library://track/2"}}):
            queue = {"active": True, "elapsed_time": 99, "elapsed_time_last_updated": 1788992092, "current_item": item}
            self.assertEqual(pair(raw, queue=queue), (8, "2026-09-09T22:14:51+00:00"))

    def test_uri_matches_legacy_media_without_queue_item_id(self):
        raw = {"elapsed_time": 0, "elapsed_time_last_updated": 1788992091, "current_media": {"uri": "library://track/1"}}
        queue = {"active": True, "elapsed_time": 12.5, "elapsed_time_last_updated": 1788992090, "current_item": {"media_item": {"uri": "library://track/1"}}}
        self.assertEqual(pair(raw, queue=queue), (12.5, "2026-09-09T22:14:50+00:00"))
