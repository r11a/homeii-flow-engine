"""Exercise HA principal binding without a Home Assistant installation."""
import ast
from pathlib import Path
import runpy
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1] / "custom_components/homeii_flow"
registry = runpy.run_path(str(ROOT / "instance_registry.py"))
resolve = registry["resolve_session"]
denied = registry["FamilyAccessDenied"]


def user(key, admin=False):
    return NS(id=key, name=key, is_admin=admin, is_active=True, system_generated=False)


def runtime(instance, scope, role):
    return NS(entries=[NS(instance_id=instance, profile_id="bedroom")], family_scope=scope,
              _music_assistant_client=NS(family_role=role),
              async_ma_capabilities=AsyncMock(return_value={"user": {"role": role}}),
              async_players_snapshot=AsyncMock(return_value={"players": [{"entity_id": "media_player.room"}]}))


class FamilySessionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner = user("owner", True)
        self.child = user("child")
        self.primary = runtime("main", None, "admin")
        self.member = runtime("kid", "scope1", "user")
        self.entry = NS(entry_id="B", options={"family_user_id": "child", "family_scope": "scope1"})
        self.entries = [NS(entry_id="A", options={}), self.entry]
        self.hass = NS(
            data={"homeii_flow": {"runtime": self.primary, "instance_runtimes": {"A": self.primary, "B": self.member}}},
            config_entries=NS(async_entries=lambda _: self.entries),
            auth=NS(async_get_user=AsyncMock(return_value=self.child), async_get_users=AsyncMock(return_value=[self.child, self.owner])),
        )

    def test_automatic_route_pins_profile_and_ignores_spoofed_user(self):
        payload = {"user_id": "owner", "is_admin": True}
        self.assertIs(resolve(self.hass, self.child, payload), self.member)
        self.assertEqual((payload["instance_id"], payload["profile_id"]), ("kid", "bedroom"))
        for request in ({"instance_id": "main"}, {"profile_id": "adult"}):
            with self.assertRaises(denied):
                resolve(self.hass, self.child, request)

    def test_disabled_ambiguous_unassigned_and_stale_sessions_never_fall_back(self):
        for principal in (user("other"), None):
            with self.assertRaises(denied):
                resolve(self.hass, principal, {})
        for role in ("admin", "service", "guest", "custom", None):
            self.member._music_assistant_client.family_role = role
            with self.assertRaises(denied):
                resolve(self.hass, self.child, {})
        self.member._music_assistant_client.family_role = "user"
        self.entries[0].options["family_user_id"] = "child"
        with self.assertRaises(denied):
            resolve(self.hass, self.child, {})
        self.entries[0].options.clear()
        self.entry.options["family_scope"] = "new"
        with self.assertRaises(denied):
            resolve(self.hass, self.child, {})
        self.entry.options["family_scope"] = "scope1"
        self.member.entries.clear()
        with self.assertRaises(denied):
            resolve(self.hass, self.child, {})

    def test_admin_and_legacy_explicit_routing(self):
        self.assertIs(resolve(self.hass, self.owner, {"instance_id": "main"}), self.primary)
        self.assertIs(resolve(self.hass, self.owner, {"instance_id": "kid"}), self.member)
        self.entry.options.clear()
        self.assertIs(resolve(self.hass, self.child, {"instance_id": "main"}), self.primary)
        self.assertIs(resolve(self.hass, self.child, {"instance_id": "kid"}), self.member)
        self.assertIs(resolve(self.hass, self.child, {}), self.primary)

    async def test_ha_service_target_and_unattended_automation(self):
        route = registry["resolve_service_session"]
        payload = {"profile_id": "default"}
        self.assertIs(await route(self.hass, NS(user_id="child"), payload), self.member)
        self.assertEqual(payload["profile_id"], "bedroom")
        with self.assertRaises(denied):
            await route(self.hass, NS(user_id="child"), {"instance_id": "main"})
        self.assertIs(await route(self.hass, NS(user_id=None), {"instance_id": "main"}), self.primary)

    async def test_config_flow_rejects_privileged_tokens_and_duplicate_assignments(self):
        tree = ast.parse((ROOT / "config_flow.py").read_text(encoding="utf8"))
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_step_family")
        ns = {"DOMAIN": "homeii_flow", "_runtime_from_hass": lambda *_: self.member,
              "uuid4": uuid4, "vol": Mock(), "CONF_INSTANCE_ID": "instance_id",
              "DEFAULT_INSTANCE_ID": "default", "_profile_id": lambda _: "bedroom"}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "config_flow.py", "exec"), ns)
        step = ns["async_step_family"]
        self.entry.data = {}
        flow = NS(_config_entry=self.entry, hass=self.hass,
                  async_create_entry=lambda **kw: kw, async_show_form=lambda **kw: kw)
        data = {"family_user_id": "child", "family_player": "media_player.room"}
        options = (await step(flow, data))["data"]
        self.assertEqual(options["family_player"], "media_player.room")
        self.assertEqual(options["family_scope"], "scope1")
        self.entries[0].options["family_user_id"] = "child"
        self.assertEqual((await step(flow, data))["errors"]["family_user_id"], "family_duplicate")
        self.entries[0].options.clear()
        self.member.async_ma_capabilities.return_value = {"user": {"role": "admin"}}
        self.assertEqual((await step(flow, data))["errors"]["base"], "family_role")
        self.member.async_ma_capabilities.return_value = {"user": {"role": "guest"}}
        self.assertEqual((await step(flow, data))["errors"]["base"], "family_guest")
        self.assertEqual((await step(flow, {"family_user_id": "admin_only"}))["data"], {"family_user_id": "admin_only"})


    async def test_websocket_and_http_bootstrap_use_only_authenticated_principal(self):
        active = NS(user=self.child, send_error=Mock(), send_result=Mock())
        self.member.async_bootstrap_snapshot = AsyncMock(return_value={"instance_id": "kid"})
        ns = {**registry, "CONF_INSTANCE_ID": "instance_id", "CONF_PROFILE_ID": "profile_id",
              "KEY_HASS_USER": "hass_user", "Unauthorized": PermissionError,
              "websocket_api": NS(current_connection=NS(get=lambda: active)),
              "HomeAssistantView": object, "web": NS(HTTPForbidden=PermissionError, json_response=lambda result: result)}
        for file, names in [("websocket_api.py", {"_runtime", "websocket_get_bootstrap"}),
                            ("__init__.py", {"HomeiiFlowCommandView"})]:
            tree = ast.parse((ROOT / file).read_text(encoding="utf8"))
            nodes = [node for node in tree.body if getattr(node, "name", "") in names]
            for node in nodes:
                node.decorator_list = []
            future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
            code = ast.fix_missing_locations(ast.Module(body=[future, *nodes], type_ignores=[]))
            exec(compile(code, file, "exec"), ns)
        await ns["websocket_get_bootstrap"](self.hass, active, {"id": 1, "instance_id": "main"})
        active.send_error.assert_called_once()
        self.assertEqual(active.send_error.call_args.args[1], "unauthorized")
        self.member.async_bootstrap_snapshot.assert_not_awaited()
        await ns["websocket_get_bootstrap"](self.hass, active, {"id": 2})
        self.member.async_bootstrap_snapshot.assert_awaited_once_with(instance_id="kid", profile_id="bedroom")
        view = ns["HomeiiFlowCommandView"](self.hass)
        request = NS(json=AsyncMock(return_value={"user_id": "owner"}), get=lambda key: self.child)
        self.assertEqual(await view.post(request, "bootstrap/get"), {"instance_id": "kid"})
        request.json.return_value = {"instance_id": "main"}
        ns["web"].HTTPForbidden = lambda **kwargs: PermissionError(kwargs["text"])
        with self.assertRaises(PermissionError):
            await view.post(request, "bootstrap/get")
