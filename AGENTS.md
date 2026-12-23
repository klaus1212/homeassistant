# Home Assistant (`ds218play`) — Agent Guidelines

Read [SETUP.md](./SETUP.md) for current hardware, entities, dashboards, and automation architecture.

## Environment & Tooling
- **Host:** Synology DS218play (1 GB RAM, ARM). System `/bin/python3` is **Python 3.8** (no `zoneinfo`, no extra pip packages). Write HA scripts in pure Python 3.8 stdlib (use `from __future__ import annotations`, manual DK CET/CEST DST helper, no `Z`-suffix `fromisoformat`).
- **Windows workspace:** SMB mount `H:\` → `H:\config\`. Local sandbox has Node.js (`v24.16.0` with built-in `node:sqlite`), no runnable `python.exe`.
- **PowerShell 5.1:** Chain commands with `;` (not `&&`). Put non-trivial Node scripts in `.mjs` files instead of inline `node -e` (avoids PowerShell quote/backtick escaping bugs).
- **Secrets:** Never write real API keys, passwords, IPs, serials, or VINs into docs, commits, or replies — use `!secret ...` placeholders.

## Safety & Permissions
- **Never** edit `.storage/lovelace.lovelace`, `.storage/lovelace_resources`, or `home-assistant_v2.db` while Home Assistant is running. Always ask the user to stop HA (`sudo /usr/syno/bin/synopkg stop homeassistant`) first, and save a timestamped backup in `H:\config\backups\` before modifying.
- When running Python scripts manually on DS218play that write to `www/`, execute as the HA user so ownership stays intact:
  `sudo -u $(stat -c '%U' /volume1/@appdata/homeassistant/config/www) /bin/python3 /volume1/@appdata/homeassistant/config/tools/<script>.py`
- Keep `input_boolean.battery_optimizer_live_control` changes conservative: always dry-run and present battery optimization changes before enabling live Modbus control.
- Do **not** suggest storing plaintext `sudo` passwords or broad passwordless `sudo`.

## Performance (DS218play)
- Avoid multi-year `statistics-graph` cards — they stall the HA event loop for 1–2 minutes.
- Serve history, battery health, and 48h plan charts from compact JSON files in `H:\config\www\` (`/local/*.json`), fetched with a short client-side cache (`window.__elHist`, `window.__batHealth`, `window.__batPlan`).
- Update JSON files incrementally from `locked_through` (nightly at `03:15`) instead of rescanning the full SQLite table.

## Hardware, Integration & Entity Gotchas
- **SMA EV Charger meter is `Wh`, not `kWh`:** `sensor.smaev_3023614148_charging_station_meter_reading` reports `Wh`. Always divide by `1000.0` before cost/kWh calculations or learning subtraction.
- **BMW iX3 (NA5) energy sensor quirk:** `sensor.vaerksted_ix3_50_xdrive_battery_hv_energy_content` reports max pack capacity (`~109 kWh`), not remaining energy. Compute needed energy from `battery_ev_state_of_charge × battery_hv_max_size`.
- **SMA Modbus register `40723` (`Backup Reserve SOC`) is READ-ONLY in automations:** Cyclical writes to `40723` wear out inverter flash memory. Only write cyclically to volatile external control registers (`40151`/`40149`).
- **Energi Data Service Export Jinja bug:** Always keep a space after `{{`: **`{{ -0.0354|float}}`**. Writing `{{-0.0354` triggers Jinja left-whitespace stripping and *adds* `+0.0354` instead of subtracting.
- **HA entity ID slugification:** `template` sensors and `utility_meter` entities derive `entity_id` from **`name:`** (not the YAML key), stripping punctuation/units and folding `æ/ø/å` → `ae/o/a` (e.g. `Elbil Total Energi` → `sensor.elbil_total_energi`, `Elbil Omkostning Måned` → `sensor.elbil_omkostning_maned`). Verify against `core.entity_registry` when in doubt.
- **Ennox Power CSV intervals vary:** Feb–Apr 2026 exports are 15-min rows while May–Nov 2026 are 5-min rows. Always compute `dtH` from consecutive timestamps instead of hardcoding `5/60`.
- **No `card-mod` installed:** Use native Lovelace `type: conditional` rows inside `entities` cards instead of CSS dimming.
- **HA `shell_command` JSON quoting:** Explicitly convert `entry.hour` to `string` in Jinja before `to_json` (some integrations emit `datetime` objects).

## Project Conventions
- Keep all dashboard UI text in **Danish** (exact card titles: `Købs/ Salgspriser`, `Batteri`, `Opladning/ Afladning`, `Ladeplan`, `Dagens Nøgletal`).
- Maintain 3-column desktop layouts on `Hjem`, `Batteri`, and `Elbil`.
- Preserve the user's custom card ordering on `Hjem` when editing `.storage/lovelace.lovelace`.
- Update `H:\config\SETUP.md` when adding or changing integrations, sensors, automations, or dashboard structure.
