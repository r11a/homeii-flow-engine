"""Normalize paired playback clocks from MA player and current-media snapshots."""
from datetime import UTC, datetime
import math


def playback_position_pair(raw, *, queue=None):
    candidates = []
    current_media = raw.get("current_media") or raw.get("media") or {}
    sources = [raw, current_media]
    if isinstance(queue, dict) and queue.get("active") is True:
        item = queue.get("current_item") or {}
        media_item = item.get("media_item") or {}
        player_item_id, queue_item_id = current_media.get("queue_item_id"), item.get("queue_item_id")
        player_uri, queue_uri = current_media.get("uri"), media_item.get("uri") or item.get("uri")
        same_item = (
            player_item_id == queue_item_id if player_item_id and queue_item_id
            else bool(player_uri and queue_uri and player_uri == queue_uri)
        )
        if same_item:
            sources.append(queue)
    for source in sources:
        position = source.get("elapsed_time", source.get("media_position"))
        try:
            position = float(position)
        except (ValueError, TypeError):
            continue
        if not math.isfinite(position):
            continue
        stamp = source.get("elapsed_time_last_updated", source.get("media_position_updated_at"))
        updated = 0.0
        try:
            updated = float(stamp)
            if updated > 1e12:
                updated /= 1000
            if not math.isfinite(updated) or updated < 0:
                updated = 0.0
        except (ValueError, TypeError):
            try:
                parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                updated = parsed.replace(tzinfo=parsed.tzinfo or UTC).timestamp()
            except (ValueError, TypeError):
                pass
        if source is queue:
            # A player's clock can restart at zero for a seek/flow stream; MA's
            # active queue clock already includes the media offset. Keep its
            # timestamp paired with it, even when the raw player is newer.
            if updated:
                return max(0.0, position), datetime.fromtimestamp(updated, tz=UTC).isoformat()
            continue
        candidates.append((max(0.0, position), updated))
    position, updated = max(candidates, key=lambda pair: pair[1], default=(0.0, 0.0))
    return position, datetime.fromtimestamp(updated, tz=UTC).isoformat() if updated else None
