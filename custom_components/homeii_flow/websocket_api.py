"""WebSocket API for HOMEii Flow Engine."""

from __future__ import annotations

import asyncio
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import ActiveConnection
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized

from .const import CONF_INSTANCE_ID, CONF_PROFILE_ID, EVENT_MUSIC_ASSISTANT
from .runtime import HomeiiFlowRuntime
from .instance_registry import FamilyAccessDenied, resolve_session
from .radio_directory import search_stations
from .listening_scenes import list_scenes, save_scene, run_scene, delete_scene
from .saved_playlists import list_playlists, save_playlist, play_playlist, delete_playlist
from .interface_preferences import read_preferences, save_preferences, read_wheel_preferences, save_wheel_preferences, read_shortcuts, save_shortcuts


def _runtime(hass: HomeAssistant, msg: dict[str, Any]) -> HomeiiFlowRuntime:
    """Use HA's authenticated WebSocket context, never identity fields in msg."""
    connection = websocket_api.current_connection.get()
    try:
        return resolve_session(hass, connection.user if connection else None, msg)
    except FamilyAccessDenied as error:
        raise Unauthorized(str(error)) from error


def _command_payload(msg: dict[str, Any]) -> dict[str, Any]:
    """Return command data without the Home Assistant websocket message id."""
    payload = dict(msg)
    payload.pop("id", None)
    payload.pop("type", None)
    return payload


