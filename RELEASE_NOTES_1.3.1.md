# HOMEii Flow Engine 1.3.1

Pair with [HOMEii Music Flow 6.3.1](https://github.com/r11a/homeii-music-flow/releases/tag/v6.3.1) for optional Radio and Quick Play sync. This addresses [card issue #115](https://github.com/r11a/homeii-music-flow/issues/115).

## What changes

- Keep up to five pinned stations and five Quick Play items per scope, Engine instance, profile and card ID.
- User lists belong to the signed-in Home Assistant user. Global lists are readable by authenticated users and editable by administrators.
- The Engine validates media types and entries, checks for duplicates and rejects stale revisions. Writes are serialized and a failed save rolls back the change.
- Existing browser shortcuts stay on their device. Nothing is uploaded automatically.

## For dashboards and panel developers

Check for the `media_shortcuts` capability. Use the authenticated Home Assistant WebSocket connection.

1. Send `homeii_flow/shortcuts/get` with `scope` set to `user` or `global`. Supply the same optional `instance_id`, `profile_id` and `card_id` as the card. The result includes `radio`, `picks` and `revision`.
2. Send `homeii_flow/shortcuts/set` with the same identifiers, the latest `revision`, a `kind` of `radio` or `picks` and the complete `items` array for that list. An empty array clears that list. Include `uri` and `name` per item, plus `media_type` for picks. Use stable media URIs and avoid signed URLs.
3. Keep the returned revision. On a conflict, fetch again and reconcile the list before saving.

## Upgrade

Back up Home Assistant. Update the Engine in HACS or extract the attached ZIP and copy the entire `custom_components/homeii_flow` folder into your configuration. Restart Home Assistant, verify the integration loads and update the card to 6.3.1. Refresh the dashboard on each device.

To roll back, return the card to 6.3.0 and the Engine to 1.3.0, then restart Home Assistant and refresh your dashboards.
