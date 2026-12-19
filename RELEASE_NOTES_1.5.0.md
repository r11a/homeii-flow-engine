# HOMEii Flow Engine 1.5.0

**Install this integration before [HOMEii Music Flow 6.5.0](https://github.com/r11a/homeii-music-flow/releases/tag/v6.5.0).** Restart Home Assistant after installation. Existing installations can keep their configured MA connection.

## My Flow

- New `homeii_flow/my_flow/get` endpoint combines a rolling seven-day player summary, the previous week's total and a per-room breakdown with smart playlists. Player minutes respect entity read permissions and can include simultaneous playback.
- Builds up to seven dynamic mixes using available library samples, favorites, recent history and monthly or all-time rankings. Responses share a deduplicated track catalog. Each mix has up to 24 tracks. No playlists are written back to music providers.
- Independent source requests use time limits and can return partial results. Account rankings reflect the MA credentials connected to the Engine. A shared MA account may show shared listening history.
- New administrator-only `homeii_flow/my_flow/room` controls opt-in room learning. It is disabled by default. The existing activity tick samples sustained playback of identifiable tracks, excluding paused and buffering states. The Engine retains up to 500 entries per enabled room for at most 90 days. Disabling a room deletes its local history. Only administrators receive room-specific mixes.
- Room mixes cover frequent tracks, mornings (05:00–12:00) and nights (19:00–05:00), using local time. These are player observations, not identification of the listener.

## Visuals and displays

- The Engine relays live visual data from supported MA MilkDrop providers to the card. Ambient and Live Wave use compact data. MilkDrop modes request full samples when needed. Subscriptions are released when the client leaves.
- Administrator display commands list compatible MA dashboards, show Now Playing or Party when supported and hide the remote display. The player and the display remain separate controls.
- Optional features use capability discovery. MA 2.11 supports core playback and history where permitted. The new visualizer and radio playlist features need compatible providers. Users do not need to upgrade to a beta for ordinary playback.

## Playback and library reliability

- Resolve distinct player and queue IDs while preserving explicit active queue and group leader priority.
- Adapt artist track and album requests to the server's supported filter arguments. Avoid caching empty responses on affected library detail paths so a retry can fetch fresh content.
- Retains the artwork protections and user routing introduced in 1.4.0.

## Installation and verification

1. Back up Home Assistant, including integration storage. In HACS update HOMEii Flow Engine as an Integration. For a manual installation extract `homeii-flow-engine-1.5.0.zip` and copy the complete `custom_components/homeii_flow` directory under your Home Assistant configuration. Avoid nesting a second custom_components folder.
2. Restart Home Assistant, verify the Engine connection and check your players. Then update the card to 6.5.0 and refresh the dashboard. No room learning is enabled by the update.
3. Check **Actions → Smart listening → My Flow**. Optional mixes depend on library content, history, permissions and enabled providers. HACS update detection [#7](https://github.com/r11a/homeii-flow-engine/issues/7) still needs confirmation on affected installations.

**Validation:** 284 Engine tests passed, repository checks and Python compilation completed. MA 2.11.0 API signatures and isolated HACS 2.0.5 file installation were checked. A live MA 2.11 server and a full HACS UI upgrade were not part of these checks.

**Rollback:** restore card 6.4.1 first, then Engine 1.4.0 with its backed-up storage and restart Home Assistant.
