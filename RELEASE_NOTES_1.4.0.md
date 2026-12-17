# HOMEii Flow Engine 1.4.0

**Security update recommended for all installations.** Install this Engine first, restart Home Assistant and verify the connection before updating to [HOMEii Music Flow 6.4.0](https://github.com/r11a/homeii-music-flow/releases/tag/v6.4.0).

## Safer artwork and radio logos

Thank you to [@ReneNulschDE](https://github.com/ReneNulschDE) for reporting the artwork proxy issue and contributing [PR #9](https://github.com/r11a/homeii-flow-engine/pull/9).

- Artwork links now use a secret generated and stored by each Engine installation. Older links are refreshed as cached items load.
- Both artwork views check the content type, recognize raster image signatures, limit downloads to 10 MiB and return browser security headers. Cache hits and conditional responses use the same safeguards.
- Third-party artwork uses a separate connection pool with no MA credentials or cookies. The connector checks destination addresses during DNS resolution. Redirects are disabled and public URLs are kept separate from trusted local artwork routes.
- External artwork retains its classification across restarts. Older cache entries with absolute URLs are treated conservatively. A 48 MiB limit complements the item count limit on the in-memory artwork cache.

**What you may notice** — Some images may reload once. Logos that require a redirect, use an unsupported format such as SVG, or resolve to a private host may be unavailable. The station can still play. Use a direct public raster image URL for a custom station logo.

## One dashboard for multiple listeners

- Optional family assignments link an authenticated HA user to a dedicated MA account, Engine instance and profile, with a preferred room. Existing shared setups continue to work with assignments off.
- The Engine verifies the MA role, checks assignment conflicts and prevents a stale or ambiguous assignment from silently switching accounts. Guest-token setup errors include guidance.
- See [family setup and access controls](https://github.com/r11a/homeii-flow-engine/blob/v1.4.0/docs/LOCAL_SCENES_AND_INSTANCES.md) for the setup steps and implications for automations. This addresses [card #101](https://github.com/r11a/homeii-music-flow/issues/101).

## Groups, queues and playback

- Native group volume and mute target the leader when available. Individual and group levels are kept separate. Existing volume limits and MA permissions still apply.
- Saved speaker levels can be restored for joining members when explicitly enabled.
- Play All starts with the first selection and adds the remaining tracks in order. New selections and changes to the group invalidate outdated work. Native shuffle is supported where available.
- Queue transfers preserve pause state unless explicitly overridden. Autoplay metadata survives queue compaction so it can be excluded when saving a playlist.
- Updated Music Assistant command handling, capability checks, connection lifecycle and Sendspin integration. MA 2.10 compatibility paths are retained. Features depend on server capabilities and account permissions.

## Upgrade and verification

1. Back up Home Assistant. In HACS update **HOMEii Flow Engine** under Integrations and restart Home Assistant. For a manual install, extract the attached ZIP and replace the complete `custom_components/homeii_flow` folder.
2. Check that the integration loads, the expected players are visible and artwork loads. Existing shared installations do not need family assignments.
3. Update the companion card to **6.4.0** and reload your dashboards. Keep only one card resource.

The manual ZIP contains the integration under `custom_components/homeii_flow`. A SHA-256 checksum is included separately. HACS uses the integration files in the tagged repository.
