"""Latest-selection scheduling without replaying or piling up MA mutations."""
import asyncio
import copy
import time


def cached_playback_track(uri, caches, current_queue=None):
    """Reuse a fresh, complete MA track instead of resolving its URI again.

    Only inspect existing response containers, never artwork or arbitrary metadata.
    MA still validates provider access and availability when enqueuing the item.
    A miss stays on the native URI path; it must never trigger a speculative read.
    """
    now = time.monotonic()
    roots = [current_queue] if isinstance(current_queue, dict) else []
    for cache in caches:
        for record in reversed(list(cache.values())):
            if record.get("invalidated") or float(record.get("fresh_until") or 0) <= now:
                continue
            roots.append(record.get("result"))
    remaining = 10000
    for root in roots:
        pending = [root]
        while pending and remaining:
            value = pending.pop()
            remaining -= 1
            if isinstance(value, list):
                pending.extend(value[:remaining])
            elif isinstance(value, dict):
                if (value.get("uri") == uri and value.get("media_type") == "track"
                        and value.get("item_id") and value.get("provider") and value.get("name")
                        and value.get("available") is not False
                        and isinstance(value.get("provider_mappings"), list)
                        and value["provider_mappings"]):
                    return copy.deepcopy(value)
                pending.extend(value[key] for key in (
                    "data", "items", "tracks", "results", "normalized",
                    "current_item", "next_item", "media_item",
                ) if isinstance(value.get(key), (dict, list)))
    return uri


def spotify_playlist_probe(payload, library_cache):
    """Only preflight known Spotify collections, never mixes or unrelated media."""
    uri = str(payload.get("media_id") or payload.get("media_content_id") or payload.get("uri") or "").strip()
    provider, _, item_id = uri.partition("://playlist/")
    if not item_id or payload.get("radio_mode") or payload.get("_scheduled_playback"):
        return None
    if provider == "library":
        for record in reversed(list(library_cache.values())):
            if record.get("invalidated"):
                continue
            result = record.get("result")
            if not isinstance(result, dict):
                continue
            items = result.get("items") or []
            item = next((row for row in items if isinstance(row, dict) and row.get("uri") == uri), None)
            if item is None:
                continue
            mappings = item.get("provider_mappings") or []
            if item.get("is_dynamic") or not mappings or any(
                not isinstance(mapping, dict) or mapping.get("provider_domain") != "spotify"
                for mapping in mappings
            ):
                return None
            break
        else:
            return None
    elif provider.split("--", 1)[0] != "spotify":
        return None
    # Match the detail view's first page to share both cache and in-flight reads.
    return {"command": "music/playlists/playlist_tracks", "args": {
        "item_id": item_id, "provider_instance_id_or_domain": provider,
        "limit": 100, "offset": 0, "force_refresh": False,
    }}


class PlaylistNotReady(RuntimeError):
    code = "ma_playlist_delayed"


class PlaybackSuperseded(RuntimeError):
    code = "playback_superseded"


