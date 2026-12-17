"""Persistent listening presets composed from existing Engine operations.

No speculative rollback/retry of playback: MA may already have accepted a command.
"""
from __future__ import annotations
import asyncio
import copy
import uuid


def _scene_store(runtime, profile, kind=None, *, create=False):
    if kind == "speaker_group":
        return runtime._storage.setdefault("speaker_groups", {}) if create else runtime._storage.get("speaker_groups", {})
    if create:
        return runtime._storage.setdefault("listening_scenes", {}).setdefault(profile, {})
    return runtime._storage.get("listening_scenes", {}).get(profile, {})


def list_scenes(runtime, profile="default", *, kind=None):
    return copy.deepcopy(list(_scene_store(runtime, profile, kind).values()))


def _incompatible_speakers(runtime, owner, members):
    owner_player = runtime._player_snapshot_for_entity(owner) or {}
    attrs = owner_player.get("attributes") or {}
    compatible = attrs.get("can_group_with")
    if not isinstance(compatible, (list, tuple, set)):
        return list(members)
    allowed_ids = set(compatible)
    return [member for member in members if member not in allowed_ids
            and runtime._resolve_ma_player_id(member) not in allowed_ids]


async def _run_speaker_group(runtime, item, *, can_remove_speakers):
    targets = [item["player"], *item["members"]]
    available = [member for member in targets if runtime._player_readiness(member).get("ready")]
    if not available:
        raise ValueError("None of the saved speakers are available")
    missing = [member for member in targets if member not in available]
    # Preserve the saved lead when available. If it is missing, pick the available
    # speaker that can host the biggest compatible subset of the preset.
    options = available[:1] if item["player"] in available else available
    plans = [(candidate, _incompatible_speakers(runtime, candidate, [p for p in available if p != candidate]))
             for candidate in options]
    owner, incompatible = min(plans, key=lambda plan: len(plan[1]))
    members = [member for member in available if member != owner and member not in incompatible]
    owner_player = runtime._player_snapshot_for_entity(owner) or {}
    current = (owner_player.get("attributes") or {}).get("group_members") or []
    wanted_ids = {runtime._resolve_ma_player_id(member) for member in [owner, *members]}
    removed = [member for member in current if runtime._resolve_ma_player_id(member) not in wanted_ids]
    if members:
        if removed and not can_remove_speakers:
            raise ValueError("An administrator must disconnect the extra speakers before recalling this group")
        command = {"owner": owner, "members": members}
        if removed:
            command["remove_members"] = removed
        await runtime.async_apply_group(command)
    result = {"ok": True, "owner": owner, "members": members, "missing": missing, "incompatible": incompatible}
    # Never adjust an unrelated player if a saved group could not be formed.
    if members and item.get("levels"):
        failed = []
        for entity in [owner, *members]:
            level = item["levels"].get(entity)
            if isinstance(level, bool) or not isinstance(level, (int, float)) or not 0 <= level <= 1:
                failed.append(entity)
                continue
            try:
                # Use the normal route, including active per-player limits.
                await runtime.async_player_command({"player": entity, "command": "volume", "volume_level": level})
            except Exception:
                failed.append(entity)
        result["volume_failed"] = failed
    return result


