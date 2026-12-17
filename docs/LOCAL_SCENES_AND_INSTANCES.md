# Local preview: listening scenes and isolated Engine connections

This is local development work, not a published release.

## Listening scenes

Open the card → Smart → Scenes. An administrator can save a name, leader,
additional group members, a Music Assistant media URI, an optional initial
volume and lights to follow the artwork. Leaving volume empty preserves volume.
The current-track button fills the URI; playlist URIs can be copied from MA.

Starting a scene checks player availability, groups the chosen members, applies
volume, requests playback, then enables artwork lighting. These steps are not an
atomic transaction. If a step fails, the screen identifies that step and lists
the completed steps. It does not repeat an uncertain playback command or undo
subsequent user actions. “Commands accepted” is not proof that sound is audible.
Scenes sharing any player cannot start concurrently.

Scenes persist in Engine storage by HOMEii profile. They are available to HA
automations without an open card:

```yaml
action: homeii_flow.run_scene
data:
  instance_id: default
  profile_id: default
  scene_id: COPY_THE_ID_FROM_THE_SCENE
```

Shared scene editing and the HA service require an administrator. Non-admin
card users can start scenes only when they have control permission for all
target HA entities. Scene playback does not currently support a volume ramp.

## Multiple MA connections

Configure a separate Engine integration entry for each connection, with a
distinct instance ID and the appropriate MA URL/token. Set the card's
`homeii_engine_instance_id` to that ID. A HOMEii profile ID separates HOMEii
preferences; it does not change the MA account behind a token.

Each entry has its own client, caches, opaque artwork tokens, persisted state
and events. An unknown explicit instance fails rather than silently selecting
another account. Actual library visibility remains governed by MA and its
configured providers; HOMEii cannot promise provider-level privacy MA does not
implement.

The first existing entry retains the legacy storage. Additional entries use
separate storage. Old settings previously shared across additional entries are
not copied automatically, to avoid duplicating schedules and announcements.
Keep a backup and re-create the intended settings for those entries.

## Family assignments on a shared dashboard

1. Add a HOMEii Flow Engine connection for each person. Give it a unique
   instance ID and sign in as that person's Music Assistant user. Configure
   the allowed players and providers in MA. Use a regular MA user for a
   non-admin. Guests cannot create long-lived tokens in
   [MA 2.10.15](https://github.com/music-assistant/server/blob/2.10.15/music_assistant/controllers/webserver/auth.py)
   or [MA 2.11 RC1](https://github.com/music-assistant/server/blob/2.11.0rc1/music_assistant/controllers/webserver/auth.py).
2. In Home Assistant, go to Settings → Devices & services → HOMEii Flow
   Engine → Configure → Family member and preferred player. Check the
   displayed instance, profile and MA role. Select an active HA account and
   optionally a preferred room from that MA connection. Save and repeat for
   each person.
3. Leave both Engine identifiers blank on the shared card and reload it.
   An explicit card player still takes priority over the preferred room.
   A preferred room must be visible and available. It follows the normal
   active-player and pinned-player rules.

The first assignment or **Administrators only** entry enables restricted
routing for all non-admins, including when an assigned entry is disabled.
Unassigned non-admins have no Engine route. A non-admin cannot select
another instance or profile. HA administrators retain explicit routing.
Automations without an HA user context retain their configured targets.
HA entity visibility and other integrations remain subject to HA permissions.

Assigning a different member starts separate storage for schedules, media
caches and preferences. Changing a preferred room keeps that storage.
Replacing a token or server requires assigning the account again. Use
**Administrators only** to revoke a member while keeping restricted routing.
Selecting **Off** on every entry restores the previous shared behavior and
entry storage. Recheck schedules before returning an entry to shared use.
The Engine checks the token role through `auth/me` on connection. MA enforces
player, provider and command permissions. Use separate browser profiles for
untrusted users because browser storage belongs to the shared HA origin.

## Additional HA sensors

- Listening scenes: count and IDs for the entry's profile.
- Artwork lighting active: count of enabled lighting rules, not proof that a
  lamp is currently receiving a new color.
- Last failed action: most recent failure recorded in Engine activity; not a
  complete log of every browser or external MA failure.

Existing listening-time, most-active-player, timer, schedule and group sensors
remain available. Timers and schedules run in the Engine without an open card.
Announcement completion/restoration is owned by Music Assistant. Queue transfer
uses MA's transfer operation; copying a queue while leaving the source playing
is not implemented by this change.

## Additional local controls
- Schedules accept `fade_seconds` (0–600): start at zero and increase after playback confirmation, cap at active volume limits, stop on pause or detected manual change. Off by default. HA shutdown cancels an in-flight fade; it is not resumed on startup.
- Volume rules accept `suspend_minutes` (0–1440): persist an absolute expiry, automatically enforce again after expiry, 0 resumes, omitted preserves current suspension. This never raises the player's volume.
- Queue transfer accepts `copy: true`: copy a finite snapshot of at most 2000 items without stopping source. Replaces target queue and starts its current track from the beginning. No sync or dynamic-radio copying. Requires auto_play. No retry of uncertain mutations.
