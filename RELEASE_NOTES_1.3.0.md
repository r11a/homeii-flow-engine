# HOMEii Flow Engine 1.3.0

Companion to [HOMEii Music Flow 6.3.0](https://github.com/r11a/homeii-music-flow/releases/tag/v6.3.0). Update this integration first, restart Home Assistant, check the Music Assistant connection, then update the card and refresh the dashboard.

## Playback and Spotify

- A new selection or Stop can supersede a pending selection while the Engine resolves the active queue. Already dispatched Music Assistant commands cannot be recalled.
- Reuse a complete, fresh MA track from the active queue or media cache when available. Partial, unavailable and invalidated items fall back to their URI. Track radio keeps its original seed.
- On servers advertising paged playlist reads, check known static Spotify playlists before taking the player lock. Concurrent requests share a read. After four seconds without tracks, return control with the queue intact. A late read can warm the cache but cannot start playback.
- Next, Previous, Play, Pause, Stop and direct queue selections can interrupt preparation. A successful check still hands the full playlist URI to MA, preserving queue order, shuffle and native collection behavior.
- Avoid retaining an empty playlist response for the normal cache lifetime. Keep the native path for other providers, dynamic library playlists, scheduled playback and older MA APIs. Spotify account limits can still delay or prevent playback.

## Listening scenes and lighting

- Prepare the playlist before regrouping speakers or applying scene volume. Errors identify the failed step and preserve the list of completed actions.
- A scene can temporarily use a HOMEii light assigned to an idle or unavailable player. The saved assignment remains in place. Stop releases the temporary assignment, and a startup grace period covers delayed player events.
- Protect active, paused and buffering players, other temporary assignments and lights managed by MA. Return the conflicting player to the card. Unrelated lights on the original player continue to follow its artwork.
- Recheck ownership after artwork downloads and before light writes. Report temporary assignments separately from saved rules.

## Performance and compatibility

- Share concurrent player, now-playing and matching queue reads. Isolate queue reads by revision so old responses cannot replace newer data.
- Reuse a complete active queue response when MA provides it and fetch details when needed. A disconnected reader does not cancel a shared read.
- Music Assistant 2.10 remains supported. Newer features depend on advertised commands and permissions. Existing configuration entries and saved scenes are retained.

## Installation and rollback

Use HACS or extract the attached ZIP and copy the complete `custom_components/homeii_flow` directory to `/config/custom_components/`. Restart Home Assistant. For rollback, restore the [1.2.0 Engine](https://github.com/r11a/homeii-flow-engine/releases/tag/v1.2.0) and [6.2.0 card](https://github.com/r11a/homeii-music-flow/releases/tag/v6.2.0) together from a backup.

Thanks to [Hüseyin Karacabey (@neynefes)](https://github.com/neynefes) for the companion card’s [Turkish translation](https://github.com/r11a/homeii-music-flow/pull/112).
