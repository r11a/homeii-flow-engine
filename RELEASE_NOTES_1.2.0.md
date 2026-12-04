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
- Preserve an immediate Pause during playback startup. The existing per-player command queue waits for the device to start, then checks that Pause took effect. A successful acknowledgement followed by still-playing state allows one corrective Pause for the same media; failures and timeouts are never replayed. Newer playback intent cancels the pending check/correction; repeated Next/Previous taps remain ordered.
- Add a read-only MCP health check from inside Home Assistant: initialize and enumerate the configured MA server's tools with bounded time/response size, sanitized errors and a short cache. This verifies server readiness without executing tools or granting access to an AI agent.

Validation: 204 Python unit tests and repository validation pass locally. Local HA configuration check/restart and Engine version readback succeeded. Live MA 2.11.0rc1 capability discovery, smart playlist preview/create, statistics, playlist paging/sort and native timer set/read/cancel were exercised. Immediate Play/Pause revealed both an idle-state race and WiiM acknowledging Pause while continuing playback; startup verification and bounded correction cover both. Shower playback was tested only at volume 0, then stopped. MCP reported ready with 15 tools from inside HA; agent permissions and AI tool execution remain pending explicit approval. MA 2.10.0/2.10.15 source contracts and automated compatibility fixtures were checked; no live 2.10 server was substituted. Hardware/provider matrix checks, live MA 2.10, audible announcements, physical lighting and long-session device performance remain external acceptance checks. The card's `docs/6.2.0-local-acceptance.txt` records the complete scope and limits.

MA RC1 still selects playlist start items by URI; exact duplicate occurrences cannot be promised. Playlist import/migration and other background jobs must be observed through `tasks/get` before reporting completion. API capabilities can exist while a specific provider or player does not support the action.

## Local completion round, 4–5 December 2026

- Reuse complete fresh cached track metadata for playback; collections and radio keep their native MA source semantics.
- Retain the real response after a sent native playback request times out or its caller cancels. While unresolved, reject further mutations for that queue rather than piling up old selections. Overlapping unresolved requests and group followers are covered; volume/mute, reads and independent players remain available. Normal transport adds no extra lookup.
- Distinguish an uncertain original request from a subsequent command that was not sent. Disconnect ends response tracking; this does not cancel the original MA operation.
- Do not turn accepted announcements into failures when history/activity storage fails; log the recording failure without replaying audio.
- 224 Python tests passed. Native MCP discovery and an actual read-only ChatGPT `get_players` call succeeded. Existing Assist access was preserved alongside the MA tool grant.
- Real HA non-admin event routing, cross-instance filtering and redaction passed. Temporary second Engine identity retained MA user permissions while the original remained admin; test entry/token were removed.

The MA RC1 dynamic-pool fetch can still hold the server's playback lock under provider throttling. MA exposes no native cancellation API for that dispatched operation. These changes prevent additional late queue mutations; they do not remove Spotify limits or claim to fix MA's unbounded resolver. Physical Sonos/Apple Music and restricted-provider account acceptance remain outstanding.
