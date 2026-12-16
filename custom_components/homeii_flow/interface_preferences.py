"""Profile-scoped display preferences shared by card and HA actions."""
from __future__ import annotations
import asyncio
import copy
import re
from .const import DEFAULT_PROFILE_ID


def read_preferences(runtime, profile_id=None):
    profile = str(profile_id or DEFAULT_PROFILE_ID)
    return copy.deepcopy(runtime._storage.get("interface_preferences", {}).get(profile, {}))


def validate_preferences(payload, current):
    result = dict(current)
    if "night_mode" in payload:
        if payload["night_mode"] not in {"off", "on", "auto"}:
            raise ValueError("Invalid night mode")
        result["night_mode"] = payload["night_mode"]
    for key in ("night_start", "night_end"):
        if key in payload:
            if not isinstance(payload[key], str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", payload[key]):
                raise ValueError("Invalid night time")
            result[key] = payload[key]
    if "night_days" in payload:
        days = payload["night_days"]
        if not isinstance(days, list) or any(type(day) is not int or not 0 <= day <= 6 for day in days):
            raise ValueError("Invalid night days")
        result["night_days"] = list(dict.fromkeys(days))
    return result


async def save_preferences(runtime, payload):
    profile = str(payload.get("profile_id") or DEFAULT_PROFILE_ID)
    current = read_preferences(runtime, profile)
    result = validate_preferences(payload, current)
    store = runtime._storage.setdefault("interface_preferences", {})
    store[profile] = result
    try:
        await runtime.async_save()
    except Exception:
        if current: store[profile] = current
        else: store.pop(profile, None)
        raise
    return copy.deepcopy(result)


def read_wheel_preferences(runtime, profile_id, user_id):
    store = runtime._storage.get("wheel_preferences", {}).get(str(profile_id or DEFAULT_PROFILE_ID), {})
    return copy.deepcopy({"global": store.get("global", {}), "user": store.get("users", {}).get(user_id, {})})


async def save_wheel_preferences(runtime, payload, user_id, is_admin=False):
    scope = payload.get("scope", "user")
    if scope not in {"user", "global"} or (scope == "global" and not is_admin):
        raise ValueError("Global wheel settings require an administrator")
    context = payload.get("context", "")
    if not isinstance(context, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", context):
        raise ValueError("Invalid wheel context")
    preference = payload.get("preference", {})
    cleaned = {}
    for key in ("order", "hidden"):
        values = preference.get(key, [])
        if not isinstance(values, list) or len(values) > 500 or any(not isinstance(item, str) or len(item) > 256 for item in values):
            raise ValueError("Invalid wheel preferences")
        cleaned[key] = list(dict.fromkeys(values))
    profile = str(payload.get("profile_id") or DEFAULT_PROFILE_ID)
    store = runtime._storage.setdefault("wheel_preferences", {})
    previous = copy.deepcopy(store.get(profile, {}))
    current = copy.deepcopy(previous)
    target = current.setdefault("global", {}) if scope == "global" else current.setdefault("users", {}).setdefault(user_id, {})
    target[context] = cleaned
    store[profile] = current
    try:
        await runtime.async_save()
    except Exception:
        store[profile] = previous
        raise
    return read_wheel_preferences(runtime, profile, user_id)


def _shortcut_bucket(runtime, payload, user_id, create=False):
    profile = str(payload.get("profile_id") or DEFAULT_PROFILE_ID)
    card = str(payload.get("card_id") or "").strip()
    scope = payload.get("scope", "user")
    if not user_id or scope not in ("user", "global") or len(card) > 128:
        raise ValueError("Invalid shortcut scope or card")
    key = "global" if scope == "global" else "user:" + user_id
    if not create:
        return runtime._storage.get("media_shortcuts", {}).get(profile, {}).get(card, {}), key
    return runtime._storage.setdefault("media_shortcuts", {}).setdefault(profile, {}).setdefault(card, {}), key


def read_shortcuts(runtime, payload, user_id):
    bucket, key = _shortcut_bucket(runtime, payload, user_id)
    return copy.deepcopy(bucket.get(key, {"radio": [], "picks": [], "revision": 0}))


async def save_shortcuts(runtime, payload, user_id, is_admin=False):
    if payload.get("scope") == "global" and not is_admin:
        raise ValueError("Shared shortcuts require an administrator")
    kind, items = payload["kind"], payload["items"]
    if kind not in ("radio", "picks") or not isinstance(items, list) or len(items) > 5:
        raise ValueError("Invalid shortcut list")
    clean, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid shortcut")
        uri, name = item.get("uri"), item.get("name")
        if (not isinstance(uri, str) or len(uri) > 2048 or uri in seen
                or not re.match(r"^[\w.-]+://.+", uri) or uri.partition(":")[0].lower() in ("data","file","javascript","vbscript") or re.search(r"[\x00-\x1f]|[?&](?:authSig|token|access_token|api_key|signature)=|://[^/]*@", uri, re.I)
                or not isinstance(name, str) or not name.strip() or len(name) > 256):
            raise ValueError("Invalid or duplicate shortcut")
        seen.add(uri)
        entry = {"name": name.strip(), "uri": uri}
        if kind == "picks":
            if item.get("media_type") not in ("album", "track", "artist", "playlist", "radio"):
                raise ValueError("Unsupported media type")
            entry["media_type"] = item["media_type"]
            image = item.get("image")
            if isinstance(image, str) and re.fullmatch(r"https://[^@/?#\s]+/[^?#\s]{1,1800}", image):
                entry["image"] = image
        clean.append(entry)
    if not hasattr(runtime, "_shortcut_lock"):
        runtime._shortcut_lock = asyncio.Lock()
    async with runtime._shortcut_lock:
        bucket, key = _shortcut_bucket(runtime, payload, user_id, create=True)
        current = read_shortcuts(runtime, payload, user_id)
        if payload["revision"] != current["revision"]:
            raise ValueError("Shortcuts changed on another device. Refresh and retry.")
        previous = bucket.get(key)
        bucket[key] = {**current, kind: clean, "revision": current["revision"] + 1}
        try:
            await runtime.async_save()
        except BaseException:
            if previous is None:
                bucket.pop(key, None)
            else:
                bucket[key] = previous
            raise
        return read_shortcuts(runtime, payload, user_id)
