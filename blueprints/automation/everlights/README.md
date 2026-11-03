# EverLights v3 — automation blueprints and examples

Config-only helpers for the `everlights_v3` integration. They use the
integration's real entities and actions — no Python changes, no new entities.

## What's here

| File | What it does |
| --- | --- |
| `schedule_zone.yaml` | Blueprint: turn a zone **on at sunset** (optional offset) and **off at a set time** (default 23:00), optionally applying a preset at on-time. |
| `out_of_range_alert.yaml` | Blueprint: alert when a zone's **temperature or supply voltage** leaves a configurable range, with a quiet default action. |
| `../../../examples/holiday_schedules.yaml` | Example automations: per-holiday schedules that apply a preset during a date window on the sunset-on / 23:00-off cadence. |

## Entities and actions these rely on

Discovered from the integration source (`custom_components/everlights_v3/`):

- **Zone light** — `light.*`, one per zone (unique_id `<serial>_light`). Standard
  `light.turn_on` / `light.turn_off` work.
- **Temperature sensor** — `sensor.<zone>_temperature` (device class `temperature`, °C).
- **Supply voltage sensor** — `sensor.<zone>_supply_voltage` (device class `voltage`, V).
- **Action `everlights_v3.play_preset`** — plays a saved/factory preset by its
  **alias or ID** (`data: {preset: "<alias>"}`). Other actions the integration
  exposes: `set_pattern`, `save_preset`, `delete_preset`, `start_playlist`,
  `stop_playlist`, `set_time`.

The blueprints use **entity selectors filtered to `integration: everlights_v3`**,
so you pick the actual entities when you create the automation — nothing is
hard-coded.

> **Presets are not shipped in code.** They live on your bridge (factory presets
> plus any you save) and are referenced by alias — the names shown in the
> EverLights sidebar panel and in each light's effect list. There is no date
> tagging anywhere in the integration, so the holiday examples use an editable
> date→preset mapping (see that file's header).

## Import a blueprint

1. **Settings → Automations & scenes → Blueprints → Import blueprint.**
2. Paste the raw URL of the blueprint file, for example:
   `https://github.com/mcr63/everlightsv3/blob/main/blueprints/automation/everlights/schedule_zone.yaml`
3. Or, for a local copy, drop the `.yaml` file into
   `config/blueprints/automation/everlights/` and it appears in the list after a
   reload.
4. Click the blueprint → **Create automation**, fill the inputs, save.

## schedule_zone.yaml inputs

- **Zone light** — the EverLights zone to control.
- **Preset at on-time** (optional) — preset alias/ID to play at sunset. Leave
  blank to just turn the light on (restores its last pattern).
- **Sunset offset** — `HH:MM:SS`; negative (e.g. `-00:30:00`) means before sunset.
- **Off time** — defaults to `23:00:00`.

## out_of_range_alert.yaml inputs

- **Zone temperature sensor** and **Zone supply-voltage sensor** — pick both.
- **Thresholds** — temperature min/max (default **-20 °C / 70 °C**) and supply
  voltage min/max (default **10.5 V / 14.0 V**, for a 12 V-nominal supply). All
  are inputs; tune to your hardware.
- **Out-of-range duration** — the `for:` hysteresis window (default **5 minutes**)
  so a brief spike does not fire the alert.
- **Alert action** — **defaults to quiet**: a logbook entry plus a persistent
  notification in the UI, **no phone push**. To get a loud alert, set this input
  to something like a `notify.mobile_app_*` call. Inside your action you can use
  `{{ reason }}`, `{{ tripped_entity }}`, `{{ tripped_name }}`, and
  `{{ tripped_value }}`.

Thresholds compare against the sensor's registered units (temperature in °C,
voltage in V). If you changed a sensor's unit, set the thresholds in that unit.

## Holiday examples

`examples/holiday_schedules.yaml` holds plain automations (not a blueprint) —
copy the ones you want into your automations and edit two things per holiday:
the **`preset:` alias** (match your bridge) and the **`entity_id`** (your zone).
Date windows are editable; defaults are listed in that file's header.