class PlaybackRequests:
    def __init__(self):
        self._latest = {}
        self._locks = {}
        self._intents = {}
        self._started = {}
        self._preparing = {}
        self._queue_selections = {}
        self._sequence = 0
        self._playlist_reads = {}
        self.playlist_timeout = 4.0
        self.startup_timeout = 8.0
        self.pause_confirmation_timeout = 3.0
        self.pause_correction_delay = .75

    async def prepare_playlist(self, probe, read):
        """Keep slow provider reads off the transport lock. Late reads only warm the cache."""
        key = (probe["args"]["provider_instance_id_or_domain"], probe["args"]["item_id"])
        task = self._playlist_reads.get(key)
        if task is None:
            task = self._playlist_reads[key] = asyncio.create_task(read(probe))

            def done(future):
                if self._playlist_reads.get(key) is future:
                    self._playlist_reads.pop(key, None)
                if not future.cancelled():
                    future.exception()

            task.add_done_callback(done)
        try:
            async with asyncio.timeout(self.playlist_timeout):
                response = await asyncio.shield(task)
        except TimeoutError as err:
            raise PlaylistNotReady("Spotify has not returned the playlist. Playback was not changed.") from err
        except Exception as err:  # MA may wrap a timeout in a service exception.
            if getattr(err, "code", None) == "ma_rate_limited" or "timed out" in str(err).lower():
                raise PlaylistNotReady("Spotify has not returned the playlist. Playback was not changed.") from err
            raise
        data = response.get("data") if isinstance(response, dict) else response
        if isinstance(data, dict):
            data = data.get("items") or data.get("tracks")
        if not data:
            raise PlaylistNotReady("Spotify returned no tracks. Playback was not changed.")

    def cancel_preparation(self, player):
        ticket = self._preparing.get(player)
        if ticket is not None and self._latest.get(player) is ticket:
            self._latest.pop(player, None)

    def cancel_queue(self, queue_id):
        """A transfer, queue clear or explicit queue selection supersedes Play All."""
        self.cancel_preparation(queue_id)
        if self._latest:
            self._sequence += 1
            self._queue_selections[queue_id] = self._sequence

    async def run(self, player, execute, verify=None, *, guarded=False, prepare=None, append_uris=None, command=None):
        ticket = object()
        self._sequence += 1
        sequence = self._sequence
        self._latest[player] = ticket
        self._intents[player] = ticket
        lock = self._locks.setdefault(player, asyncio.Lock())
        owning_queue = None
        try:
            if prepare is not None:
                self._preparing[player] = ticket
                try:
                    await prepare()
                finally:
                    if self._preparing.get(player) is ticket:
                        self._preparing.pop(player, None)
            async with lock:
                if self._latest.get(player) is not ticket:
                    raise PlaybackSuperseded("A newer media selection replaced this request.")
                # MA has no cancel-message API once a mutation is dispatched.
                # Serialize it and drop superseded waiters before dispatch,
                # rather than letting every intermediate selection reach MA.
                dispatched = not guarded

                def before_send(queue_id=None):
                    nonlocal dispatched, owning_queue
                    if self._latest.get(player) is not ticket:
                        raise PlaybackSuperseded("A newer media selection replaced this request.")
                    # A follower can finish resolving its queue after a newer
                    # selection on the leader. Preserve request order across both ids.
                    if self._queue_selections.get(queue_id or owning_queue, 0) > sequence:
                        raise PlaybackSuperseded("A newer selection replaced this queue.")
                    if queue_id:
                        owning_queue = queue_id
                        self._queue_selections[queue_id] = sequence
                    dispatched = True

                try:
                    result = await execute(before_send) if guarded else await execute()
                finally:
                    if dispatched:
                        self._started[player] = time.monotonic()
            # Only the native mutation needs serialization. A slow readback
            # must not hold Stop/Pause behind an already accepted Play.
            def check_current():
                if (self._intents.get(player) is not ticket
                        or owning_queue and self._queue_selections.get(owning_queue) != sequence):
                    raise PlaybackSuperseded("A newer playback command replaced this request.")
            if verify is not None:
                check_current()
                result = await verify(result, check_current)
                check_current()
            if append_uris:
                # A slow source resolution must not monopolize the transport lock.
                # Only serialize actual queue writes and never replay a failed chunk.
                confirmed_item = ((result.get("player_after") or {}).get("current_item") or {}).get("queue_item_id")
                for offset in range(0, len(append_uris), 100):
                    check_current()
                    response = await command({
                        "command": "player_queues/get_active_queue", "args": {"player_id": player},
                    })
                    queue = response.get("data", response) if isinstance(response, dict) else None
                    if not owning_queue or not isinstance(queue, dict) or queue.get("queue_id") != owning_queue:
                        raise PlaybackSuperseded("The active queue changed during Play All.")
                    current_item = (queue.get("current_item") or {}).get("queue_item_id")
                    if confirmed_item and current_item and confirmed_item != current_item:
                        raise PlaybackSuperseded("The current selection changed during Play All.")
                    async with lock:
                        check_current()
                        await command({"command": "player_queues/play_media", "args": {
                            "queue_id": owning_queue, "option": "add", "media": append_uris[offset:offset+100],
                        }})
                check_current()
            return result
        finally:
            if self._latest.get(player) is ticket:
                self._latest.pop(player, None)
            if not self._latest:
                self._queue_selections.clear()

    async def transport(self, player, command, execute, read_player):
        """Do not lose Pause while MA still reports the starting device as idle.

        A new transport intent invalidates a waiting pause. An acknowledged but
        unapplied startup Pause may be corrected once after state readback.
        Failed or uncertain commands are never replayed.
        """
        ticket = object()
        self._intents[player] = ticket
        self.cancel_queue(player)
        if command == "stop":
            # Do not start a queued selection after the user has pressed Stop.
            self._latest.pop(player, None)
        lock = self._locks.setdefault(player, asyncio.Lock())
        async with lock:
            def check_current():
                # Relative commands (Next/Previous) remain ordered: two taps
                # mean two skips. Only a deferred Pause can become obsolete.
                if command == "pause" and self._intents.get(player) is not ticket:
                    raise RuntimeError("A newer playback command replaced this request.")

            check_current()
            started = self._started.get(player)
            startup_pause = command == "pause" and started is not None and time.monotonic() - started < 8
            if startup_pause:
                deadline = time.monotonic() + self.startup_timeout
                while True:
                    check_current()
                    try:
                        state = await asyncio.wait_for(read_player(), max(.01, deadline - time.monotonic()))
                    except TimeoutError as err:
                        raise RuntimeError("The player is not ready to pause. Check its connection and try again.") from err
                    check_current()
                    if not isinstance(state, dict):
                        raise RuntimeError("Music Assistant did not report the player state.")
                    playback = state.get("playback_state") or state.get("state")
                    if playback == "playing":
                        break
                    if state.get("available") is False or time.monotonic() >= deadline:
                        raise RuntimeError("The player is not ready to pause. Check its connection and try again.")
                    await asyncio.sleep(0.15)
            check_current()
            try:
                result = await execute()
                if startup_pause:
                    await self._confirm_startup_pause(execute, read_player, check_current, state)
                return result
            finally:
                if command in {"play", "next", "previous"}:
                    self._started[player] = time.monotonic()
                elif command in {"pause", "stop"}:
                    self._started.pop(player, None)

    async def _confirm_startup_pause(self, execute, read_player, check_current, initial):
        """Verify startup Pause; WiiM can acknowledge it before applying it."""
        media_uri = (initial.get("current_media") or {}).get("uri")
        correction_at = time.monotonic() + self.pause_correction_delay
        corrected = False
        try:
            async with asyncio.timeout(self.pause_confirmation_timeout):
                while True:
                    check_current()
                    state = await read_player()
                    check_current()
                    if not isinstance(state, dict) or state.get("available") is False:
                        raise RuntimeError("Could not confirm Pause. Check the player connection.")
                    current_uri = (state.get("current_media") or {}).get("uri")
                    if media_uri and current_uri and media_uri != current_uri:
                        raise RuntimeError("The playing media changed before Pause was confirmed.")
                    playback = state.get("playback_state") or state.get("state")
                    if playback in {"paused", "idle"}:
                        return
                    if playback == "playing" and not corrected and time.monotonic() >= correction_at:
                        # Explicit Pause is idempotent. Correct only a successful
                        # acknowledgement followed by fresh still-playing state,
                        # never a timeout, newer intent or different media.
                        await execute()
                        corrected = True
                    await asyncio.sleep(.15)
        except TimeoutError as err:
            raise RuntimeError("Could not confirm Pause. Check the player and try again.") from err
