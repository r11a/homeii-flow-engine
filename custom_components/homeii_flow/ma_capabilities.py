"""Live, presentation-safe Music Assistant API and permission discovery.

Command presence is separate from permission and provider support. None means
unknown (for example an older server without the documentation endpoint).
"""
from __future__ import annotations

import asyncio


def command_support(capabilities, command, parameter=None):
    """Return verified support, absence, or unknown without a version guess."""
    if not capabilities or not capabilities.get("discovery", {}).get("commands"):
        return None
    entry = capabilities.get("commands", {}).get(command)
    if not entry or entry.get("permitted") is False:
        return False
    return parameter is None or parameter in entry.get("parameters", [])


def build_capabilities(server, commands, user, roles, providers, manifests):
    """Normalize only public metadata; never persist auth or provider payloads."""
    discovered = isinstance(commands, list)
    role = user.get("role") if isinstance(user, dict) else None
    scopes = roles.get(role) if isinstance(roles, dict) and role else None
    permissions_known = isinstance(scopes, list)
    scopes = [str(item) for item in scopes] if permissions_known else []
    catalog = {}
    for command in commands or []:
        if not isinstance(command, dict) or not isinstance(command.get("command"), str):
            continue
        scope = command.get("required_scope")
        permitted = None
        if permissions_known:
            permitted = not scope or "*" in scopes or any(item.strip() in scopes for item in str(scope).split(" or "))
        params = [item for item in command.get("parameters", []) if isinstance(item, dict) and isinstance(item.get("name"), str)]
        catalog[command["command"]] = {
            "available": True, "required_scope": scope, "permitted": permitted,
            "parameters": [item["name"] for item in params],
            "parameter_schema": [{key: item.get(key) for key in ("name", "type", "required")} for item in params],
        }

    def supported(command, parameter=None):
        if not discovered:
            return None
        entry = catalog.get(command)
        if not entry or entry["permitted"] is False:
            return False
        return parameter is None or parameter in entry["parameters"]

    manifest_by_domain = {item.get("domain"): item for item in manifests or [] if isinstance(item, dict)}
    safe_providers = []
    for provider in providers or []:
        if not isinstance(provider, dict):
            continue
        safe = {key: provider.get(key) for key in ("instance_id", "domain", "name", "type", "available", "supported_features")}
        safe["supported_features"] = provider.get("supported_features") or []
        manifest = manifest_by_domain.get(provider.get("domain"), {})
        safe["menu_actions"] = [
            {key: action.get(key) for key in ("id", "name", "label", "icon", "media_types", "scope", "requires_player")}
            for action in manifest.get("menu_actions", []) if isinstance(action, dict)
        ]
        safe_providers.append(safe)
    mcp_domains = {item.get("domain") for item in safe_providers if item.get("available") is not False} & {"mcp_server", "fastmcp_server"}
    mcp = bool(mcp_domains) if isinstance(providers, list) else None
    features = {
        "play_from_here": supported("player_queues/play_media", "start_item"),
        "playlist_editing": supported("music/playlists/add_playlist_tracks"),
        "playlist_reorder": supported("music/playlists/move_playlist_tracks"),
        "playlist_migration": supported("music/playlists/migrate_playlist"),
        "sleep_timer": supported("players/sleep_timer/set"),
        "sleep_timer_end_item": supported("players/sleep_timer/set", "mode"),
        "bookmarks": supported("music/bookmarks"),
        "statistics": supported("statistics/top_items"),
        "live_sources": supported("music/live_sources"),
        "provider_actions": supported("providers/invoke_menu_action"),
        "smart_mix": supported("smart_playlists/list"),
        "mcp": mcp,
    }
    return {
        "source": "music_assistant",
        "server": {"version": server.get("server_version"), "schema_version": server.get("schema_version")},
        "discovery": {"commands": discovered, "permissions": permissions_known, "providers": isinstance(providers, list), "errors": []},
        "commands": catalog,
        "user": {"role": role, "scopes": scopes, "player_filter": list(user.get("player_filter") or []) if isinstance(user, dict) else [], "provider_filter": list(user.get("provider_filter") or []) if isinstance(user, dict) else []},
        "providers": safe_providers, "features": features,
        "mcp": {"available": mcp, "endpoint_path": "/mcp" if "mcp_server" in mcp_domains else None, "default_endpoint_path": "/mcp/v1" if "fastmcp_server" in mcp_domains else None, "execution": "external_client", "authentication": "music_assistant"},
        "lighting": {"providers": [item for item in safe_providers if item.get("domain") in {"wled", "lifx", "zha"}], "owner_selection": ["homeii", "music_assistant"]},
    }


async def discover_capabilities(client, fetch_commands):
    """Read independent metadata concurrently, retaining partial discovery failures."""
    names = ["commands", "auth/me", "auth/scopes", "providers", "providers/manifests"]
    results = await asyncio.gather(fetch_commands(), *(
        client.async_command(command, {}, timeout=12) for command in names[1:]
    ), return_exceptions=True)
    values = [None if isinstance(value, BaseException) else value for value in results]
    result = build_capabilities(client.snapshot(), *values)
    # Do not include raw exceptions: provider errors may contain credential URLs.
    result["discovery"]["errors"] = [{"source": name, "error": "discovery_failed"} for name, value in zip(names, results, strict=True) if isinstance(value, BaseException)]
    return result
