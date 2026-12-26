**More reliable track artwork on live radio.** Engine 1.5.1 can retrieve Cover Art Archive images that move to an Internet Archive mirror. It works with Music Flow 6.5.1 and 6.5.2, with no configuration migration.

## Radio artwork

Some radio tracks had a valid cover URL but returned a 404 from the Flow proxy because the download redirected to a mirror. The Engine now follows up to two HTTPS redirects for eligible Cover Art Archive downloads, checking the mirror domain and filename at each step. The request keeps a single time limit and uses the public image client without Music Assistant credentials. Existing image checks and cache limits still apply. [Music Flow #120](https://github.com/r11a/homeii-music-flow/issues/120)

[Music Flow 6.5.2](https://github.com/r11a/homeii-music-flow/releases/tag/v6.5.2) also tries a matching Home Assistant track image when the primary cover is unavailable. Some stations only supply a logo.

## Optional update notifications

The [setup guide](https://github.com/r11a/homeii-flow-engine/blob/v1.5.1/README.md#optional-release-notifications) now includes a Home Assistant automation for both HACS update entities. Substitute the entity IDs from your installation to receive a persistent notification when an update is available. Installation stays manual. [Engine #7](https://github.com/r11a/homeii-flow-engine/issues/7)

## Install

- **HACS** — Update **HOMEii Flow Engine** under Integrations.
- **Manual** — Extract `homeii-flow-engine-1.5.1.zip` and copy the included `custom_components/homeii_flow` folder into `/config/custom_components/`.

Restart Home Assistant after installation. Once the Engine loads, update the Music Flow dashboard card to **6.5.2** and reload the dashboard.

Thanks to everyone who provided station examples, logs and HACS feedback.