BASE_SCHEMA = {
    vol.Optional("card_id"): str,
    vol.Optional("card_version"): str,
    vol.Optional(CONF_INSTANCE_ID): str,
    vol.Optional(CONF_PROFILE_ID): str,
    vol.Optional("selected_player"): str,
    vol.Optional("source"): str,
}


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register HOMEii Flow Engine websocket commands."""
    websocket_api.async_register_command(hass, websocket_listening_scenes)
    websocket_api.async_register_command(hass, websocket_saved_playlists)
    websocket_api.async_register_command(hass, websocket_get_shortcuts)
    websocket_api.async_register_command(hass, websocket_set_shortcuts)
    websocket_api.async_register_command(hass, websocket_get_wheel_preferences)
    websocket_api.async_register_command(hass, websocket_set_wheel_preferences)
    websocket_api.async_register_command(hass, websocket_get_interface_preferences)
    websocket_api.async_register_command(hass, websocket_set_interface_preferences)
    websocket_api.async_register_command(hass, websocket_get_artwork_lighting)
    websocket_api.async_register_command(hass, websocket_set_artwork_lighting)
    websocket_api.async_register_command(hass, websocket_radio_search)
    websocket_api.async_register_command(hass, websocket_get_context)
    websocket_api.async_register_command(hass, websocket_get_capabilities)
    websocket_api.async_register_command(hass, websocket_displays)
    websocket_api.async_register_command(hass, websocket_visuals)
    websocket_api.async_register_command(hass, websocket_mcp_status)
    websocket_api.async_register_command(hass, websocket_subscribe_music_assistant_events)
    websocket_api.async_register_command(hass, websocket_get_bootstrap)
    websocket_api.async_register_command(hass, websocket_get_required_connections)
    websocket_api.async_register_command(hass, websocket_run_diagnostics)
    websocket_api.async_register_command(hass, websocket_get_stats)
    websocket_api.async_register_command(hass, websocket_my_flow)
    websocket_api.async_register_command(hass, websocket_my_flow_room)
    websocket_api.async_register_command(hass, websocket_get_playback_stats)
    websocket_api.async_register_command(hass, websocket_get_players)
    websocket_api.async_register_command(hass, websocket_get_orchestration_status)
    websocket_api.async_register_command(hass, websocket_run_orchestration_once)
    websocket_api.async_register_command(hass, websocket_play_media)
    websocket_api.async_register_command(hass, websocket_player_command)
    websocket_api.async_register_command(hass, websocket_music_assistant_command)
    websocket_api.async_register_command(hass, websocket_queue_settings)
    websocket_api.async_register_command(hass, websocket_get_queue)
    websocket_api.async_register_command(hass, websocket_queue_action)
    websocket_api.async_register_command(hass, websocket_transfer_queue)
    websocket_api.async_register_command(hass, websocket_get_library)
    websocket_api.async_register_command(hass, websocket_get_favorites)
    websocket_api.async_register_command(hass, websocket_set_favorite)
    websocket_api.async_register_command(hass, websocket_get_search)
    websocket_api.async_register_command(hass, websocket_apply_group)
    websocket_api.async_register_command(hass, websocket_get_schedules)
    websocket_api.async_register_command(hass, websocket_set_schedule)
    websocket_api.async_register_command(hass, websocket_delete_schedule)
    websocket_api.async_register_command(hass, websocket_run_schedule)
    websocket_api.async_register_command(hass, websocket_get_timers)
    websocket_api.async_register_command(hass, websocket_set_timer)
    websocket_api.async_register_command(hass, websocket_delete_timer)
    websocket_api.async_register_command(hass, websocket_get_volume_rules)
    websocket_api.async_register_command(hass, websocket_set_volume_rule)
    websocket_api.async_register_command(hass, websocket_delete_volume_rule)
    websocket_api.async_register_command(hass, websocket_clear_volume_rules)
    websocket_api.async_register_command(hass, websocket_get_announcements)
    websocket_api.async_register_command(hass, websocket_announce)
    websocket_api.async_register_command(hass, websocket_get_activity)
    websocket_api.async_register_command(hass, websocket_get_screensaver)
    websocket_api.async_register_command(hass, websocket_set_screensaver)
    websocket_api.async_register_command(hass, websocket_show_screensaver)
    websocket_api.async_register_command(hass, websocket_sendspin_status)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/subscribe_music_assistant_events",
        vol.Optional(CONF_INSTANCE_ID): str,
        vol.Optional("selected_player"): str,
    }
)
@callback
def websocket_subscribe_music_assistant_events(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Forward invalidation signals without exposing raw MA event payloads."""
    runtime = _runtime(hass, msg)
    instance_id = str(msg.get(CONF_INSTANCE_ID) or "").strip()
    primary = runtime._matching_entry()
    if not primary or (instance_id and instance_id != primary.instance_id):
        connection.send_error(msg["id"], "instance_unavailable", "Music Assistant event stream is unavailable for this instance")
        return
    selected_player = str(msg.get("selected_player") or "").strip()
    if selected_player and not connection.user.permissions.check_entity(selected_player, "read"):
        connection.send_error(msg["id"], "unauthorized", "Player is not accessible")
        return

    @callback
    def forward(event: Any) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        if data.get("homeii_instance_id") != primary.instance_id:
            return
        try:
            if resolve_session(hass, connection.user, dict(msg)) is not runtime:
                return
        except (FamilyAccessDenied, ValueError):
            return
        kind = str(data.get("kind") or "")
        signal: dict[str, Any] = {"kind": kind, "event": str(data.get("event") or "")}
        if kind == "connection":
            status = data.get("connection") if isinstance(data.get("connection"), dict) else {}
            signal["connection"] = {
                "connected": status.get("connected") is True,
                "authenticated": status.get("authenticated") is True,
            }
        connection.send_message(websocket_api.event_message(msg["id"], signal))

    connection.subscriptions[msg["id"]] = hass.bus.async_listen(EVENT_MUSIC_ASSISTANT, forward)
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/get_context", **BASE_SCHEMA})
@callback
def websocket_get_context(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return Engine context."""
    result = _runtime(hass, msg).context(
        instance_id=msg.get(CONF_INSTANCE_ID),
        profile_id=msg.get(CONF_PROFILE_ID),
    )
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/bootstrap/get", **BASE_SCHEMA})
@websocket_api.async_response
async def websocket_get_bootstrap(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return a coherent startup snapshot in one Home Assistant round trip."""
    try:
        result = await _runtime(hass, msg).async_bootstrap_snapshot(
            instance_id=msg.get(CONF_INSTANCE_ID),
            profile_id=msg.get(CONF_PROFILE_ID),
        )
        connection.send_result(msg["id"], result)
    except Unauthorized as error:
        connection.send_error(msg["id"], "unauthorized", str(error))
    except Exception as err:  # noqa: BLE001 - handshake failures must be explicit
        connection.send_error(msg["id"], getattr(err, "code", "bootstrap_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/connections/get", **BASE_SCHEMA})
@callback
def websocket_get_required_connections(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return required Engine connection health."""
    connection.send_result(msg["id"], _runtime(hass, msg).required_connections_snapshot())


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/stats/get", **BASE_SCHEMA})
@callback
def websocket_get_stats(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return Engine stats."""
    connection.send_result(msg["id"], _runtime(hass, msg).stats())


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/my_flow/get", **BASE_SCHEMA})
@websocket_api.async_response
async def websocket_my_flow(hass, connection, msg):
    from .my_flow import dashboard
    from .runtime import _local_datetime
    runtime = _runtime(hass, msg)
    user = connection.user
    def allowed(entity):
        return user.is_admin or user.permissions.check_entity(entity, "read")
    entity = msg.get("selected_player", "")
    if not entity.startswith("media_player.") or not allowed(entity):
        entity = ""
    data = await dashboard(runtime, _local_datetime(), msg.get("profile_id", ""), entity,
                           allowed, hass.config.time_zone or "UTC", user.is_admin)
    connection.send_result(msg["id"], data)


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/my_flow/room",
                                  **BASE_SCHEMA, vol.Required("enabled"): bool})
