"""Exercise the real MA command method with isolated transport boundaries."""
from __future__ import annotations
import ast
import asyncio
from pathlib import Path
import secrets
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

SOURCE = Path(__file__).resolve().parents[1] / 'custom_components/homeii_flow/ma_client.py'
tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MusicAssistantEventClient')
cls.body = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in {'async_command', '_dispatch_command_response', '_guard_pending_playback', '_retain_pending_playback', '_fail_pending_commands'}]
ns = dict(asyncio=asyncio, secrets=secrets, time=time)
module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), cls], type_ignores=[])
exec(compile(ast.fix_missing_locations(module), str(SOURCE), 'exec'), ns)

class CommandLifetimeTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = ns['MusicAssistantEventClient']()
        self.client._authenticated = True
        self.client._ws = SimpleNamespace(closed=False, send_json=AsyncMock())
        self.client._send_lock = asyncio.Lock()
        self.client._pending_commands = {}
        self.client._partial_results = {}
        self.client._pending_playback = {}

    async def test_late_playlist_reply_prevents_stale_commands_piling_up(self):
        with self.assertRaises(RuntimeError) as caught:
            await self.client.async_command('player_queues/play_media', {'queue_id': 'shower', 'media': ['radio_playlist://playlist/seed']}, timeout=.1)
        self.assertEqual(caught.exception.code, 'ma_playback_pending')
        message_id = self.client._ws.send_json.call_args.args[0]['message_id']
        for command, args in (
            ('player_queues/play_media', {'queue_id': 'shower'}),
            ('players/cmd/next', {'player_id': 'shower'}),
            ('player_queues/transfer', {'source_queue_id': 'shower', 'target_queue_id': 'kitchen'}),
        ):
            with self.assertRaises(RuntimeError) as blocked:
                await self.client.async_command(command, args, timeout=.01)
            self.assertEqual(blocked.exception.code, 'ma_playback_busy')
            self.assertFalse(blocked.exception.uncertain)
        self.assertEqual(self.client._ws.send_json.await_count, 1)
        self.client._dispatch_command_response({'message_id': message_id, 'result': None})
        await asyncio.sleep(0)
        self.assertFalse(self.client._pending_commands)
        self.assertFalse(self.client._pending_playback)
        async def respond(payload):
            self.client._dispatch_command_response({'message_id': payload['message_id'], 'result': 'accepted'})
        self.client._ws.send_json.side_effect = respond
        self.assertEqual(await self.client.async_command('players/cmd/next', {'player_id': 'shower'}), 'accepted')

    async def test_pending_playlist_keeps_reads_volume_and_other_rooms_available(self):
        # The timeout must occur after dispatch, even on coarse Windows clocks.
        with self.assertRaises(RuntimeError) as caught:
            await self.client.async_command('player_queues/play_media', {'queue_id': 'shower'}, timeout=.1)
        self.assertEqual(caught.exception.code, 'ma_playback_pending')
        self.client._ws.send_json.assert_awaited_once()
        self.assertIn('shower', self.client._pending_playback)
        async def respond(payload):
            self.client._dispatch_command_response({'message_id': payload['message_id'], 'result': 'ok'})
        self.client._ws.send_json.side_effect = respond
        for command, args in (
            ('player_queues/get', {'queue_id': 'shower'}),
            ('players/cmd/volume_set', {'player_id': 'shower', 'volume_level': 0}),
            ('players/cmd/volume_mute', {'player_id': 'shower', 'muted': True}),
            ('player_queues/play_media', {'queue_id': 'kitchen'}),
        ):
            self.assertEqual(await self.client.async_command(command, args), 'ok')
        self.client._fail_pending_commands('Disconnected')
        await asyncio.sleep(0)
        self.assertFalse(self.client._pending_playback)

    async def test_late_playlist_error_releases_guard_without_replay(self):
        with self.assertRaises(RuntimeError):
            await self.client.async_command('player_queues/play_media', {'queue_id': 'shower'}, timeout=.1)
        self.assertIn('shower', self.client._pending_playback)
        message_id = self.client._ws.send_json.call_args.args[0]['message_id']
        self.client._dispatch_command_response({'message_id': message_id, 'error_code': 25, 'details': 'Rate limited'})
        await asyncio.sleep(0)
        self.assertFalse(self.client._pending_playback)
        self.assertFalse(self.client._pending_commands)
        self.assertEqual(self.client._ws.send_json.await_count, 1)

    async def test_cancelled_caller_does_not_cancel_already_sent_playlist(self):
        sent = asyncio.Event()
        self.client._ws.send_json.side_effect = lambda _: sent.set()
        task = asyncio.create_task(self.client.async_command('player_queues/play_media', {'queue_id': 'shower'}))
        await sent.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIn('shower', self.client._pending_playback)
        self.assertFalse(any(future.cancelled() for future in self.client._pending_playback['shower']))
        self.client._fail_pending_commands('Disconnected')
        await asyncio.sleep(0)
        self.assertFalse(self.client._pending_playback)

    async def test_overlapping_native_selections_keep_guard_until_both_replies(self):
        results=await asyncio.gather(*(
            self.client.async_command('player_queues/play_media', {'queue_id': 'shower'}, timeout=.1)
            for _ in range(2)
        ),return_exceptions=True)
        self.assertTrue(all(isinstance(result,RuntimeError) for result in results))
        first,second=[call.args[0]['message_id'] for call in self.client._ws.send_json.call_args_list]
        self.client._dispatch_command_response({'message_id':second,'error_code':25,'details':'Rate limited'})
        await asyncio.sleep(0)
        with self.assertRaises(RuntimeError) as blocked:
            await self.client.async_command('players/cmd/next', {'player_id':'shower'},timeout=.01)
        self.assertEqual(getattr(blocked.exception,'code',None),'ma_playback_busy')
        self.assertEqual(self.client._ws.send_json.await_count,2)
        self.client._dispatch_command_response({'message_id':first,'result':None})
        await asyncio.sleep(0)
        self.assertFalse(self.client._pending_playback)

    async def test_group_follower_resolves_active_queue_before_transport_after_timeout(self):
        with self.assertRaises(RuntimeError):
            await self.client.async_command('player_queues/play_media', {'queue_id':'leader'},timeout=.1)
        async def reply(payload):
            self.client._dispatch_command_response({'message_id':payload['message_id'],'result':{'queue_id':'leader'}})
        self.client._ws.send_json.side_effect=reply
        with self.assertRaises(RuntimeError) as blocked:
            await self.client.async_command('players/cmd/next', {'player_id':'follower'},timeout=.1)
        self.assertEqual(blocked.exception.code,'ma_playback_busy')
        self.assertEqual([call.args[0]['command'] for call in self.client._ws.send_json.call_args_list],['player_queues/play_media','player_queues/get_active_queue'])
        self.client._fail_pending_commands('Disconnected')
        await asyncio.sleep(0)

    async def test_lock_wait_respects_deadline_without_sending(self):
        await self.client._send_lock.acquire()
        try:
            with self.assertRaisesRegex(RuntimeError, 'command timed out'):
                await asyncio.wait_for(self.client.async_command('players/cmd/play', timeout=.02), .5)
            self.client._ws.send_json.assert_not_awaited()
            self.assertFalse(self.client._pending_commands)
            self.assertFalse(self.client._partial_results)
        finally:
            self.client._send_lock.release()

    async def test_send_stall_respects_deadline_and_cancels_future(self):
        futures = []
        async def blocked_send(payload):
            futures.append(self.client._pending_commands[payload['message_id']])
            await asyncio.Event().wait()
        self.client._ws.send_json.side_effect = blocked_send
        with self.assertRaisesRegex(RuntimeError, 'command timed out'):
            await asyncio.wait_for(self.client.async_command('players/cmd/play', timeout=.02), .5)
        self.assertTrue(futures[0].cancelled())
        self.assertFalse(self.client._pending_commands)

    async def test_success_returns_response_and_cleans_up(self):
        async def respond(payload):
            self.client._pending_commands[payload['message_id']].set_result({'ok': True})
        self.client._ws.send_json.side_effect = respond
        self.assertEqual(await self.client.async_command('players/all'), {'ok': True})
        self.assertFalse(self.client._pending_commands)
        self.assertFalse(self.client._partial_results)

    async def test_legacy_playlist_stream_combines_partial_chunks_once(self):
        async def respond(payload):
            message_id = payload['message_id']
            for chunk, partial in (([{'uri': 'library://track/1'}], True), ([{'uri': 'library://track/2'}], True), ([], False)):
                self.client._dispatch_command_response({'message_id': message_id, 'result': chunk, 'partial': partial})
                if partial:
                    self.assertFalse(self.client._pending_commands[message_id].done())
        self.client._ws.send_json.side_effect = respond
        result = await self.client.async_command('music/playlists/playlist_tracks', {'item_id': '4', 'provider_instance_id_or_domain': 'library'})
        self.assertEqual(result, [{'uri': 'library://track/1'}, {'uri': 'library://track/2'}])
        self.assertFalse(self.client._pending_commands)
        self.assertFalse(self.client._partial_results)

    async def test_caller_cancellation_cleans_up_pending_future(self):
        started = asyncio.Event()
        futures = []
        async def sent(payload):
            futures.append(self.client._pending_commands[payload['message_id']])
            started.set()
        self.client._ws.send_json.side_effect = sent
        task = asyncio.create_task(self.client.async_command('players/all'))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(futures[0].cancelled())
        self.assertFalse(self.client._pending_commands)

    async def test_expired_command_is_never_sent(self):
        with self.assertRaisesRegex(RuntimeError, 'command timed out'):
            await self.client.async_command('players/cmd/play', timeout=0)
        self.client._ws.send_json.assert_not_awaited()
        self.assertFalse(self.client._pending_commands)

    async def test_server_permission_code_survives_the_command_boundary(self):
        async def respond(payload):
            self.client._dispatch_command_response({'message_id':payload['message_id'], 'error_code':22, 'details':'Player permission required'})
        self.client._ws.send_json.side_effect = respond
        with self.assertRaises(RuntimeError) as caught:
            await self.client.async_command('players/cmd/play')
        self.assertEqual(getattr(caught.exception, 'ma_error_code', None), 22)

    async def test_timeout_after_send_reports_uncertain_dispatch(self):
        with self.assertRaises(RuntimeError) as caught:
            await self.client.async_command('players/cmd/play_announcement', timeout=.02)
        self.assertTrue(getattr(caught.exception, 'uncertain', False))

    async def test_timeout_before_send_is_not_uncertain_dispatch(self):
        with self.assertRaises(RuntimeError) as caught:
            await self.client.async_command('players/cmd/play_announcement', timeout=0)
        self.assertFalse(getattr(caught.exception, 'uncertain', False))