async def save_scene(runtime, payload):
    profile = str(payload.get("profile_id") or "default")
    name = str(payload.get("name") or "").strip()
    player = str(payload.get("player") or "").strip()
    media = str(payload.get("media_id") or "").strip()
    members = payload.get("members", [])
    lights = payload.get("lights", [])
    kind = payload.get("kind")
    is_group = kind == "speaker_group"
    if not name or len(name) > 120 or not player:
        raise ValueError("A name and lead player are required")
    if not is_group and (not media or len(media) > 4096 or "://" not in media):
        raise ValueError("A name, player and valid media URI are required")
    if any(ord(c) < 32 for c in media):
        raise ValueError("Invalid media URI")
    if not isinstance(members, list) or len(members) > 32 or any(not isinstance(v,str) or not v.strip() for v in members):
        raise ValueError("Choose up to 32 group members")
    if not isinstance(lights, list) or len(lights) > 32 or any(not isinstance(v,str) or not v.startswith("light.") for v in lights):
        raise ValueError("Invalid light entities")
    volume = payload.get("volume")
    if volume is not None and (isinstance(volume,bool) or not isinstance(volume,(int,float)) or not 0 <= volume <= 100):
        raise ValueError("Volume must be between 0 and 100")
    unique_members = list(dict.fromkeys(v.strip() for v in members if v.strip() != player))
    if is_group:
        if not unique_members:
            raise ValueError("Choose at least two speakers")
        invalid = _incompatible_speakers(runtime, player, unique_members)
        if invalid:
            raise ValueError(f"Cannot sync with the lead speaker: {', '.join(invalid)}")
    store = _scene_store(runtime, profile, kind, create=True)
    key = str(payload.get("scene_id") or uuid.uuid4().hex)
    if payload.get("scene_id") and key not in store:
        raise ValueError("Scene no longer exists")
    if key not in store and len(store) >= 100:
        raise ValueError("A profile can contain up to 100 scenes")
    item = {"id": key, "name": name, "player": player, "members": unique_members, "lights": []}
    if not is_group:
        item.update(media_id=media, lights=list(dict.fromkeys(lights)), volume=volume, profile_id=profile)
    if is_group and payload.get("save_levels") is True:
        levels = {}
        for entity in [player, *unique_members]:
            attrs = (runtime._player_snapshot_for_entity(entity) or {}).get("attributes") or {}
            level = attrs.get("volume_level")
            if isinstance(level, bool) or not isinstance(level, (int, float)) or not 0 <= level <= 1:
                raise ValueError("Every speaker must report a current volume to save levels")
            levels[entity] = level
        item["levels"] = levels
    previous = store.get(key)
    store[key] = item
    try: await runtime.async_save()
    except Exception:
        if previous is None: store.pop(key,None)
        else: store[key] = previous
        raise
    return copy.deepcopy(item)


async def delete_scene(runtime,payload):
    store = _scene_store(runtime, str(payload.get("profile_id") or "default"), payload.get("kind"))
    key=payload.get("scene_id")
    previous=store.pop(key,None)
    if previous is None: return {"deleted":False}
    try: await runtime.async_save()
    except Exception:
        store[key]=previous
        raise
    return {"deleted":True}


async def run_scene(runtime, payload, *, can_remove_speakers=True):
    profile=str(payload.get("profile_id") or "default")
    kind = payload.get("kind")
    item = copy.deepcopy(_scene_store(runtime, profile, kind).get(payload.get("scene_id")))
    if not item: raise ValueError("Choose an existing listening scene")
    if kind == "speaker_group":
        return await _run_speaker_group(runtime, item, can_remove_speakers=can_remove_speakers)
    for player in [item["player"],*item["members"]]:
        if not runtime._player_readiness(player).get("ready"):
            raise ValueError(f"Scene player is unavailable: {player}")
    # A shared member must not be claimed by two scenes with different leaders.
    locks=getattr(runtime,"_scene_locks",None)
    if locks is None: locks={};runtime._scene_locks=locks
    player=item["player"]
    target_locks=[locks.setdefault(target,asyncio.Lock()) for target in sorted({player,*item["members"]})]
    if any(lock.locked() for lock in target_locks): raise ValueError("A scene is already starting on one of these players")
    for lock in target_locks: await lock.acquire()
    try:
        completed=[];step="playback"

        async def configure_player():
            nonlocal step
            step="group"
            if item["members"]:
                await runtime.async_apply_group({"owner":player,"members":item["members"]})
                completed.append(step)
            step="volume"
            if item["volume"] is not None:
                for target in [player,*item["members"]]:
                    await runtime.async_player_command({"player":target,"command":"volume","volume_level":item["volume"]/100})
                completed.append(step)
            step="playback"

        try:
            response=await runtime.async_play_media(
                {"player":player,"media_id":item["media_id"],"enqueue":"replace","profile_id":profile},
                configure_player=configure_player,
            )
            if isinstance(response,dict) and response.get("ok") is False:
                raise ValueError("Music Assistant did not accept playback")
            completed.append(step)
            step="lighting"
            if item["lights"]:
                await runtime.artwork_lighting.configure({"player":player,"lights":item["lights"],"enabled":True}, scene=True)
                completed.append(step)
            else:
                runtime.artwork_lighting.release_scene(player)
            result={"ok":True,"scene_id":item["id"],"completed":completed}
        except Exception as err:
            result={"ok":False,"scene_id":item["id"],"completed":completed,"failed_step":step,"error":str(err)}
            if getattr(err, "code", None):
                result["code"]=err.code
            if getattr(err, "lighting_player", None):
                result["lighting_player"]=err.lighting_player
        try:
            await runtime.async_record_activity("scene_started" if result["ok"] else "scene_failed",item["name"],profile_id=profile,data=result)
        except Exception:
            result["warning"]="The scene result could not be saved to activity history"
        return result
    finally:
        for lock in target_locks: lock.release()