@websocket_api.async_response
async def websocket_my_flow_room(hass, connection, msg):
    if not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    runtime = _runtime(hass, msg)
    entity = msg.get("selected_player", "")
    rooms = runtime._storage.setdefault("my_flow_rooms", {})
    if msg["enabled"]:
        if not entity.startswith("media_player.") or entity not in {
            p.get("entity_id") for p in runtime.music_assistant_players_snapshot()
        }:
            connection.send_error(msg["id"], "invalid_player", "Select a Music Assistant player")
            return
        rooms.setdefault(entity, [])
    else:
        rooms.pop(entity, None)
        runtime._my_flow_observed = {k:v for k,v in getattr(runtime, "_my_flow_observed", {}).items()
                                     if k[0] != entity}
    await runtime.async_save()
    connection.send_result(msg["id"], {"enabled": entity in rooms})


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/playback_stats/get", **BASE_SCHEMA})
@callback
def websocket_get_playback_stats(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return passive playback statistics."""
    connection.send_result(msg["id"], _runtime(hass, msg).playback_statistics())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/players/get",
        **BASE_SCHEMA,
        vol.Optional("include_all", default=False): bool,
        vol.Optional("include_generic", default=False): bool,
    }
)
@websocket_api.async_response
async def websocket_get_players(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return Engine player state."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_players_snapshot())
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "players_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/diagnostics/run", **BASE_SCHEMA})
@callback
def websocket_run_diagnostics(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return Engine diagnostics."""
    runtime = _runtime(hass, msg)
    connection.send_result(
        msg["id"],
        {
            "context": runtime.context(
                instance_id=msg.get(CONF_INSTANCE_ID),
                profile_id=msg.get(CONF_PROFILE_ID),
            ),
            "required_connections": runtime.required_connections_snapshot(),
            "stats": runtime.stats(),
            "playback_statistics": runtime.playback_statistics(),
            "screensaver": runtime.screensaver_state(msg.get(CONF_PROFILE_ID)),
            "orchestration": runtime.orchestration_status(),
            "schedules": runtime.schedules(msg.get(CONF_PROFILE_ID)),
            "timers": runtime.timers(msg.get(CONF_PROFILE_ID)),
            "volume_rules": runtime.volume_rules(msg.get(CONF_PROFILE_ID)),
            "volume_rule_summaries": runtime.volume_rule_summaries(msg.get(CONF_PROFILE_ID)),
            "active_volume_rules": runtime.active_volume_rule_summaries(msg.get(CONF_PROFILE_ID)),
            "announcements": runtime.announcements(msg.get(CONF_PROFILE_ID)),
            "activity": runtime.activity(msg.get(CONF_PROFILE_ID))[:10],
        },
    )


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/orchestration/status", **BASE_SCHEMA})
@callback
def websocket_get_orchestration_status(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return Engine orchestration status."""
    connection.send_result(msg["id"], _runtime(hass, msg).orchestration_status())


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/orchestration/run_once", **BASE_SCHEMA})
@websocket_api.async_response
async def websocket_run_orchestration_once(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Run one Engine orchestration pass."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_tick_orchestration())
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "orchestration_run_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/playback/play_media",
        **BASE_SCHEMA,
        vol.Optional("player"): str,
        vol.Optional("entity_id"): str,
        vol.Optional("media_id"): str,
        vol.Optional("media_content_id"): str,
        vol.Optional("uri"): str,
        vol.Optional("media_type"): str,
        vol.Optional("media_content_type"): str,
        vol.Optional("enqueue", default="play"): str,
        vol.Optional("append_uris"): vol.All([str], vol.Length(max=2000)),
        vol.Optional("radio_mode", default=False): bool,
        vol.Optional("start_item"): vol.Any(str, dict),
        vol.Optional("sort_by"): str,
        vol.Optional("sort_field"): str,
        vol.Optional("sort_direction"): vol.In(["asc", "desc"]),
        vol.Optional("start_position"): vol.Coerce(float),
        vol.Optional("verify_playback", default=False): bool,
        vol.Optional("media_name"): str,
        vol.Optional("playlist_name"): str,
    }
)
@websocket_api.async_response
async def websocket_play_media(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Play media through the Engine proxy."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_play_media(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "playback_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/player/command",
        **BASE_SCHEMA,
        vol.Optional("player"): str,
        vol.Optional("entity_id"): str,
        vol.Required("command"): str,
        vol.Optional("action"): str,
        vol.Optional("volume"): vol.Any(int, float),
        vol.Optional("volume_level"): vol.Any(int, float),
        vol.Optional("position"): vol.Any(int, float),
        vol.Optional("seek_position"): vol.Any(int, float),
        vol.Optional("speed"): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=3.0)),
        vol.Optional("shuffle", default=True): bool,
        vol.Optional("repeat"): str,
        vol.Optional("is_volume_muted"): bool,
        vol.Optional("autoplay_enabled"): bool,
        vol.Optional("crossfade_enabled"): bool,
        vol.Optional("enabled"): bool,
    }
)
@websocket_api.async_response
async def websocket_player_command(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Run a media player command through the Engine proxy."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_player_command(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "player_command_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/ma/command",
        **BASE_SCHEMA,
        vol.Required("command"): str,
        vol.Optional("args", default=dict): dict,
    }
)
@websocket_api.async_response
async def websocket_music_assistant_command(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Run a Music Assistant command through the Engine server bridge."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_music_assistant_command(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "music_assistant_command_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/queue/get",
        vol.Optional("state_only"): bool,
        vol.Optional("compact"): bool,
        **BASE_SCHEMA,
        vol.Optional("entity_id"): str,
        vol.Optional("selected_player"): str,
        vol.Optional("queue_id"): str,
        vol.Optional("limit_before"): vol.Any(str, int),
        vol.Optional("limit_after"): vol.Any(str, int),
    }
)
@websocket_api.async_response
async def websocket_get_queue(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return queue data."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_get_queue(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "queue_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/queue/action",
        **BASE_SCHEMA,
        vol.Optional("entity_id"): str,
        vol.Optional("player"): str,
        vol.Optional("queue_id"): str,
        vol.Required("action"): str,
        vol.Optional("queue_item_id"): vol.Any(str, int),
        vol.Optional("item_id"): vol.Any(str, int),
        vol.Optional("position"): vol.Any(str, int),
        vol.Optional("position_shift"): vol.Any(str, int),
    }
)
@websocket_api.async_response
async def websocket_queue_action(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Run a queue item action through the Engine."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_queue_action(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "queue_action_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/queue/transfer",
        **BASE_SCHEMA,
        vol.Optional("source_player"): str,
        vol.Optional("source_entity_id"): str,
        vol.Optional("target_player"): str,
        vol.Optional("target_entity_id"): str,
        vol.Optional("entity_id"): str,
        vol.Optional("auto_play"): bool,
        vol.Optional("copy", default=False): bool,
    }
)
@websocket_api.async_response
async def websocket_transfer_queue(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Transfer a Music Assistant queue through the Engine proxy."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_transfer_queue(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "queue_transfer_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/library/get",
        **BASE_SCHEMA,
        vol.Optional("media_type"): str,
        vol.Optional("query"): str,
        vol.Optional("search"): str,
        vol.Optional("search_query"): str,
        vol.Optional("name"): str,
        vol.Optional("order_by"): str,
        vol.Optional("sort_field"): str,
        vol.Optional("sort_direction"): str,
        vol.Optional("album_artists_only", default=False): bool,
        vol.Optional("limit"): int,
        vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0)),
        vol.Optional("favorite", default=False): bool,
        vol.Optional("favorites_only", default=False): bool,
        vol.Optional("compact", default=False): bool,
    }
)
@websocket_api.async_response
async def websocket_get_library(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return library data."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_get_library(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "library_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/favorites/get",
        **BASE_SCHEMA,
        vol.Optional("media_types"): [str],
        vol.Optional("limit"): int,
        vol.Optional("refresh", default=False): bool,
    }
)
@websocket_api.async_response
async def websocket_get_favorites(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return one aggregated Music Assistant favorites snapshot."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_get_favorites(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "favorites_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/favorites/set",
        **BASE_SCHEMA,
        vol.Required("favorite"): bool,
        vol.Optional("uri"): str,
        vol.Optional("media_type"): str,
        vol.Optional("item_id"): str,
        vol.Optional("provider"): str,
        vol.Optional("library_item_id"): str,
        vol.Optional("entry"): dict,
        vol.Optional("remove_args"): dict,
    }
)
@websocket_api.async_response
async def websocket_set_favorite(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Add or remove a Music Assistant favorite through the Engine."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_set_favorite(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "favorite_mutation_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/search/get",
        **BASE_SCHEMA,
        vol.Optional("query"): str,
        vol.Optional("search"): str,
        vol.Optional("search_query"): str,
        vol.Optional("name"): str,
        vol.Optional("media_type"): vol.Any(str, [str]),
        vol.Optional("media_types"): [str],
        vol.Optional("limit"): int,
        vol.Optional("library_only", default=False): bool,
        vol.Optional("provider_only", default=False): bool,
    }
)
@websocket_api.async_response
async def websocket_get_search(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return Music Assistant search data."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_get_search(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "search_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/group/apply",
        **BASE_SCHEMA,
        vol.Optional("owner"): str,
        vol.Optional("entity_id"): str,
        vol.Optional("members", default=[]): [str],
        vol.Optional("remove_members", default=[]): [str],
        vol.Optional("clear_all", default=False): bool,
    }
)
@websocket_api.async_response
async def websocket_apply_group(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Apply group changes."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_apply_group(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "group_apply_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/schedules/get", **BASE_SCHEMA})
@callback
def websocket_get_schedules(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return stored schedules."""
    runtime = _runtime(hass, msg)
    profile_id = msg.get(CONF_PROFILE_ID)
    connection.send_result(
        msg["id"],
        {
            "schedules": runtime.schedules(profile_id),
            "summaries": runtime.schedule_summaries(profile_id),
            "next_schedule": runtime.next_schedule_summary(profile_id),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/schedules/set",
        **BASE_SCHEMA,
        vol.Optional("schedule_id"): str,
        vol.Optional("name"): str,
        vol.Optional("kind"): str,
        vol.Optional("action"): str,
        vol.Optional("player"): str,
        vol.Optional("entity_id"): str,
        vol.Optional("media_id"): str,
        vol.Optional("media_content_id"): str,
        vol.Optional("playlist"): str,
        vol.Optional("media_type"): str,
        vol.Optional("media_content_type"): str,
        vol.Optional("media_name"): str,
        vol.Optional("playlist_name"): str,
        vol.Optional("media_mode"): str,
        vol.Optional("selection_mode"): str,
        vol.Optional("enqueue"): str,
        vol.Optional("radio_mode"): bool,
        vol.Optional("retry_attempts"): int,
        vol.Optional("fade_seconds", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=600)),
        vol.Optional("retry_delay"): int,
        vol.Optional("time"): str,
        vol.Optional("days", default=list): [int],
        vol.Optional("volume"): int,
        vol.Optional("enabled", default=True): bool,
        vol.Optional("after_run"): str,
        vol.Optional("afterRun"): str,
    }
)
@websocket_api.async_response
async def websocket_set_schedule(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Store a schedule."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_set_schedule(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "schedule_set_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/schedules/delete",
        **BASE_SCHEMA,
        vol.Optional("schedule_id"): str,
    }
)
@websocket_api.async_response
async def websocket_delete_schedule(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete a schedule."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_delete_schedule(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "schedule_delete_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/schedules/run",
        **BASE_SCHEMA,
        vol.Optional("id"): str,
        vol.Optional("schedule_id"): str,
    }
)
@websocket_api.async_response
async def websocket_run_schedule(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Run a stored schedule immediately."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_run_schedule_now(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "schedule_run_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/timers/get", **BASE_SCHEMA, vol.Optional("player"): str})
@websocket_api.async_response
async def websocket_get_timers(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return stored timers."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_get_timers(_command_payload(msg)))
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "timers_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/timers/set",
        **BASE_SCHEMA,
        vol.Optional("timer_id"): str,
        vol.Optional("timer_type"): str,
        vol.Optional("scope"): vol.In(["homeii", "music_assistant"]),
        vol.Optional("mode"): vol.In(["duration", "end_of_item", "end_of_chapter"]),
        vol.Optional("seconds"): int,
        vol.Optional("kind"): str,
        vol.Optional("player"): str,
        vol.Optional("entity_id"): str,
        vol.Optional("action", default="stop"): str,
        vol.Optional("minutes"): int,
        vol.Optional("ends_at"): str,
        vol.Optional("target_at"): str,
        vol.Optional("origin"): str,
        vol.Optional("enabled", default=True): bool,
    }
)
@websocket_api.async_response
async def websocket_set_timer(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Store a timer."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_set_timer(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "timer_set_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/timers/delete",
        **BASE_SCHEMA,
        vol.Optional("scope"): vol.In(["homeii", "music_assistant"]),
        vol.Optional("timer_id"): str,
        vol.Optional("player"): str,
        vol.Optional("entity_id"): str,
    }
)
@websocket_api.async_response
async def websocket_delete_timer(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete a timer."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_delete_timer(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "timer_delete_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/volume_rules/get", **BASE_SCHEMA})
@callback
def websocket_get_volume_rules(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return stored volume rules."""
    runtime = _runtime(hass, msg)
    profile_id = msg.get(CONF_PROFILE_ID)
    connection.send_result(
        msg["id"],
        {
            "volume_rules": runtime.volume_rules(profile_id),
            "summaries": runtime.volume_rule_summaries(profile_id),
            "active": runtime.active_volume_rule_summaries(profile_id),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/volume_rules/set",
        **BASE_SCHEMA,
        vol.Required("player"): str,
        vol.Required("max_volume"): int,
        vol.Optional("suspend_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=1440)),
        vol.Optional("start_time"): str,
        vol.Optional("end_time"): str,
        vol.Optional("days", default=list): [int],
        vol.Optional("enabled", default=True): bool,
    }
)
@websocket_api.async_response
async def websocket_set_volume_rule(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Store a volume rule."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_set_volume_rule(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "volume_rule_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/volume_rules/delete",
        **BASE_SCHEMA,
        vol.Required("player"): str,
    }
)
@websocket_api.async_response
async def websocket_delete_volume_rule(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete one volume rule."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_delete_volume_rule(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "volume_rule_delete_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/volume_rules/clear", **BASE_SCHEMA})
@websocket_api.async_response
async def websocket_clear_volume_rules(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Clear volume rules."""
    try:
        runtime = _runtime(hass, msg)
        profile_id = str(msg.get(CONF_PROFILE_ID) or "default")
        connection.send_result(msg["id"], await runtime.async_clear_volume_rules(profile_id))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "volume_rules_clear_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/announcements/get", **BASE_SCHEMA})
