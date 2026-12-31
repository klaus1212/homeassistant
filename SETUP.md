# Home Assistant Setup

Encryptionkey: !secret ha_encryption_key

## System Info
- **Device:** Synology DS218play (1 GB RAM, ARM, system `/bin/python3` is Python 3.8 without `zoneinfo`)
- **HA Version:** 2026.12.2 (SynoCommunity package `2026.12.2-28`, Core install method)
- **IP:** !secret syn_ds218play_ip:8123
- **SSH:** `ssh -p 49153 ehman@!secret syn_ds218play_ip` (or `ssh ehman@ds218play` on LAN)
- **Control (sudoers `/etc/sudoers.d/ha-control`):** `ehman` has `NOPASSWD` for `/usr/syno/bin/synopkg {stop,start,restart} homeassistant` *(Note: Windows `id_ed25519` key is installed in `~/.ssh/authorized_keys`, though Synology DSM's `sshd` currently rejects non-interactive remote commands with `Permission denied, please try again.`)*
- **Recorder Tuning (`configuration.yaml`):** `purge_keep_days: 7`, `commit_interval: 30` (reduces HDD I/O & RAM pressure on DS218play; long-term `statistics` table unaffected). Repacked `2026-12-30` (`459.2 MB → 348.3 MB`, `-111 MB`).
- **Slim `default_config:` & Logger (`configuration.yaml`, `2026-12-30`):** Replaced `default_config:` with only `cloud`, `energy`, `history`, `logbook`, `mobile_app`, `my`, `sun`, `webhook`, `homeassistant_alerts` + `logger: default: warning` (drops `go2rtc`, `stream`, `ffmpeg`, `web_rtc`, `assist`/`voice`/`llm`, `bluetooth`, `usb`, `media_source`, `ssdp`/`dhcp`/`zeroconf`). **`cloud:` MUST stay** because Miele uses *Home Assistant Link* (`auth_implementation: cloud`). Measured DS218play improvement: `load` **`3.26 → 0.22`**, `IO` **`3.12 → 0.14`**, available RAM **`94 → 127 MB`**, swap **`846 → 614 MB`**, HA `RSS` **`218 → 175 MB`** (`VSZ 2,394 → 1,944 MB`).
- **Mount Task (`Mount HomeAss Config`):** DSM Task Scheduler `Boot-up` task as **`root`** (`mount --bind /volume1/@appdata/homeassistant /volume1/homeassistant`) — keep as `root` (non-root cannot mount). Updated `2026-12-30` with wait loop for `/volume1/@appdata/homeassistant` so boot timing doesn't drop `H:\`.
- **Hyper Backup Task Scheduler:** `Stop_Home_Assistant_For_Backup` (`10:25`) → USB backup (`10:30`) → `Start_Home_Assistant_After_Backup` (`10:34`) waits on `^(img_backup|img_worker|synobackup)$` + `sleep 60` before starting HA
- **Remote Access (Tailscale):** Installed via Synology Package Center on `ds218play` + Tailscale app on iPhone 15 & PC (zero open router ports, WireGuard encryption). HA URL: `http://ds218play.tail849971.ts.net:8123` (or `http://100.108.148.121:8123`) — set as *Ekstern URL* in the iOS Home Assistant app. *(Remember: **Disable key expiry** on `ds218play` in Tailscale Admin, **VPN On Demand** for Cellular on iPhone, and 2FA on Google/HA. Old `NordVPN IKE` On-Demand profile removed from iPhone so Tailscale could register its VPN profile. Browser "Not secure" warning on HTTP/self-signed DSM cert is normal inside the encrypted Tailscale tunnel.)*

## Inverter, Battery, EV & EV Charger
- **Latitude, Longitude:** 54.91838390036865, 9.886179598483615
- **Energy Meter:** SMA Home Manager 2.0
  - **IP:** !secret sma_home_manager2_ip
  - **Main Fuse Limit:** 25 A (~16 kW total: `EV + house battery + house load <= 16 kW`)
- **Inverter:** SMA hybrid inverter STP8.0-3SE-40
  - **Serial / Model / Firmware:** !secret sma_inverter_serial / !secret sma_inverter_model / !secret sma_inverter_firmware
  - **IP:** !secret sma_inverter_ip
  - **Nominal PV power:** 12 kWp
- **Home Battery:** BYD Battery-Box Premium HVS **12.80 kWh** (`5 × 2.56 kWh`)
  - **Purchase History (raw battery cost, excl. inverter/installation):**
    - `2022-10-27`: `3 × 2.56 = 7.68 kWh` — **`€6,734.61`**
    - `2025-02-15`: `+2 × 2.56 = +5.12 kWh` — **`€2,364.26`**
    - **Total:** **`€9,098.87`** (`~67,878 DKK` at `7.46 DKK/EUR`)
  - **Warranty Throughput:** `38.53 MWh` (`≈ 3,010 full cycles` at 12.8 kWh; `176.2 øre/kWh`)
  - **Expected Cycles (default):** `4,500 full cycles` (`117.8 øre/kWh`)
  - **Min SOC (Backup reserve):** `25%` (read dynamically from SMA Modbus register **`40723`**, *read-only*)
  - **Max SOC:** `100%`
  - **Max charge/discharge capacity:** `10600 W` (grid charge slider `1–10 kW`, STP8.0-3SE-40 practical ~`8 kW`)
  - **Live SOH:** `sensor.sn_3012375391_battery_capacity_total` (`93%`, ~`11.90 kWh` effective DC as of Dec 2026)
- **EV Charger:** SMA EV Charger EVC22-3AC-20
  - **IP:** !secret sma_ev_charger_ip
  - **Max charge power:** 11 kW / 22 kW (3-phase)
  - **IMPORTANT unit quirk:** `sensor.smaev_3023614148_charging_station_meter_reading` is in **`Wh`** (must divide by `1000.0` for `kWh`).
- **HACS-safe UI mode label:** `input_select.ev_charging_mode` syncs bidirectionally with `select.smaev_3023614148_operating_mode_of_charge_session` so `optimized_charging` displays as **`"Charging with PV surplus"`** without modifying `custom_components/smaev/`.
- **EV:** BMW iX3 50 xDrive (NA5)
  - **Integration:** `kvanbiesen/bmw-cardata-ha` **v5.4.2** (BMW CarData API + Streaming)
  - **Capacity quirk:** `sensor.vaerksted_ix3_50_xdrive_battery_hv_energy_content` reports max pack size (`~109 kWh`), NOT remaining energy — always calculate energy from `battery_ev_state_of_charge × battery_hv_max_size` (`108.96 kWh`).
- **SMA Modbus TCP (`hub: sma_inverter`, `slave: 3`, port `502`):**
  - `30845` (`input`, `uint32`, `%`): `SMA Modbus Battery SOC`
  - `40723` (`holding`, `uint32`, `%`, **READ-ONLY**): `SMA Backup Reserve SOC` *(never write cyclically — wears flash memory)*
  - `40151` (`holding`, `uint32`): External control (`802` = active, `803` = release to SMA EMS)
  - `40149` (`holding`, `int32`, W): Target power (negative = force charge, `0` = hold/lock, positive = discharge)

## Dishwasher (Miele G7465)
- **Integration:** Native `miele` integration (`device_id: 2bca3d9b3f2d699b9414e64d4970d61a`, UI name `Opvasker`, entity IDs `*_kokken_dishwasher*`)
- **Detergent:** Uses dishwashing tabs (PowerDisk hidden from `Opvask` dashboard tab; does not affect energy calculations)
- **Prerequisite:** `button.dishwasher_start` is disabled by integration by default — **manually enabled** in HA UI. **Mobile start** must be **On** and door closed on the machine.
- **Supported Programs (`miele.get_programs`):** `Intensive: 1`, `Maintenance programme: 2`, `ECO: 3`, `Auto: 7`, `SolarSave: 9`, `Gentle: 10`, `ExtraQuiet: 11`, `Hygiene: 12`, `QuickPowerWash: 13`, `PowerWash: 44`
- **API Quirks (verified `2026-12-30`):**
  - `miele` 3rd-party Cloud API only exposes per-cycle `ecoFeedback` (not the historical Statistics tab in the Miele app) — HA logs each finished cycle locally instead.
  - `switch.kokken_dishwasher_power` (`turn_on`) can time out (`Failed to set state`) while the dishwasher wakes up; `script.opvask_start_selected_program` uses `continue_on_error: true` + `12 s` delay before calling `miele.set_program`.
  - Official `miele.set_program` schema takes both `device_id` and `program_id` under `data:`.

## Washing Machine (AEG L8FQS968E)
- **Integration:** Native `electrolux` integration (UI name `Vaskemaskine AEG`, area `Bryggers`, entity IDs `*_bryggers_vaskemaskine_aeg_*`)
- **Controls:** Native `button.*_appliance_{start,pause,resume,stop}` (enabled by default) + native `select.*_{program,temperature,spin_speed}`
- **Raw state strings (verified in DB):** `appliance_state` is lowercase (`running`, `ready_to_start`, `idle`, etc.), `remote_control` is `'enabled'`, `door_state` `'off'` = Lukket, `temperature` is `'30_celsius'` etc.
- **Optional disabled entities:** `sensor.vaskemaskine_aeg_{time_left,start_at,end_at}` (`time_left` unit `'h'`; disabled by integration by default — enable in HA UI for live remaining/finish times).
- **No energy meter via API:** Uses temperature-based estimate (`≤20°C: 0.25`, `30°C: 0.45`, `40°C: 0.75`, `50°C: 0.95`, `60°C: 1.15`, `90/95°C: 1.90 kWh`) for `battery_planner.py`.

## Energy Provider & Pricing
- **Provider:** Norlys (DK1 — `West of the great belt`)
- **Net Operator:** N1 (`N1 A/S - 131`, GLN `5790001089030`, type `CD` / `D03`)
- **Integration:** Energi Data Service (`MTrab/energidataservice v1.6.24`)
- **Resolution:** **15-minute** (`resolution: false` on both UI config entries)
- **Unit:** `øre/kWh`

### Energi Data Service Entries
- **Import (`sensor.vaerksted_energi_data_service`):**
  - DK1, VAT **on** (25%), `øre/kWh`, 15-min, automatic tariffs **on** (`N1` + `Elafgift` + `Systemtarif` + `Transmissions nettarif`)
  - Additional cost template: `{{0.0927|float}}` (Norlys Tillæg in DKK/kWh excl. VAT)
  - Bonus CO₂ sensor: `sensor.vaerksted_energi_data_service_co2` (`g/kWh`)
- **Export (`sensor.energi_data_service_export`):**
  - DK1, VAT **off**, `øre/kWh`, 15-min, automatic tariffs **off**
  - Additional cost template: **`{{ -0.0354|float}}`** *(note space after `{{` — `{{-0.0354` triggers Jinja whitespace strip and adds `+0.0354` instead of subtracting!)*

### Manual Tariff Reference (øre/kWh, excl. VAT)
- **Import:** Norlys Tillæg `9.27` *(Energinet, Elafgift & N1 grid fee fetched automatically from DatahubPricelist)*
- **Export:** Energinet Indfødningstarif `0.5` + Balancetarif `0.65` + Netselskab Indfødningstarif `1.39` + Vindstød Balancetarif `1` = **`3.54`**

## File Paths
- **Config:** `/volume1/@appdata/homeassistant/config/configuration.yaml` (`H:\config\configuration.yaml`)
- **Automations / Scripts:** `H:\config\automations.yaml`, `H:\config\scripts.yaml`
- **Log:** `/volume1/@appdata/homeassistant/homeassistant.log` (`H:\homeassistant.log`)
- **Backups:** `/volume1/@appdata/homeassistant/config/backups/` (`H:\config\backups\`)
- **Database:** `H:\config\home-assistant_v2.db` (backfilled `2023-04-13 → 2026-12-22` from Eloverblik + EDS + Ennox; Dec 1–22 `egenforbrug` & `egenforbrug_besparelse` backfilled from Ennox 15-min CSVs: `+118.35 kWh` / `+411.52 kr.`; Nov+Dec 2026 EV `grid/sol` split seeded in `core.restore_state` and `el_historik_daily.json`)
- **Dashboard:** `H:\config\.storage\lovelace.lovelace` + `lovelace_resources` *(only edit while HA is stopped; always back up first)*
- **Git Repo:** https://github.com/klaus1212/homeassistant.git (`H:\config\`)
- **Shared Folder:** `\\ds218play\homeassistant` (mapped as `H:\`)

## DS218play-Friendly Tools & Data Files (Pure Python 3.8 Stdlib)
To avoid freezing the DS218play on multi-year SQLite queries, all history, battery health, and 48h planning charts read compact JSON files in `H:\config\www\` (`/local/...`):
- **`tools/update_el_historik.py`** → `www/el_historik_monthly.json` + **`www/el_historik_daily.json`** (compact `[day, imp, exp, self, ev_grid, ev_sol]` arrays for all 45 months; preserves backfilled Nov/Dec 1–29 EV values; runs nightly at `03:15:00`)
- **`tools/update_battery_health.py`** → `www/battery_health.json` (annual + monthly + rolling 12-month raw & marginal regression efficiency, `7.68 → 12.80 kWh` expansion split, per-module throughput, live SMA SOH % log; runs nightly at `03:15:30`)
- **`tools/battery_planner.py`** → `www/battery_plan.json` (single unified optimizer with selectable **`24 timer` / `48 timer`** horizon via `input_select.battery_forecast_horizon`; always emits full `solcast_48h` curve; exports **`avg_dis_ore`** and **`free_ev_kwh`** in `summary` for smart EV battery cover; checks Solcast solar surplus before both dishwasher and washer deadlines and reserves their estimated kWh in `house_kw` when `Smart opvask` / `Smart vask` is on; reads Solcast `solcast_solar/solcast.json`, `data/house_profile.json`, `data/dishwasher_profile.json`, rolling 12m marginal efficiency, live SOH capacity, Modbus backup reserve `40723`, active wear cost, `allow_grid_charge`, and EV reserved slots; runs every 15 min at `:XX:20` + on input changes; `--learn` updates `house_profile.json` nightly subtracting EV `Wh / 1000`; **`--log-dishwasher`** records completed Miele washes; appends 15-min planned-vs-actual snapshots to **`data/battery_eval.jsonl`**)
- **`data/battery_eval.jsonl`** — append-only 15-min planned-vs-actual evaluation log (`~500 KB/month`, deduplicated per slot, wrapped in `try/except`): `mode`, `reason`, `plan_kw`, `soc`, `price_ore`, Solcast `fc_pv_kw` / `fc_load_kw`, live `pv/bat_chg/bat_dis/imp/exp/ev` watts, `wear_ore`, `eta_rt`, `grid_chg_on`, `pred_arb_dkk`, `dw_on`, `ws_on` (started `2026-12-31`)
- **`data/house_profile.json`** — seeded from 2026 Ennox Power CSVs (non-EV weekday/weekend × winter/summer hourly kW curve)
- **`data/dishwasher_profile.json`** — per-program running average kWh (seeded with `Automatic: 1.2 kWh`; normalizes `Auto` ↔ `Automatic`)
- **`data/dishwasher_history.jsonl`** — append-only log (one JSON object per completed wash: `ts`, `program`, `kwh`, `water_l`, `duration_min`, `price_ore`, `energy_forecast_pct`, `water_forecast_pct`) for future statistics
- **`www/battery-timeline-card.js`** (`?v=3`, registered in `lovelace_resources`) — custom 48h `history-graph`-style timeline card reading `/local/battery_plan.json` (**Sol = gul**, **Grid = grøn**, **Aflade = rød**, **Låst = blå**, **Passiv = lys grå**)
- **`www/battery-econ-card.js`** (`?v=1`, registered in `lovelace_resources`) — custom `Batteriøkonomi & slitage` card with inline click-to-expand Danish explanations on every icon/field (and conditional `Manuel slitagepris` slider)
- **`www/help-entities-card.js`** (`?v=4`, registered in `lovelace_resources`) — reusable entities card with native `<ha-state-icon>`, reactive re-render, `max-width: 240px` dropdowns (prevents clipping of `"Charging with PV surplus"`), inline click-to-expand Danish explanations, and `type: ev_battery_status` pill/chip indicator (`● Låst` / `● Tilladt` / `● Manuelt fri` + `Skydækning` & `Spidslast-overskud`)
- **`www/daily-econ-card.js`** (`?v=4`, registered in `lovelace_resources`) — full-width SVG daily economy chart with month selector dropdown (default = current month), MTD accumulating legends (incl. `Elbil omkostning: Xkr(grid)/ Ykr(sol)`), live today overlay from `sensor.dagens_*` / `sensor.elbil_*_i_dag`, click-to-toggle series, round Y-axis steps, and day tooltips

## Active Custom Integrations & Frontend Cards
- **Energi Data Service** (`v1.6.24`) — DK1 15-min Import/Export prices & N1 tariffs
- **Solcast PV Forecast** (`v4.7.0`) — local 30-min cache in `solcast_solar/solcast.json`; site `d64d-3841-9f57-7849` (`12 kW` DC / `8 kW` AC / `25°` tilt / **`Azimuth: 180` (South)** — fixed from `0` = North on `2026-12-28`, restoring accurate winter forecasts)
- **BMW CarData** (`kvanbiesen/bmw-cardata-ha v5.4.2`) — BMW iX3 50 xDrive (NA5)
- **Removed:** `Blueprint Studio` (`v3.0.8`) moved to `backups/blueprint_studio.bak-20261230` on `2026-12-30`
- **Frontend:** `apexcharts-card` (`v3.2.0`), `power-flow-card-plus` (`v0.6.2`), `bmw-cardata-vehicle-card.js` (`v5.4.2`), `battery-timeline-card.js` (`?v=3`), `battery-econ-card.js` (`?v=1`), `help-entities-card.js` (`?v=4`), `daily-econ-card.js` (`?v=4`)

## Key Helpers & Sensors (`configuration.yaml`)
### Price & History Sensors
- `sensor.import_pris_dkk_kwh`, `sensor.eksport_pris_dkk_kwh` (`DKK/kWh`, `measurement`)
- `sensor.import_pris_historik`, `sensor.eksport_pris_historik` (`Øre/kWh`, `measurement`)
- `sensor.dagens_gennemsnitspris_import`, `sensor.dagens_gennemsnitspris_eksport`
- `sensor.elektricitet_manedlig_gennemsnitspris_import`, `sensor.elektricitet_manedlig_gennemsnitspris_eksport`

### Trigger-Based Accumulating Cost/Energy Sensors (`:XX:50`, `round(4)`)
- `sensor.elektricitet_total_import_omkostning` (`DKK`, `state_class: total`)
- `sensor.elektricitet_total_eksport_indtaegt` (`DKK`, `state_class: total`)
- `sensor.elektricitet_total_egenforbrug` (`kWh`, `total_increasing`)
- `sensor.elektricitet_total_egenforbrug_besparelse` (`DKK`, `state_class: total`)
- `sensor.elbil_total_omkostning` (`DKK`, `state_class: total`, **GRID-only** since `2026-12-29`: `min(delta_ev_kwh, delta_grid_kwh) × import_dkk`)
- `sensor.elbil_total_energi` (`kWh`, `total_increasing`, `Wh / 1000`)
- `sensor.elbil_total_energi_grid` (`kWh`, `total_increasing`, house-first `min(delta_ev_kwh, delta_grid_kwh)`)
- `sensor.elbil_total_energi_sol` (`kWh`, `total_increasing`, `max(0, delta_ev_kwh - ev_grid_kwh)`)
- `sensor.elbil_total_sol_vaerdi` (`DKK`, `state_class: total`, `ev_sol_kwh × import_dkk`)

### `utility_meter` Tracking
- **Grid (daily & monthly):** `dagens_{import_forbrug,eksport_maengde,import_omkostning,eksport_indtaegt,egenforbrug,besparelse}`, monthly totals (`elektricitet_total_*_maned` / `..._maaned`)
- **EV (daily, monthly & yearly):** `elbil_{energi,omkostning,energi_grid,energi_sol,sol_vaerdi}_{i_dag,maned,ar}` *(Nov+Dec 2026 seeded: `468.03 kWh / 845.33 DKK` grid, `33.79 kWh / 73.15 DKK` solar)*

### Battery Economics, Health & Optimizer Sensors/Helpers
- **Helpers:** `input_select.battery_forecast_horizon` (`48 timer` / `24 timer`, persists across restarts), `input_select.battery_wear_cost_mode` (`Forventet levetid` / `Garanti` / `Manuel`, default **`Forventet levetid`**), `input_number.battery_cost_eur` (`9098.87`), `input_number.battery_eur_dkk_rate` (`7.46`), `input_number.battery_warranty_cycles` (`3010`), `input_number.battery_expected_cycles` (`4500`), `input_number.battery_manual_cost_ore` (`46 øre`)
- **Calculated / Live:** `sensor.batteri_pris_dkk`, `sensor.batteri_pris_pr_kwh_garanti` (`176.2 øre/kWh`), `sensor.batteri_pris_pr_kwh_forventet` (`117.8 øre/kWh`), `sensor.batteri_aktiv_slitagepris`, `sensor.batteri_backup_reserve_soc` (Modbus `40723`, fallback `25%`), `sensor.batteri_soh_historik` (`state_class: measurement`), `sensor.batteri_cyklusser_total`, `sensor.batteri_virkningsgrad_arlig`, `sensor.batteri_virkningsgrad_rullende`, `sensor.batteri_break_even_forskel` (`%`), `sensor.batteri_forventet_dagsforbrug`
- **JSON Summary (`command_line`):** `sensor.battery_health_summary` (`1800s`), `sensor.battery_plan_status` (`60s`)

### EV Smart Charging Helpers
- `input_boolean.ev_smart_charging_enabled`, `input_boolean.ev_battery_lock_enabled` (persists across restarts; on `Elbil → Smart elbilsladning`)
- `input_datetime.ev_departure_deadline`, `input_number.ev_charge_power_kw`
- `input_number.ev_target_soc` (`10–100%`, default `80%`) ↔ `input_text.ev_target_soc_input` (bidirectional sync automations)
- `sensor.elbil_mangler_energi`, `binary_sensor.ev_smart_charge_window`, `sensor.ev_smart_charge_plan`
- **Smart EV Battery Cover Status:** `sensor.solproduktion_15m_snit` (`statistics`, 15-min mean `pv_power`), `binary_sensor.ev_sky_timeout` (`pv_power < 1000 W` for `10 min`), `binary_sensor.batteri_sky_daekning` (`Charging with PV surplus` + `PV15m >= 1400 W` + no cloud timeout), `binary_sensor.batteri_spidslast_overskud` (`free_ev_kwh > 0.05 kWh`), `binary_sensor.batteri_elbilsdaekning` (`batteri_sky_daekning && batteri_spidslast_overskud`)

### Smart Dishwasher (Miele G7465)
- **Helpers:** `input_boolean.dishwasher_smart_enabled` (persists across restarts; auto-turns `off` on `in_use`), `input_datetime.dishwasher_deadline`, `input_select.dishwasher_program_select` (`Auto` first, all 10 G7465 programs), `input_number.dishwasher_solar_surplus_w` (`500–4000 W`, step `100`)
- **Sensors:**
  - `binary_sensor.opvask_soloverskud` (`delay_on: 5 min`): counts solar surplus **before** battery charging — `max(0, (bat_chg_w - imp_w) + exp_w) >= limit_w` (ignores grid-to-battery forced charging; exposes `surplus_w`, `export_w`, `bat_charge_w`)
  - `binary_sensor.opvask_ladevindue`: cheapest contiguous 15-min block before `dishwasher_deadline` (attributes: `plan_text`, `best_start_iso`)
  - `sensor.opvask_varighed_min`: live `remaining_time` if `> 0`, else fallback duration map (`Auto: 199`, `ECO: 230`, `QuickPowerWash: 58`, etc.)
  - `sensor.opvask_plan`: shows `Venter på sol (ca. HH:MM, backup HH:MM)` if Solcast forecasts `≥ limit_w` surplus for `≥ 30 min` before deadline, else cheapest price window
  - `sensor.opvask_estimeret_forbrug` (`kWh`): reads `summary.dishwasher.est_kwh` from `sensor.battery_plan_status` (zero extra `command_line` overhead)
- **Script:** `script.opvask_start_selected_program` (turns on with `continue_on_error: true` + `12 s` delay if `off`, then calls `miele.set_program`)

### Smart Washing Machine (AEG L8FQS968E)
- **Helpers:** `input_boolean.washer_smart_enabled` (persists across restarts; auto-turns `off` on `running`), `input_datetime.washer_deadline`, `input_number.washer_solar_surplus_w` (`500–4000 W`, step `100`)
- **Sensors:**
  - `binary_sensor.vask_soloverskud` (`delay_on: 5 min`): same solar-before-battery formula as `Opvask` (`max(0, (bat_chg_w - imp_w) + exp_w) >= limit_w`)
  - `binary_sensor.vask_ladevindue`: cheapest contiguous 15-min block before `washer_deadline` (attributes: `plan_text`, `best_start_iso`)
  - `sensor.vask_varighed_min`: live `sensor.vaskemaskine_aeg_time_left` (`× 60` for `'h'`) if enabled & `> 0`, else fallback by program (`cotton: 180`, `eco: 210`, `synth: 130`, etc.)
  - `sensor.vask_estimeret_forbrug` (`kWh`): temperature-based estimate (`≤20°C: 0.25` to `90/95°C: 1.90 kWh`)
  - `sensor.vask_plan`: shows `Venter på sol (ca. HH:MM, backup HH:MM)` if Solcast forecasts `≥ limit_w` surplus for `≥ 30 min` before deadline, else cheapest price window

## Dashboard Layout (Danish, 7 Tabs)
Order: `Hjem | Batteri | Elbil | Opvask | Vaskemaskine | Historie | Sensorer`
1. **`Hjem` (3-col masonry):**
   - Col 1: Weather (`weather.forecast_hjem`, hourly 48h forecast) + weather `history-graph` + **`Solprognose`** (Solcast remaining/tomorrow) + **`Energiflow`** (`power-flow-card-plus` with live Solar, Grid, Battery+SOC, Home, and `BMW iX3`)
   - Col 2: `Dagens Nøgletal` (`Egetforbrug i dag`) + `Ladeplan` (shows duration **and** estimated cost, e.g. `Samlet: Husbatteri 15min/ 0,33kr BMW iX3 0t/ 0,00kr`; reads `sensor.battery_plan_status` + `binary_sensor.ev_smart_charge_window`) + `Hjemmebatteri` (single optimizer controls incl. `Plan-horisont` `48 timer` / `24 timer`)
   - Col 3 (aligned 48h `vertical-stack`): **`Købs/ Salgspriser`** (`Købspris` / `Salgspris`) → **`Batteri`** (`custom:battery-timeline-card`) → **`Opladning/ Afladning`** (SOC % + Solcast 48t kW + actual SMA PV kW via 5-min statistics, live `Faktisk sol (i dag)` Wh in header)
2. **`Historie` (2-col sections):** Full-width **`Daglig økonomi (kr.)`** (`custom:daily-econ-card` with month selector, MTD accumulating legends, live today overlay) above 2×2 monthly charts (`Månedlig økonomi`, `Egetforbrug pr. måned`, `Prishistorik`, `Akkumuleret økonomi`). Consistent colors across all charts: **Import = rød (`#e74c3c`)**, **Eksport = grøn (`#27ae60`)**, **`Egetforbrug` = gul (`#f39c12`)**, **`Elbil omkostning` = blå (`#2980b9`)**.
3. **`Batteri` (3-col sections):** Annual balance (with `15/02/25` expansion marker), efficiency over time (monthly raw + rolling 12m raw + rolling 12m marginal), SOH % & measured usable AC kWh, module history markdown, `custom:battery-econ-card` (`Batteriøkonomi & slitage` with click-to-expand inline explanations on every field)
4. **`Elbil` (3-col sections):** BMW iX3 vehicle image + `Bilstatus`, `Ladeplan` + `Smart elbilsladning` (incl. `Hjemmebatteri til elbil` status chip box showing `● Låst` / `● Tilladt` / `● Manuelt fri` + `Skydækning` & `Spidslast-overskud`), `Elbil forbrug & omkostning` (full daily/monthly/yearly/total grid vs. solar split + solar value) + `Dæktryk` + `Sidste tur & klimatisering`
5. **`Opvask` (2-col sections):** `Smart opvask` (`custom:help-entities-card` with step-by-step 10-sec Danish guide, `Programvalg`, `Færdig senest`, `Planlagt vindue`, `Billigste vindue nu`, `Soloverskud nu`, `Soloverskud-grænse`) + `Kontrol (Miele G7465)` (`Strøm`, `Start valgt program nu`, `Start maskinens program`) | `Opvasker status` (status, program, phase, door, Mobile start, remaining time, finish, `Forventet forbrug`, rinse aid, salt, energy/water forecast; PowerDisk removed)
6. **`Vaskemaskine` (2-col sections):** `Smart vask` (`custom:help-entities-card` with step-by-step 10-sec Danish guide, `Færdig senest`, `Planlagt vindue`, `Billigste vindue nu`, `Soloverskud nu`, `Soloverskud-grænse`) + `Kontrol (AEG L8FQS968E)` (native `Program`, `Temperatur`, `Centrifugering`, `Start/Pause/Genoptag/Stop`) | `Vaskemaskine status` (status, phase, door, remote control, connection, UI lock, live `Resttid`/`Forventet færdig`, `Brugt varighed i plan`, `Forventet forbrug`)
7. **`Sensorer`:** Raw SMA, Solcast & Energi Data Service diagnostic sensors

## Live Automations (`automations.yaml`)
1. **`Solcast: Controlled API Updates`** — every 3 h in daylight + 10 min before sunset.
2. **`EV Charger: Smart Charging Before Deadline`** — activates `boost_charging` during cheapest slots before `ev_departure_deadline` (15-min auto-detected); falls back to `optimized_charging` (PV surplus) outside the window.
3. **`SMA Battery: Optimized Plan & EV Discharge Lock` (`sma_battery_ev_arbiter`)** — single rule driven by `battery_planner.py`, refreshes every 5 min + immediate `fuse_guard` above `15,500 W`:
   - Priority 1: Hold battery at `0 W` whenever EV charger `> 500 W` and **either** (`ev_battery_lock_enabled` is `on` **and** `binary_sensor.batteri_elbilsdaekning` is `off`) **or** battery planned `grid` charge is active (25 A fuse protection).
   - Priority 2: Hold `0 W` on `hold` (save charge for higher-priced peaks) **only while importing from grid (`metering_power_absorbed > 150 W`)** — fixed `2026-12-31` so unexpected real solar surplus (`metering_power_supplied > 150 W` for `15 s` or on refresh) releases Modbus (`803`) and charges the battery from free solar with zero ping-pong.
   - Priority 3: Force-charge on `grid` (when `battery_grid_charge_enabled` is `on`), capped at `min(slider_w, 16000 - (grid_w - bat_chg_w))`.
   - Default: Release Modbus control (`40151 = 803`).
4. **`Batteriplan: Opdater 48t optimeringsplan`** — runs `shell_command.run_battery_planner` every 15 min (`:XX:20`), on startup, and on cost/EV/dishwasher/washer/slider changes.
5. **`El Historik` & `Batterisundhed` nightly jobs** — `03:15:00` (`update_el_historik.py`), `03:15:30` (`update_battery_health.py --soh ...` + `battery_planner.py --learn`).
6. **`Elbil Mål-SOC` bidirectional sync** — keeps `input_number.ev_target_soc` and `input_text.ev_target_soc_input` in sync.
7. **`Smart opvask` automations (no iPhone notifications):**
   - `dishwasher_smart_start`: triggers on solar surplus, cheapest window, dishwasher ready states, and `/5` min backup check. Waits for sun if Solcast forecasts `≥ limit_w` surplus (`≥ 30 min`) before `dishwasher_deadline` (with deadline-backup `now + duration >= deadline`), otherwise uses cheapest contiguous price window. Presses `button.dishwasher_start` if already `waiting_to_start` with a live program, else calls `script.opvask_start_selected_program`.
   - `dishwasher_auto_disarm`: turns `input_boolean.dishwasher_smart_enabled` **off** once `sensor.kokken_dishwasher` enters `in_use` / `running` (prevents empty restarts the next day).
   - `dishwasher_log_completed_run`: waits `30 s` after `program_ended`, then calls `shell_command.log_dishwasher_run` to append to `data/dishwasher_history.jsonl` and update `data/dishwasher_profile.json`.
8. **`Smart vask` automations (no iPhone notifications):**
   - `washer_smart_start`: same solar-first / Solcast-forecast / deadline-backup / cheapest-window logic as `dishwasher_smart_start`; presses `button.bryggers_vaskemaskine_aeg_appliance_start` when connected, door closed, `remote_control` enabled, and in a ready state (`ready_to_start`, `idle`, `delayed_start`, `paused`).
   - `washer_auto_disarm`: turns `input_boolean.washer_smart_enabled` **off** once `sensor.bryggers_vaskemaskine_aeg_appliance_state` enters `running`.

## Battery Efficiency Reference (Ennox 2023–2026)
- **Pre `2025-02-15` (`7.68 kWh`, 3 modules):** `1,935.0 / 3,109.7 kWh` (**`62.2%`** raw, `252.0` cycles)
- **Post `2025-02-15` (`12.80 kWh`, 5 modules):** `2,726.0 / 3,533.3 kWh` (**`77.2%`** raw, `213.0` cycles)
- **Rolling 12m (`2025-12 → 2026-11`):** **`78.2%` raw**, **`85.8%` marginal** (`Dis/d = 0.858 × Chg/d − 0.39 kWh/d`, `R² = 0.991`) — used automatically by `battery_planner.py`.
- **Total so far:** `4,661.0 / 6,643.0 kWh` (**`70.2%`** raw, **`464.9` cycles** — `1,190 kWh`/orig module, `545 kWh`/new module).

## Known Minor Items
- 3 leftover Recorder unit warnings in `homeassistant.log` for pre-reset monthly statistics (`sensor.elektricitet_total_{forbrugsmaengde_maned,eksportmaengde_maned,eksport_indtaegt_maned}`) — clearable via Settings → Repairs.
- Remember to update `input_datetime.ev_departure_deadline` before each scheduled EV charge.
