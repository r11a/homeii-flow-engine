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

`homeii_flow/playback/play_media` supports `start_item` (URI or MA media object), legacy `sort_by`, and advertised `sort_field`, `sort_direction` (`asc`/`desc`) and fractional `start_position`. The newer arguments require successful parameter discovery and are rejected before dispatch if unavailable or unknown; MA 2.10 otherwise silently ignores them. Send the parent playlist/album URI rather than its visible page. A radio-mode request does not send an additional shuffle mutation. Existing active-queue/group resolution remains authoritative.

Player snapshots reuse the queue catalog they already fetch to select the media-relative position and its matching timestamp. An active queue clock is used only when its current queue-item ID matches the player's current media (or their media URIs match when IDs are unavailable). This avoids stream-relative zero positions after seeking or resuming; external sources, mismatched items and missing clocks retain the player-clock fallback.

`homeii_flow/timers/set` accepts `{player, scope:"music_assistant", mode:"duration"|"end_of_item"|"end_of_chapter", seconds?}`. Duration accepts integer seconds 1–86400 or integer minutes. Native timers always stop playback. End modes imply native ownership. The result includes `id:"ma:<player_id>"`, `player`, `player_id`, `scope`, `mode`, `enabled` and `ends_at` (ISO or null while an end timer waits in paused playback).

`timers/get` accepts optional `player`, reads MA's sleep timer and, when the server advertises timer modes, player state. It includes `native_timer` and an active native entry in `timers`. Optional read failures retain Engine timers and return `native_timer_error: {code, ma_error_code}`; known absent native reads are skipped. `timers/delete` accepts `scope:"music_assistant"` plus player, or `timer_id:"ma:<id>"`. Native timer commands are `players/sleep_timer/get`, `set`, and `clear`.

No native timer is stored as an Engine executor. Unsupported modes are rejected before any ownership change. Setting a supported timer removes all legacy timers targeting that same native player before dispatch. A supported native timer is cleared before saving a legacy timer. Uncertain MA writes are never replayed and do not restore the conflicting former timer. MA 2.10 duration requests send `player_id` and `seconds`, without `mode`; end modes require the advertised `mode` parameter.

Timer set/delete requests share an Engine mutation lock, so overlapping native/local requests cannot leave two owners. A local replacement is fully validated before clearing a native timer. A denied or unconfirmed clear prevents installing the local replacement.

Due-timer and switch runners claim the exact stored timer version under the same lock and persist its removal before dispatch; the playback wait runs outside the lock. Concurrently saved replacements remain intact. A failed claim save restores the pending timer without dispatch. A failed or uncertain dispatched action remains consumed and is reported without automatic replay.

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

`lighting/set` adds `owner:"homeii"|"music_assistant"`. Existing rules default to HOMEii. MA ownership suppresses HOMEii image/color/light work for that rule, without claiming to configure or enable MA lighting. Provider detection is metadata only. MCP exposes `/mcp` for loaded `mcp_server`. The MA 2.10 `fastmcp_server` provider has a configurable mount path: discovery reports its availability and `default_endpoint_path:"/mcp/v1"`, with `endpoint_path:null` because the configured value is unknown. Authentication and Assist tool grants remain with MA and the external client.

## MA 2.10 compatibility audit

Checked official 2.10.0 and [2.10.15, the latest 2.10 patch checked in this audit](https://github.com/music-assistant/server/releases/tag/2.10.15). Contract evidence:

| Area | Official 2.10 contract and Engine behavior |
| --- | --- |
| Minimum schema | Server [2.10.0 schema 63](https://github.com/music-assistant/server/blob/2.10.0/music_assistant/constants.py#L51) and [2.10.15 schema 65](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/constants.py#L51) satisfy the unchanged Engine minimum 63. |
| Playback | [`play_media`](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/controllers/player_queues/controller.py#L496) accepts `start_item` and `sort_by`, not typed sort or `start_position`. Baseline playback and these legacy arguments work even when docs discovery fails. Explicit newer arguments fail before playback rather than being silently dropped. |
| Library | [`library_items`](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/controllers/music/media/base.py#L481) uses `limit`, `offset`, `order_by`. Existing requests retain that shape. Typed sort requires advertised support. [`album_tracks`](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/controllers/music/media/albums.py#L369) and [`playlist_tracks`](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/controllers/music/media/playlists.py#L127) have no paging/sort arguments; the card requests full legacy details. |
| Streaming | The legacy [WebSocket handler](https://github.com/music-assistant/server/blob/2.10.0/music_assistant/controllers/webserver/websocket_client.py#L264) emits partial chunks for async generators. Engine already aggregates them and clears the command state at completion; regression coverage now exercises this real client behavior. |
| Timers | [`set_sleep_timer(player_id, seconds)`](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/controllers/players/controller.py#L630), get expiry and clear exist in both tags. End modes do not. Local Engine timers remain available when optional MA reads fail. |
| Announcements | [URL and message announcements](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/controllers/players/announcements.py#L177) already accept volume, language and TTS engine. Existing HA TTS mapping and acknowledgement handling need no 2.10-specific mutation. |
| Discovery | Both tags provide `/api-docs/commands.json`, `auth/me` and `auth/scopes`. Command docs contain `parameters` and `required_scope`. Failed discovery remains unknown, never an invented empty command catalog. [Roles](https://github.com/music-assistant/models/blob/1.1.204/music_assistant_models/auth.py#L13) are `admin`, `user`, `guest`, `service`. |
| MCP | [`fastmcp_server` default mount](https://github.com/music-assistant/server/blob/2.10.0/music_assistant/providers/fastmcp_server/constants.py#L19) is `/mcp/v1`; it is configurable, so presence alone never establishes the configured endpoint. |

Playlist mutations and advanced media commands remain governed by the discovered server signature; the bridge does not strip unsupported safety arguments or invent equivalent behavior. This is source-contract and automated runtime verification, not a claim of a physical MA 2.10 device test.

### Local acceptance evidence (2026-12-04)

`tests/test_ma_wire_contract.py` runs the complete production MA client over real aiohttp WebSockets bound only to `127.0.0.1`, with explicit 2.10.0/schema 63 and 2.10.15/schema 65 wire fixtures. It checks authentication framing, streamed playlist results with interleaved events, permission-denial code 22 crossing the Engine bridge, and a mutation whose socket closes before acknowledgement: the result is uncertain, reconnect restores reads, and the mutation is sent exactly once. The permission fixtures represent a guest scope denial and a member item-access denial; they do not claim to validate a real server's account policy.

Timer tests also cover concurrent native/local ownership, concurrent delete, rejected and uncertain native clears, unsupported modes, invalid replacement input, and preservation of Engine timers when optional MA reads fail. Announcement checks cover uncertain native dispatch without fallback and explicit HA TTS without a real HA entity. Lighting checks include switching ownership during an artwork download before the light command is dispatched.

A full isolated MA 2.10 server was not launched on this Windows host: Docker and ffmpeg are absent, and WSL reports that it is not installed. The official [2.10.15 source requirements](https://github.com/music-assistant/server/blob/2.10.15/README.md#running-the-server) require system/native components; installing a Linux/container runtime or adapting that server to Windows is outside this local acceptance run. Actual MA 2.10 account permissions, provider behavior, audible announcements and physical light output remain device/server acceptance checks.

Source contracts were checked against the official [MA 2.11.0rc1 source](https://github.com/music-assistant/server/tree/2.11.0rc1) and its pinned `music-assistant-models==1.1.257`. Physical integration and provider behavior remain release acceptance checks.