@callback
def websocket_get_announcements(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return recorded announcements."""
    connection.send_result(msg["id"], {"announcements": _runtime(hass, msg).announcements(msg.get(CONF_PROFILE_ID))})


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/activity/get", **BASE_SCHEMA})
@callback
def websocket_get_activity(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return recent Engine activity."""
    runtime = _runtime(hass, msg)
    profile_id = msg.get(CONF_PROFILE_ID)
    connection.send_result(
        msg["id"],
        {
            "activity": runtime.activity(profile_id),
            "last_activity": runtime.last_activity(profile_id),
            "count": runtime.activity_count(profile_id),
        },
    )


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/screensaver/get", **BASE_SCHEMA})
@callback
def websocket_get_screensaver(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Return system-wide screensaver configuration and state."""
    connection.send_result(msg["id"], _runtime(hass, msg).screensaver_state(msg.get(CONF_PROFILE_ID)))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/screensaver/set",
        **BASE_SCHEMA,
        vol.Optional("enabled"): bool,
        vol.Optional("timeout_seconds"): int,
        vol.Optional("mode"): str,
        vol.Optional("auto_lyrics_when_playing"): bool,
        vol.Optional("clock_mode"): str,
        vol.Optional("message"): str,
        vol.Optional("show_artwork"): bool,
        vol.Optional("music_assistant_url"): str,
        vol.Optional("ma_url"): str,
        vol.Optional("music_assistant_external_url"): str,
    }
)
@websocket_api.async_response
async def websocket_set_screensaver(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Store system-wide screensaver configuration."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_set_screensaver_config(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "screensaver_set_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/screensaver/show",
        **BASE_SCHEMA,
    }
)
@websocket_api.async_response
async def websocket_show_screensaver(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Request loaded frontend screensaver agents to open immediately."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_request_screensaver_show(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "screensaver_show_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/announce",
        **BASE_SCHEMA,
        vol.Required("message"): str,
        vol.Optional("player"): str,
        vol.Optional("players", default=list): [str],
        vol.Optional("entity_id"): str,
        vol.Optional("volume"): int,
        vol.Optional("language"): str,
        vol.Optional("tts_entity"): str,
        vol.Optional("announcement_tts_entity"): str,
        vol.Optional("target"): str,
        vol.Optional("sent", default=True): bool,
    }
)
@websocket_api.async_response
async def websocket_announce(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Send and record an announcement request."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_send_announcement(_command_payload(msg)))
    except Exception as err:  # noqa: BLE001 - surfaced to frontend diagnostics
        connection.send_error(msg["id"], getattr(err, "code", "announce_failed"), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homeii_flow/sendspin/status",
        **BASE_SCHEMA,
        vol.Optional("player_id"): str,
    }
)
@callback
def websocket_sendspin_status(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return Sendspin status."""
    connection.send_result(msg["id"], _runtime(hass, msg).sendspin_status(_command_payload(msg)))


@websocket_api.websocket_command({
    vol.Required("type"): "homeii_flow/queue/settings", **BASE_SCHEMA,
    vol.Optional("values"): dict,
})
@websocket_api.async_response
async def websocket_queue_settings(hass, connection, msg):
    """Read shared queue preferences; only HA administrators may change them."""
    if "values" in msg and not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Administrator access is required to change shared MA preferences")
        return
    try:
        result = await _runtime(hass, msg).async_queue_settings(_command_payload(msg))
        result["can_edit"] = connection.user.is_admin
        connection.send_result(msg["id"], result)
    except Exception as err:  # noqa: BLE001 - explicit command failure
        connection.send_error(msg["id"], getattr(err, "code", "queue_settings_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/lighting/get", **BASE_SCHEMA})
@callback
def websocket_get_artwork_lighting(hass, connection, msg):
    """Return persistent player/light assignments and their current status."""
    connection.send_result(msg["id"], _runtime(hass, msg).artwork_lighting.snapshot())


@websocket_api.websocket_command({
    vol.Required("type"): "homeii_flow/lighting/set", **BASE_SCHEMA,
    vol.Required("player"): str, vol.Optional("lights"): [str],
    vol.Optional("enabled"): bool, vol.Optional("brightness"): vol.Coerce(float),
    vol.Optional("owner"): vol.In(["homeii", "music_assistant"]),
    vol.Optional("transition"): vol.Coerce(float), vol.Optional("cooldown"): vol.Coerce(float),
})
@websocket_api.async_response
async def websocket_set_artwork_lighting(hass, connection, msg):
    """Persist and apply a player's artwork lighting configuration."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).artwork_lighting.configure(_command_payload(msg)))
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "lighting_failed"), str(err))


@websocket_api.websocket_command({
    vol.Required("type"): "homeii_flow/capabilities/get", **BASE_SCHEMA,
    vol.Optional("refresh", default=False): bool,
})
@websocket_api.async_response
async def websocket_get_capabilities(hass, connection, msg):
    """Return live MA command, permission and provider capabilities."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_ma_capabilities(msg.get("refresh", False)))
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "capabilities_failed"), str(err))


