# HOMEii Flow Engine 1.2.0 — local candidate

Companion to HOMEii Music Flow 6.2.0. Installed locally on 192.168.1.171 on 4 December 2026; not published.

- Discover MA commands, argument names, permission scopes, provider features and safe menu metadata. Unsupported and unknown are distinct. Background discovery does not delay the player bootstrap.
- Pass parent playlist/album context, `start_item`, display sort and fractional start positions through the existing playback endpoint. Preserve RC1 crossfade availability, group relationships, chapter and bookmark-copy metadata.
- Allow the official playlist editing/migration, bookmarks, smart playlists, statistics, live sources, sharing and provider action APIs. Writes expire detail pages before readback; MA remains responsible for provider permissions and stale playlist-position checks.
- Add server-owned duration/end-item/end-chapter timers to the existing timer endpoints. Switching ownership cancels the previous same-player timer. Legacy Engine timers remain available on older servers.
- Report announcements as accepted, partial or unconfirmed. An acknowledgement timeout does not claim playback failed or resend audio. Native-only players can use MA announcement support. HOMEii does not manually resume a queue after an announcement.
- Preserve permission and rate-limit errors, separate like/dislike from library membership, retain fractional seek positions, and preserve the previously prepared Spotify proxy-artwork fix.
- Allow a stored artwork-lighting owner of `homeii` or `music_assistant`; MA ownership stops HOMEii color dispatch. MA lighting setup remains in MA.
- Bound stalled WebSocket connection, authentication and close operations. Reject pending commands before cleanup, preserve cancellation cleanup, and reset reconnect delay after a healthy session. Disconnected playback mutations are never replayed.

Validation: 161 Python unit tests, repository validation, Python compilation and whitespace checks pass locally. Local HA configuration check/restart and Engine version readback succeeded. Live MA 2.11.0rc1 capability discovery, smart playlist preview/create, statistics, playlist paging/sort and native timer set/read/cancel were exercised. Shower playback was verified only at volume 0, then stopped. MA 2.10.0/2.10.15 source contracts and automated compatibility fixtures were checked; no live 2.10 server was substituted. Hardware/provider matrix checks, live MA 2.10, audible announcements, physical lighting and long-session device performance remain external acceptance checks. MCP status describes a detected MA provider; the Engine does not execute MCP requests or grant tools to Assist. The card's `docs/6.2.0-local-acceptance.txt` records the complete scope and limits.

MA RC1 still selects playlist start items by URI; exact duplicate occurrences cannot be promised. Playlist import/migration and other background jobs must be observed through `tasks/get` before reporting completion. API capabilities can exist while a specific provider or player does not support the action.
