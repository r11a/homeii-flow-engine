# HOMEii Flow Engine 1.2.0

Companion to [HOMEii Music Flow 6.2.0](https://github.com/r11a/homeii-music-flow/releases/tag/v6.2.0). Update the Engine through HACS first and restart Home Assistant before updating the card. Music Assistant 2.10 remains supported, with newer functionality enabled through capability discovery.

## New capabilities

- Save named ad-hoc speaker groups centrally in each Engine instance. Admins manage presets, and authorized users can recall them across dashboards. The response names unavailable or incompatible players and can select an available coordinator when the original one is offline. Static MA groups remain owned by MA.
- Discover available commands, arguments, provider features, permissions and menu metadata in the background. Route collection sort and start-item context, fractional seek, editing, migration, bookmarks, smart mixes, live sources, sharing and listening statistics through the supported APIs.
- Support native duration, end-of-item and end-of-chapter timers alongside legacy timers. Serialize ownership switches and protect newer timers from older callbacks.
- Support Music Assistant-owned artwork lighting as an alternative to Engine-owned lighting. Add a read-only MCP health check that initializes the endpoint and enumerates tools without executing them.

## Reliability fixes

- Verify Pause during playback startup and retry it once only when the same media is confirmed to still be playing. Preserve sequential transport gestures and respect newer commands.
- Match queue clocks to media, preserve complete fresh track metadata for playback, and release transport locks before readback. Coalesce provider searches.
- Hold further queue mutations while an already dispatched playback command has an unresolved outcome. Report uncertainty separately from a rejected new request. Reconnect and authenticate with bounded waits, and avoid replaying disconnected mutations.
- Preserve provider errors and distinguish like/dislike from library membership. Preserve cached Spotify proxy artwork and capability-gated crossfade.
- Announcements distinguish accepted, partial and unconfirmed results. History storage failures preserve acknowledgements, and ambiguous timeouts do not replay audio or manually resume the queue.
- Scope live MA subscriptions to each authenticated HA user's allowed players and Engine instance. This avoids the unauthorized event-bus subscription reported by non-admin users. [Engine #6](https://github.com/r11a/homeii-flow-engine/issues/6)

Track Radio resolution still depends on Music Assistant and the provider. A command already dispatched to MA may finish after the client stops waiting.

[Compare all source changes since 1.1.1](https://github.com/r11a/homeii-flow-engine/compare/v1.1.1...v1.2.0)