def _visual_player(runtime, connection, msg):
    entity = msg.get("selected_player", "")
    if not entity:
        return ""
    if not connection.user.is_admin:
        if not entity.startswith("media_player.") or not connection.user.permissions.check_entity(entity, "read"):
            return ""
        if entity not in runtime._ma_players_by_entity:
            return ""
    return runtime._resolve_ma_player_id(entity)


@websocket_api.websocket_command({
    vol.Required("type"): "homeii_flow/displays", **BASE_SCHEMA,
    vol.Required("action"): vol.In(["list", "show", "hide"]),
    vol.Optional("target"): str,
    vol.Optional("mode"): vol.In(["now_playing", "party"]),
})
@websocket_api.async_response
async def websocket_displays(hass, connection, msg):
    from .visuals import display_command
    if not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    try:
        runtime = _runtime(hass, msg)
        result = await display_command(runtime, msg["action"], msg.get("target",""),
                                       msg.get("mode",""), _visual_player(runtime,connection,msg))
        connection.send_result(msg["id"], result)
    except Exception:
        connection.send_error(msg["id"], "display_unavailable", "Display command unavailable")


@websocket_api.websocket_command({
    vol.Required("type"): "homeii_flow/visuals", **BASE_SCHEMA,
    vol.Optional("full", default=False): bool,
})
@websocket_api.async_response
async def websocket_visuals(hass, connection, msg):
    from .visuals import stream_frames
    runtime = _runtime(hass, msg)
    player = _visual_player(runtime, connection, msg)
    client = runtime._music_assistant_client
    if not player or not client.snapshot().get("authenticated"):
        connection.send_error(msg["id"], "unavailable", "No authorized player")
        return
    def valid():
        try:
            return (msg["id"] in connection.subscriptions and connection.user.is_active
                    and resolve_session(hass, connection.user, dict(msg)) is runtime
                    and _visual_player(runtime, connection, msg) == player)
        except (FamilyAccessDenied, ValueError):
            return False

    def send(data):
        connection.send_message(websocket_api.event_message(msg["id"], data))

    async def follow():
        await asyncio.sleep(0)  # Let HA register the subscription before eager tasks run.
        try:
            await stream_frames(client, player, send, valid, msg.get("full", False))
        except Exception:
            pass  # Never send transport errors with server details to the browser.
        if msg["id"] in connection.subscriptions:
            send({"ended":True})

    task = hass.async_create_background_task(follow(), "homeii_flow.visuals")
    connection.subscriptions[msg["id"]] = task.cancel
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/mcp/status", **BASE_SCHEMA})
@websocket_api.async_response
async def websocket_mcp_status(hass, connection, msg):
    """Read protocol health; this does not grant an agent access to MA."""
    try:
        connection.send_result(msg["id"], await _runtime(hass, msg).async_ma_mcp_status())
    except Exception:
        connection.send_error(msg["id"], "mcp_status_unavailable", "MCP status is unavailable")


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/radio/search", **BASE_SCHEMA,
    vol.Optional("query",default=""): str, vol.Optional("country",default=""): str,
    vol.Optional("tag",default=""): str, vol.Optional("limit",default=40): vol.All(vol.Coerce(int),vol.Range(min=8,max=80))})
