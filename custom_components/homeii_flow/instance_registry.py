"""Resolve an Engine instance without falling back to another MA identity."""
def resolve_runtime(data, instance_id=None):
    requested = str(instance_id or "").strip()
    primary = data.get("runtime")
    owner = getattr(primary, "_storage", {}).get("legacy_owner_entry_id")
    primary = data.get("instance_runtimes", {}).get(owner, primary)
    if not requested:
        if primary is not None and getattr(primary, "entries", True): return primary
        return next((runtime for runtime in data.get("instance_runtimes", {}).values() if runtime.entries), primary)
    runtimes = list(data.get("instance_runtimes", {}).values())
    if primary is not None and primary not in runtimes:
        runtimes.append(primary)
    for runtime in runtimes:
        if any(entry.instance_id == requested for entry in runtime.entries):
            return runtime
    raise ValueError("The requested HOMEii Engine instance is not loaded")


class FamilyAccessDenied(PermissionError):
    """No usable binding for this authenticated request."""

    code = "unauthorized"


def resolve_session(hass, user, payload):
    """Bind an HA principal to a loaded entry, including during reloads.

    Read configured entries (including disabled ones) on each call. A missing
    runtime must never silently revert a restricted user to the primary token.
    The caller owns payload. Resolve the profile before passing it to storage.
    """
    data = hass.data["homeii_flow"]
    configured = hass.config_entries.async_entries("homeii_flow")
    bindings = [entry for entry in configured if entry.options.get("family_user_id")]
    requested = str(payload.get("instance_id") or "").strip()
    if not bindings:
        return resolve_runtime(data, requested)
    if not user or not user.is_active or user.system_generated:
        raise FamilyAccessDenied("A signed-in Home Assistant user is required.")
    matches = [entry for entry in bindings if entry.options["family_user_id"] == user.id]
    if user.is_admin and (requested or not matches):
        return resolve_runtime(data, requested)
    if len(matches) != 1:
        raise FamilyAccessDenied("Ask an administrator to assign one HOMEii connection to your account.")
    entry = matches[0]
    runtime = data.get("instance_runtimes", {}).get(entry.entry_id)
    scope = entry.options.get("family_scope")
    if not scope or getattr(runtime, "family_scope", None) != scope or not runtime.entries:
        raise FamilyAccessDenied("Your assigned HOMEii connection is not available.")
    identity = runtime.entries[0]
    profile = str(payload.get("profile_id") or "").strip()
    if (requested and requested != identity.instance_id) or (profile and profile != identity.profile_id and not user.is_admin):
        raise FamilyAccessDenied("This HOMEii connection or profile is not assigned to your account.")
    if not user.is_admin and runtime._music_assistant_client.family_role != "user":
        raise FamilyAccessDenied("Your Music Assistant member connection is not ready.")
    payload["instance_id"] = identity.instance_id
    payload["profile_id"] = profile or identity.profile_id
    return runtime


async def resolve_service_session(hass, context, payload):
    """Unattended HA automations retain explicit targeting. Authorize user calls."""
    if not context.user_id:
        return resolve_runtime(hass.data["homeii_flow"], payload.get("instance_id"))
    user = await hass.auth.async_get_user(context.user_id)
    # Some HA service schemas insert "default" even if the caller omitted it.
    if user and not user.is_admin and payload.get("profile_id") == "default":
        payload.pop("profile_id")
    return resolve_session(hass, user, payload)


async def check_entity_session(entity):
    """Also authorize HA entity writes that would operate another entry."""
    context = entity._context
    if context and context.user_id:
        runtime = entity._runtime
        if not runtime.entries:
            raise FamilyAccessDenied("This HOMEii connection is not loaded.")
        payload = {"instance_id": runtime.entries[0].instance_id}
        if await resolve_service_session(runtime.hass, context, payload) is not runtime:
            raise FamilyAccessDenied("This HOMEii connection is not assigned to your account.")
