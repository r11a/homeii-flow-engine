# MA capability contract — Engine 1.2.0

The existing `homeii_flow/ma/command` endpoint returns `{data, command, provider, authenticated, source_of_truth}`. API arguments pass through to Music Assistant, which enforces its own scopes, player access and provider support. HOMEii profiles do not impersonate MA users. Permissions describe the Engine instance's configured MA account, not the Home Assistant user's administrator flag.

## Discovery

`homeii_flow/capabilities/get` accepts the usual instance/profile identifiers and optional `refresh: true`. Bootstrap and context also include the cached snapshot as `ma_capabilities`; it can initially be unknown while background discovery runs. Concurrent reads share discovery, and completed snapshots are cached for 60 seconds per server connection.

```json
{
  "source": "music_assistant",
  "server": {"version": "2.11.0rc1", "schema_version": 0},
  "discovery": {"commands": true, "permissions": true, "providers": true, "errors": []},
  "commands": {
    "players/sleep_timer/set": {
      "available": true,
      "permitted": true,
      "required_scope": "players.control",
      "parameters": ["player_id", "seconds", "mode"],
      "parameter_schema": []
    }
  },
  "user": {"role": "user", "scopes": ["players.control"], "player_filter": [], "provider_filter": []},
  "providers": [],
  "features": {"sleep_timer": true, "sleep_timer_end_item": true},
  "mcp": {"available": false, "endpoint_path": null, "execution": "external_client", "authentication": "music_assistant"}
}
```

The example schema version is illustrative; the real server value is preserved. `parameter_schema` entries contain name/type/required metadata. Provider entries contain `instance_id`, `domain`, `name`, `type`, `available`, `supported_features` and whitelisted `menu_actions` fields. No account identity, tokens, provider config, private MCP path or raw discovery exception is returned.

A missing feature is `null` when discovery failed. Only a successful command catalog establishes that an absent command is unsupported. `permitted: null` means permission discovery failed. Command availability does not prove provider support: playlist edits need the item's edit permission and `playlist_tracks_edit`; reordering needs `playlist_tracks_move`. Native `crossfade_available: false` is authoritative. A missing queue availability field remains `null`, allowing the card's documented legacy fallback.

Discovery uses the server's `/api-docs/commands.json`, `auth/me`, `auth/scopes`, `providers` and `providers/manifests`. Errors identify the failed discovery source without exposing raw payloads. MA error 22 becomes `ma_permission_denied`; error 25 becomes `ma_rate_limited`; authentication errors keep distinct codes. These failures are not converted into an empty library response.

## Playback and timers

`homeii_flow/playback/play_media` adds `start_item` (URI or MA media object), `sort_field`, `sort_direction` (`asc`/`desc`) and fractional `start_position`. Send the parent playlist/album URI rather than its visible page. A radio-mode request does not send an additional shuffle mutation. Existing active-queue/group resolution remains authoritative.

`homeii_flow/timers/set` accepts `{player, scope:"music_assistant", mode:"duration"|"end_of_item"|"end_of_chapter", seconds?}`. Duration accepts integer seconds 1–86400 or integer minutes. Native timers always stop playback. End modes imply native ownership. The result includes `id:"ma:<player_id>"`, `player`, `player_id`, `scope`, `mode`, `enabled` and `ends_at` (ISO or null while an end timer waits in paused playback).

`timers/get` accepts optional `player`, reads MA's sleep timer plus player state, and includes `native_timer` and an active native entry in `timers`. `timers/delete` accepts `scope:"music_assistant"` plus player, or `timer_id:"ma:<id>"`. Native timer commands are `players/sleep_timer/get`, `set`, and `clear`.

No native timer is stored as an Engine executor. Setting one removes all legacy timers targeting that same native player before dispatch. A supported native timer is cleared before saving a legacy timer. Uncertain MA writes are never replayed and do not restore the conflicting former timer. Native get errors are visible; unsupported older servers should use the existing no-player Engine timer listing.

## Extended media APIs

- Playlist remove: `music/playlists/remove_playlist_tracks` with `db_playlist_id`, `positions_to_remove`, `uris`. Move one: `move_playlist_track` with `db_playlist_id`, `from_position`, `to_position`, `uri`. Move block: `move_playlist_tracks` with `db_playlist_id`, `positions`, `to_position`, `uris`. Positions are one-based; always supply URIs to detect stale positions. Save whole queue: `player_queues/add_to_playlist` with `queue_id`, `db_playlist_id`.
- Read bookmarks: `music/bookmarks` with `media_type`, `item_id`, `provider_instance_id_or_domain`. Set: `music/set_bookmark` with `media_type`, `provider_instance_id`, `provider_item_id`, `start`, `name`. Remove uses the same identifiers and start without name. Writes require an exact provider copy, never the library ID. Returned bookmarks identify their provider copy.
- Live sources: `music/live_sources` with optional selected native `player_id`. Play a source URI through normal playback. For an input without URI, call `players/cmd/select_source` with the selected player and `source: entry.id`; `owner_player_id` is metadata, not a replacement playback target.
- Statistics: `statistics/top_items`, `listening_time`, `play_history` and the existing distribution/count APIs. Keep these results separate from Engine playback statistics. Default requests describe the authenticated MA user; family aggregation is not implicit. Listening-time rows contain `name`, `minutes` and optional `item`; top-item rows contain `item` and `play_count`.
- Smart playlists: `smart_playlists/list`, `get_rules`, `preview_tracks`, `count_tracks`, `create`, `generate`, `update_rules`. Preview accepts rules and limit, not offset. List IDs belong to the smart-playlist provider; creation returns a library Playlist. AI DJ and AI station read commands remain separate.
- Provider actions: `providers/invoke_menu_action` with `instance_id`, `action_id`, `uri`, optional selected `player_id`. Treat returned messages/URLs as data. Sharing uses `share/generate` and `share/item` with URI. Like/dislike/unset uses `music/favorites/set_item` with `item` and `favorite: true|false|null`.
- Migration/import return MA results unchanged; use read-only `tasks/list` or `tasks/get {task_id}` to inspect accepted background work. Task administration remains blocked.

## Announcements and lighting

Announcement result `status` is `accepted`, `partial`, `unconfirmed` or `failed`, with per-player statuses, `accepted`, `started:false`, `sent` and `ok` (null when acknowledgement is uncertain and no target was confirmed). A completed service dispatch is accepted, not proof of audible playback. Native-only players can use MA's announcement URL/message API; an explicitly selected HA TTS engine requires a real HA entity mapping. MA owns overlay, ducking and restoration.

`lighting/set` adds `owner:"homeii"|"music_assistant"`. Existing rules default to HOMEii. MA ownership suppresses HOMEii image/color/light work for that rule, without claiming to configure or enable MA lighting. Provider detection is metadata only. MCP likewise exposes the public endpoint path `/mcp` only when its provider is loaded; authentication and Assist tool grants remain with MA and the external client.

Source contracts were checked against the official [MA 2.11.0rc1 source](https://github.com/music-assistant/server/tree/2.11.0rc1) and its pinned `music-assistant-models==1.1.257`. Physical integration and provider behavior remain release acceptance checks.