@websocket_api.async_response
async def websocket_radio_search(hass, connection, msg):
    """Search the public station directory, preserving artwork through the Engine."""
    try:
        connection.send_result(msg["id"], await search_stations(_runtime(hass, msg), _command_payload(msg)))
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "radio_search_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/interface/get", **BASE_SCHEMA})
@callback
def websocket_get_interface_preferences(hass, connection, msg):
    connection.send_result(msg["id"], read_preferences(_runtime(hass, msg), msg.get("profile_id")))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/interface/set", **BASE_SCHEMA,
    vol.Optional("night_mode"): str, vol.Optional("night_start"): str,
    vol.Optional("night_end"): str, vol.Optional("night_days"): [int]})
@websocket_api.async_response
async def websocket_set_interface_preferences(hass, connection, msg):
    try:
        connection.send_result(msg["id"], await save_preferences(_runtime(hass, msg), _command_payload(msg)))
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "interface_set_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/shortcuts/get", **BASE_SCHEMA,
    vol.Required("scope"): vol.In(["user", "global"])})
@callback
def websocket_get_shortcuts(hass, connection, msg):
    try:
        connection.send_result(msg["id"], read_shortcuts(_runtime(hass, msg), msg, connection.user.id))
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_shortcuts", str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/shortcuts/set", **BASE_SCHEMA,
    vol.Required("scope"): vol.In(["user", "global"]), vol.Required("kind"): vol.In(["radio", "picks"]),
    vol.Required("revision"): int, vol.Required("items"): [dict]})
