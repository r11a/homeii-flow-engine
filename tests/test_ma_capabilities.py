"""Capability discovery must distinguish absence, permission and unknown state."""
import asyncio
import ast
import copy
import time
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow/ma_capabilities.py"


class CapabilitiesTests(unittest.IsolatedAsyncioTestCase):
    def module(self):
        self.assertTrue(SOURCE.exists(), "Capability discovery is missing")
        return runpy.run_path(str(SOURCE))

    def test_unknown_is_not_false_and_guest_scope_is_authoritative(self):
        build = self.module()["build_capabilities"]
        unknown = build({}, None, None, None, None, None)
        self.assertIsNone(unknown["features"]["bookmarks"])
        self.assertIsNone(unknown["user"]["role"])
        result = build({"server_version": "2.11.0rc1"}, [
            {"command": "players/sleep_timer/set", "parameters": [{"name": "mode"}], "required_scope": "players.control"},
            {"command": "music/bookmarks", "parameters": [], "required_scope": "library.read"},
        ], {"role": "guest", "username": "secret", "player_filter": ["kitchen"]}, {"guest": ["library.read"]}, [], [])
        self.assertFalse(result["features"]["sleep_timer"])
        self.assertTrue(result["features"]["bookmarks"])
        self.assertFalse(result["features"]["live_sources"])
        self.assertFalse(result["commands"]["players/sleep_timer/set"]["permitted"])
        self.assertNotIn("secret", repr(result))
        self.assertEqual(result["user"]["player_filter"], ["kitchen"])

    def test_only_safe_provider_menu_and_mcp_metadata_are_retained(self):
        build = self.module()["build_capabilities"]
        result = build({}, [], None, None, [
            {"instance_id": "sp", "domain": "spotify", "available": True, "supported_features": ["playlist_tracks_move"], "token": "secret"},
            {"instance_id": "mcp", "domain": "mcp_server", "available": True, "private_path": "secret"},
        ], [{"domain": "spotify", "menu_actions": [{"id": "share", "name": "Share", "media_types": ["track"], "scope": "library.read", "requires_player": False, "script": "secret"}]}])
        self.assertTrue(result["features"]["mcp"])
        self.assertEqual(result["mcp"]["endpoint_path"], "/mcp")
        self.assertEqual(result["providers"][0]["menu_actions"][0]["id"], "share")
        self.assertNotIn("secret", repr(result))

    async def test_discovery_failure_reports_error_without_inventing_empty_support(self):
        discover = self.module()["discover_capabilities"]
        class Client:
            def snapshot(self): return {"server_version": "2.10"}
            async def async_command(self, command, args, **kwargs):
                if command == "auth/me": return {"role": "user"}
                raise RuntimeError("not supported")
        async def docs(): raise RuntimeError("unavailable")
        result = await discover(Client(), docs)
        self.assertFalse(result["discovery"]["commands"])
        self.assertIsNone(result["features"]["sleep_timer"])
        self.assertTrue(result["discovery"]["errors"])

    async def test_slow_capability_discovery_does_not_delay_playback_bootstrap(self):
        runtime_source = SOURCE.with_name("runtime.py")
        tree = ast.parse(runtime_source.read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HomeiiFlowRuntime")
        cls.body = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in {"async_ma_capabilities", "async_bootstrap_snapshot"}]
        release = asyncio.Event()
        async def discover(*_):
            await release.wait()
            return {"features": {"bookmarks": True}}
        namespace = {"asyncio": asyncio, "time": time, "copy": copy, "discover_capabilities": discover}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), cls], type_ignores=[])), str(runtime_source), "exec"), namespace)
        runtime = namespace["HomeiiFlowRuntime"]()
        tasks = []
        def create_task(coro):
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task
        runtime.hass = SimpleNamespace(async_create_task=create_task)
        runtime._music_assistant_client = SimpleNamespace(snapshot=lambda: {"server_version": "rc1"})
        runtime._async_music_assistant_server_info = AsyncMock()
        runtime.async_players_snapshot = AsyncMock(return_value={"players": ["kitchen"]})
        runtime._async_music_assistant_contract_probe = AsyncMock()
        runtime.required_connections_snapshot = lambda: {}
        runtime.context = lambda **_: {}
        try:
            result = await asyncio.wait_for(runtime.async_bootstrap_snapshot(), .1)
            self.assertEqual(result["player_snapshot"]["players"], ["kitchen"])
        finally:
            release.set()
            await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
