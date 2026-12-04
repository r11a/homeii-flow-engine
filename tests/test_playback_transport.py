"""User transport intents survive a device's delayed startup report."""
import asyncio
import runpy
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

PlaybackRequests = runpy.run_path(str(Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/playback_requests.py"))["PlaybackRequests"]


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_does_not_wait_for_media_verification(self):
        requests = PlaybackRequests()
        verifying, finish = asyncio.Event(), asyncio.Event()
        async def verify(result, current):
            verifying.set()
            await finish.wait()
            current()
            return result
        media = asyncio.create_task(requests.run('speaker', AsyncMock(return_value='accepted'), verify))
        await asyncio.wait_for(verifying.wait(), .5)
        stop = AsyncMock()
        await asyncio.wait_for(requests.transport('speaker', 'stop', stop, AsyncMock()), .1)
        stop.assert_awaited_once()
        finish.set()
        with self.assertRaisesRegex(RuntimeError, 'newer'):
            await media

    async def test_stop_discards_media_selections_queued_before_it(self):
        requests = PlaybackRequests()
        entered, release = asyncio.Event(), asyncio.Event()
        async def dispatch():
            entered.set(); await release.wait()
        first = asyncio.create_task(requests.run('speaker', dispatch))
        await entered.wait()
        second_send = AsyncMock()
        second = asyncio.create_task(requests.run('speaker', second_send))
        await asyncio.sleep(0)
        stop = asyncio.create_task(requests.transport('speaker', 'stop', AsyncMock(), AsyncMock()))
        await asyncio.sleep(0); release.set()
        await first
        with self.assertRaisesRegex(RuntimeError, 'newer'):
            await second
        await stop
        second_send.assert_not_awaited()

    async def test_pause_still_waits_for_native_dispatch_but_not_verification(self):
        requests = PlaybackRequests()
        verifying, finish = asyncio.Event(), asyncio.Event()
        async def verify(result, current):
            verifying.set(); await finish.wait(); current()
        media = asyncio.create_task(requests.run('speaker', AsyncMock(), verify))
        await asyncio.wait_for(verifying.wait(), .5)
        pause = AsyncMock()
        await asyncio.wait_for(requests.transport('speaker','pause',pause,AsyncMock(side_effect=[{'state':'playing'},{'state':'paused'}])), .2)
        pause.assert_awaited_once(); finish.set()
        with self.assertRaisesRegex(RuntimeError,'newer'):
            await media

    async def test_pause_waits_for_device_after_play_ack_and_is_sent_once(self):
        requests = PlaybackRequests()
        dispatch = AsyncMock()
        read = AsyncMock(side_effect=[{"state": "idle"}, {"playback_state": "playing"}, {"state": "paused"}])
        await requests.transport("speaker", "play", dispatch, read)
        pause = AsyncMock()
        await requests.transport("speaker", "pause", pause, read)
        pause.assert_awaited_once()
        self.assertEqual(read.await_count, 3)

    async def test_normal_pause_does_not_add_read_or_delay(self):
        requests = PlaybackRequests()
        pause, read = AsyncMock(), AsyncMock()
        await requests.transport("speaker", "pause", pause, read)
        pause.assert_awaited_once()
        read.assert_not_awaited()

    async def test_media_start_and_pause_share_existing_player_lock(self):
        requests = PlaybackRequests()
        started, release = asyncio.Event(), asyncio.Event()
        async def select():
            started.set()
            await release.wait()
        media = asyncio.create_task(requests.run("speaker", select))
        await started.wait()
        pause = AsyncMock()
        pending = asyncio.create_task(requests.transport("speaker", "pause", pause, AsyncMock(side_effect=[{"state": "playing"}, {"state": "paused"}])))
        await asyncio.sleep(0)
        pause.assert_not_awaited()
        release.set()
        await asyncio.gather(media, pending)
        pause.assert_awaited_once()

    async def test_new_play_cancels_waiting_pause_without_late_mutation(self):
        requests = PlaybackRequests()
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        reading, release = asyncio.Event(), asyncio.Event()
        async def state():
            reading.set()
            await release.wait()
            return {"state": "playing"}
        pause = AsyncMock()
        pending = asyncio.create_task(requests.transport("speaker", "pause", pause, state))
        await reading.wait()
        latest = asyncio.create_task(requests.transport("speaker", "play", AsyncMock(), AsyncMock()))
        await asyncio.sleep(0)
        release.set()
        with self.assertRaisesRegex(RuntimeError, "newer"):
            await pending
        await latest
        pause.assert_not_awaited()

    async def test_failed_pause_is_never_replayed(self):
        requests = PlaybackRequests()
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        pause = AsyncMock(side_effect=TimeoutError("uncertain"))
        with self.assertRaises(TimeoutError):
            await requests.transport("speaker", "pause", pause, AsyncMock(return_value={"state": "playing"}))
        pause.assert_awaited_once()

    async def test_timeout_has_no_late_background_pause(self):
        requests = PlaybackRequests()
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        requests.startup_timeout = .01
        pause = AsyncMock()
        with self.assertRaisesRegex(RuntimeError, "ready"):
            await requests.transport("speaker", "pause", pause, AsyncMock(return_value={"state": "idle"}))
        pause.assert_not_awaited()

    async def test_other_players_are_independent(self):
        requests = PlaybackRequests()
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        read = AsyncMock()
        await requests.transport("other", "pause", AsyncMock(), read)
        read.assert_not_awaited()

    async def test_two_next_presses_are_not_coalesced_into_one_skip(self):
        requests = PlaybackRequests()
        entered, release = asyncio.Event(), asyncio.Event()
        async def play():
            entered.set()
            await release.wait()
        start = asyncio.create_task(requests.transport("speaker", "play", play, AsyncMock()))
        await entered.wait()
        skip = AsyncMock()
        first = asyncio.create_task(requests.transport("speaker", "next", skip, AsyncMock()))
        second = asyncio.create_task(requests.transport("speaker", "next", skip, AsyncMock()))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(start, first, second)
        self.assertEqual(skip.await_count, 2)

    async def test_acknowledged_but_ignored_startup_pause_gets_one_verified_correction(self):
        requests = PlaybackRequests()
        requests.pause_correction_delay = 0
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        read = AsyncMock(side_effect=[{"state": "playing"}, {"state": "playing"}, {"state": "paused"}])
        pause = AsyncMock()
        await requests.transport("speaker", "pause", pause, read)
        self.assertEqual(pause.await_count, 2)
        self.assertEqual(read.await_count, 3)

    async def test_no_correction_after_state_read_failure(self):
        requests = PlaybackRequests()
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        pause = AsyncMock()
        with self.assertRaisesRegex(RuntimeError, "confirm"):
            await requests.transport("speaker", "pause", pause, AsyncMock(side_effect=[{"state": "playing"}, TimeoutError("read failed")]))
        pause.assert_awaited_once()

    async def test_no_correction_if_an_external_selection_changed_the_media(self):
        requests = PlaybackRequests()
        requests.pause_correction_delay = 0
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        read = AsyncMock(side_effect=[{"state": "playing", "current_media": {"uri": "old"}}, {"state": "playing", "current_media": {"uri": "new"}}])
        pause = AsyncMock()
        with self.assertRaisesRegex(RuntimeError, "changed"):
            await requests.transport("speaker", "pause", pause, read)
        pause.assert_awaited_once()

    async def test_unconfirmed_correction_is_bounded_and_never_claims_success(self):
        requests = PlaybackRequests()
        requests.pause_correction_delay = 0
        requests.pause_confirmation_timeout = .02
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        pause = AsyncMock()
        with self.assertRaisesRegex(RuntimeError, "confirm"):
            await requests.transport("speaker", "pause", pause, AsyncMock(return_value={"state": "playing"}))
        self.assertEqual(pause.await_count, 2)

    async def test_new_play_cancels_confirmation_without_a_corrective_pause(self):
        requests = PlaybackRequests()
        requests.pause_correction_delay = 0
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        reading, release = asyncio.Event(), asyncio.Event()
        reads = 0
        async def state():
            nonlocal reads
            reads += 1
            if reads > 1:
                reading.set()
                await release.wait()
            return {"state": "playing"}
        pause = AsyncMock()
        pending = asyncio.create_task(requests.transport("speaker", "pause", pause, state))
        await reading.wait()
        latest = asyncio.create_task(requests.transport("speaker", "play", AsyncMock(), AsyncMock()))
        await asyncio.sleep(0)
        release.set()
        with self.assertRaisesRegex(RuntimeError, "newer"):
            await pending
        await latest
        pause.assert_awaited_once()

    async def test_stale_paused_report_during_resume_is_not_a_ready_device(self):
        requests = PlaybackRequests()
        await requests.transport("speaker", "play", AsyncMock(), AsyncMock())
        read = AsyncMock(side_effect=[{"state": "paused"}, {"state": "playing"}, {"state": "paused"}])
        pause = AsyncMock()
        await requests.transport("speaker", "pause", pause, read)
        self.assertEqual(read.await_count, 3)
        pause.assert_awaited_once()
