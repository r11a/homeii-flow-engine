"""Search empty responses must not hide late MA provider results."""
from __future__ import annotations

import ast
import asyncio
import copy
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

SOURCE = Path(__file__).resolve().parents[1] / 'custom_components/homeii_flow/runtime.py'
tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
METHODS = ('async_get_search', '_async_fetch_search', 'async_stop_orchestration')
methods = [node for cls in tree.body if isinstance(cls, ast.ClassDef) and cls.name == 'HomeiiFlowRuntime'
           for node in cls.body if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name in METHODS]
namespace = dict(time=time, asyncio=asyncio, copy=copy, Any=object, DEFAULT_PROFILE_ID='default', _safe_list=lambda value: value if isinstance(value, list) else [], _clean_string=lambda value: str(value or '').strip())
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *methods], type_ignores=[])), str(SOURCE), 'exec'), namespace)

class Runtime:
    pass
for name in METHODS:
    if name in namespace:setattr(Runtime,name,namespace[name])

def runtime_for(command):
    runtime=Runtime();runtime._search_cache={}
    runtime.hass=SimpleNamespace(async_create_task=asyncio.create_task)
    runtime._orchestration_unsub=None
    runtime._music_assistant_provider_ids=AsyncMock(return_value=['spotify-test'])
    runtime.async_music_assistant_command=command
    runtime.normalize_search_response=lambda data,**kw:{'data':data,'groups':{},'items':data if isinstance(data,list) else []}
    return runtime


class SearchRuntimeTests(IsolatedAsyncioTestCase):
    async def test_empty_provider_result_does_not_mask_the_next_response(self):
        runtime = Runtime()
        runtime.hass=SimpleNamespace(async_create_task=asyncio.create_task)
        runtime._search_cache = {}
        runtime._music_assistant_provider_ids = AsyncMock(return_value=['spotify-test'])
        runtime.async_music_assistant_command = AsyncMock(side_effect=[{'data': []}, {'data': [{'name': 'אביתר בנאי'}]}])
        runtime.normalize_search_response = lambda data, **kwargs: {'data': data, 'groups': {}, 'items': data}
        payload = {'query': 'אביתר בנאי', 'provider_only': True}
        self.assertEqual((await runtime.async_get_search(payload))['items'], [])
        self.assertEqual((await runtime.async_get_search(payload))['items'][0]['name'], 'אביתר בנאי')
        self.assertEqual(runtime.async_music_assistant_command.await_count, 2)
        self.assertEqual(runtime.async_music_assistant_command.call_args.args[0]['args']['search_query'], 'אביתר בנאי')
        await runtime.async_get_search(payload)
        self.assertEqual(runtime.async_music_assistant_command.await_count, 2)

    async def test_matching_searches_share_one_request_even_when_one_caller_leaves(self):
        entered,release=asyncio.Event(),asyncio.Event()
        async def command(payload):
            entered.set();await release.wait();return {'data':[{'name':'Found'}]}
        runtime=runtime_for(AsyncMock(side_effect=command));payload={'query':'music'}
        first=asyncio.create_task(runtime.async_get_search(payload));await entered.wait()
        second=asyncio.create_task(runtime.async_get_search(payload));await asyncio.sleep(0)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):await first
        release.set();result=await second
        self.assertEqual(result['items'][0]['name'],'Found')
        self.assertEqual(runtime.async_music_assistant_command.await_count,1)

    async def test_cached_results_are_not_shared_between_profiles_or_mutable_callers(self):
        runtime=runtime_for(AsyncMock(return_value={'data':[{'name':'Found'}]}))
        first=await runtime.async_get_search({'query':'music','profile_id':'one'})
        first['items'].clear()
        again=await runtime.async_get_search({'query':'music','profile_id':'one'})
        self.assertEqual(len(again['items']),1)
        await runtime.async_get_search({'query':'music','profile_id':'two'})
        self.assertEqual(runtime.async_music_assistant_command.await_count,2)

    async def test_rate_limited_search_is_not_reported_as_a_successful_empty_match(self):
        error=RuntimeError('Rate limited');error.code='ma_rate_limited'
        runtime=runtime_for(AsyncMock(side_effect=error))
        result=await runtime.async_get_search({'query':'music','provider_only':True})
        self.assertEqual(result['status']['state'],'rate_limited')
        self.assertFalse(result['attempts'][0]['ok'])
        self.assertEqual(runtime._search_cache,{})

    async def test_unloading_cancels_shared_search_instead_of_leaking_it(self):
        entered=asyncio.Event()
        async def command(payload):
            entered.set();await asyncio.Event().wait()
        runtime=runtime_for(AsyncMock(side_effect=command))
        pending=asyncio.create_task(runtime.async_get_search({'query':'music'}))
        await entered.wait()
        runtime.async_stop_orchestration()
        await asyncio.sleep(0)
        try:
            self.assertFalse(runtime._search_inflight)
            with self.assertRaises(asyncio.CancelledError):await pending
        finally:
            for task in runtime._search_inflight.values():task.cancel()
            pending.cancel()

    async def test_slow_empty_provider_response_is_delayed_not_no_matches(self):
        runtime=runtime_for(AsyncMock(return_value={'data':[]}))
        original=namespace['time']
        namespace['time']=SimpleNamespace(monotonic=time.monotonic,perf_counter=iter([0,8]).__next__)
        try:
            result=await runtime.async_get_search({'query':'music','provider_only':True})
        finally:namespace['time']=original
        self.assertEqual(result['status']['state'],'delayed')
        self.assertEqual(result['cache']['ttl'],0)
        self.assertFalse(runtime._search_cache)

    async def test_mutation_during_search_does_not_repopulate_invalidated_cache(self):
        entered,release=asyncio.Event(),asyncio.Event()
        async def command(payload):
            entered.set();await release.wait();return {'data':[{'name':'Found'}]}
        runtime=runtime_for(AsyncMock(side_effect=command));runtime._media_mutation_revision=0
        pending=asyncio.create_task(runtime.async_get_search({'query':'music'}))
        await entered.wait();runtime._media_mutation_revision=1;release.set()
        self.assertEqual((await pending)['items'][0]['name'],'Found')
        self.assertFalse(runtime._search_cache)