@websocket_api.async_response
async def websocket_set_shortcuts(hass, connection, msg):
    try:
        result = await save_shortcuts(_runtime(hass, msg), msg, connection.user.id, connection.user.is_admin)
        connection.send_result(msg["id"], result)
    except Exception as err:
        connection.send_error(msg["id"], "shortcut_save_failed", str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/wheels/get", **BASE_SCHEMA})
@callback
def websocket_get_wheel_preferences(hass, connection, msg):
    connection.send_result(msg["id"], read_wheel_preferences(_runtime(hass, msg), msg.get("profile_id"), connection.user.id))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/wheels/set", **BASE_SCHEMA,
    vol.Required("scope"): vol.In(["user", "global"]), vol.Required("context"): str,
    vol.Required("preference"): dict})
@websocket_api.async_response
async def websocket_set_wheel_preferences(hass, connection, msg):
    try:
        result = await save_wheel_preferences(_runtime(hass, msg), _command_payload(msg), connection.user.id, connection.user.is_admin)
        connection.send_result(msg["id"], result)
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "wheel_save_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/playlists", **BASE_SCHEMA,
    vol.Optional("action", default="list"): vol.In(["list", "save", "play", "delete"]),
    vol.Optional("name"): str, vol.Optional("uris"): [str], vol.Optional("playlist_id"): str})
@websocket_api.async_response
async def websocket_saved_playlists(hass, connection, msg):
    try:
        runtime = _runtime(hass, msg)
        payload = _command_payload(msg)
        if msg["action"] == "save": result = await save_playlist(runtime, payload)
        elif msg["action"] == "play": result = await play_playlist(runtime, payload)
        elif msg["action"] == "delete": result = await delete_playlist(runtime, payload)
        else: result = list_playlists(runtime, msg.get("profile_id") or "default")
        connection.send_result(msg["id"], result)
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "saved_playlist_failed"), str(err))


@websocket_api.websocket_command({vol.Required("type"): "homeii_flow/scenes", **BASE_SCHEMA,
    vol.Optional("action", default="list"): vol.In(["list", "save", "run", "delete"]),
    vol.Optional("kind"): vol.In(["speaker_group"]),
    vol.Optional("save_levels"): bool,
    vol.Optional("scene_id"): str, vol.Optional("name"): str, vol.Optional("player"): str,
    vol.Optional("media_id"): str, vol.Optional("members"): [str], vol.Optional("lights"): [str],
    vol.Optional("volume"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(min=0,max=100)))})
@websocket_api.async_response
async def websocket_listening_scenes(hass, connection, msg):
    try:
        runtime = _runtime(hass, msg)
        payload = _command_payload(msg)
        action = msg["action"]
        if action in {"save", "delete"} and not connection.user.is_admin:
            connection.send_error(msg["id"], "unauthorized", "Only administrators can change shared listening scenes")
            return
        if action == "run" and not connection.user.is_admin:
            item = next((item for item in list_scenes(runtime, msg.get("profile_id") or "default", kind=msg.get("kind")) if item["id"] == msg.get("scene_id")), None)
            targets = [item["player"], *item["members"], *item["lights"]] if item else []
            if not item or any(not target.startswith(("media_player.","light.")) or not connection.user.permissions.check_entity(target,"control") for target in targets):
                connection.send_error(msg["id"], "unauthorized", "Scene targets are not accessible")
                return
        if action == "save": result = await save_scene(runtime, payload)
        elif action == "run": result = await run_scene(runtime, payload, can_remove_speakers=connection.user.is_admin)
        elif action == "delete": result = await delete_scene(runtime, payload)
        else: result = list_scenes(runtime, msg.get("profile_id") or "default", kind=msg.get("kind"))
        connection.send_result(msg["id"], result)
    except Exception as err:
        connection.send_error(msg["id"], getattr(err, "code", "scene_failed"), str(err))
