# Home Assistant Setup

Encryptionkey: !secret ha_encryption_key

## System Info
- **Device:** Synology DS218play (1 GB RAM, ARM, system `/bin/python3` is Python 3.8 without `zoneinfo`)
- **HA Version:** 2026.12.2 (SynoCommunity package `2026.12.2-28`, Core install method)
- **IP:** !secret syn_ds218play_ip:8123
- **SSH:** `ssh -p 49153 ehman@!secret syn_ds218play_ip` (or `ssh ehman@ds218play` on LAN)
- **Control (sudoers `/etc/sudoers.d/ha-control`):** `ehman` has `NOPASSWD` for `/usr/syno/bin/synopkg {stop,start,restart} homeassistant` *(Note: Windows `id_ed25519` key is installed in `~/.ssh/authorized_keys`, though Synology DSM's `sshd` currently rejects non-interactive remote commands with `Permission denied, please try again.`)*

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
- **Database:** `H:\config\home-assistant_v2.db` (backfilled `2023-04-13 → 2026-12-22` with 194,286 hourly rows from Eloverblik + EDS + Ennox; backup `home-assistant_v2.db.bak-20261222`)
- **Dashboard:** `H:\config\.storage\lovelace.lovelace` + `lovelace_resources` *(only edit while HA is stopped; always back up first)*
- **Git Repo:** https://github.com/klaus1212/homeassistant.git (`H:\config\`)
- **Shared Folder:** `\\ds218play\homeassistant` (mapped as `H:\`)

## DS218play-Friendly Tools & Data Files (Pure Python 3.8 Stdlib)
To avoid freezing the DS218play on multi-year SQLite queries, all history, battery health, and 48h planning charts read compact JSON files in `H:\config\www\` (`/local/...`):
- **`tools/update_el_historik.py`** → `www/el_historik_monthly.json` (incremental after `locked_through`; runs nightly at `03:15:00`)
- **`tools/update_battery_health.py`** → `www/battery_health.json` (annual + monthly + rolling 12-month raw & marginal regression efficiency, `7.68 → 12.80 kWh` expansion split, per-module throughput, live SMA SOH % log; runs nightly at `03:15:30`)
- **`tools/battery_planner.py`** → `www/battery_plan.json` (single unified optimizer with selectable **`24 timer` / `48 timer`** horizon via `input_select.battery_forecast_horizon`; always emits full `solcast_48h` curve; reads Solcast `solcast_solar/solcast.json`, `data/house_profile.json`, rolling 12m marginal efficiency, live SOH capacity, Modbus backup reserve `40723`, active wear cost, `allow_grid_charge`, and EV reserved slots; runs every 15 min at `:XX:20` + on input changes; `--learn` updates `house_profile.json` nightly subtracting EV `Wh / 1000`)
- **`data/house_profile.json`** — seeded from 2026 Ennox Power CSVs (non-EV weekday/weekend × winter/summer hourly kW curve)
- **`www/battery-timeline-card.js`** (`?v=3`, registered in `lovelace_resources`) — custom 48h `history-graph`-style timeline card reading `/local/battery_plan.json` (**Sol = gul**, **Grid = grøn**, **Aflade = rød**, **Låst = blå**, **Passiv = lys grå**)
- **`www/battery-econ-card.js`** (`?v=1`, registered in `lovelace_resources`) — custom `Batteriøkonomi & slitage` card with inline click-to-expand Danish explanations on every icon/field (and conditional `Manuel slitagepris` slider)
- **`www/help-entities-card.js`** (`?v=1`, registered in `lovelace_resources`) — reusable entities card with inline click-to-expand Danish explanations used across `Hjem` (3 cards) and `Elbil` (5 cards)

## Active Custom Integrations & Frontend Cards
- **Energi Data Service** (`v1.6.24`) — DK1 15-min Import/Export prices & N1 tariffs
- **Solcast PV Forecast** (`v4.7.0`) — local 30-min cache in `solcast_solar/solcast.json`
- **BMW CarData** (`kvanbiesen/bmw-cardata-ha v5.4.2`) — BMW iX3 50 xDrive (NA5)
- **Blueprint Studio** (`v3.0.8`)
- **Frontend:** `apexcharts-card` (`v3.2.0`), `power-flow-card-plus` (`v0.6.2`), `bmw-cardata-vehicle-card.js` (`v5.4.2`), `battery-timeline-card.js` (`?v=3`), `battery-econ-card.js` (`?v=1`), `help-entities-card.js` (`?v=1`)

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
- `sensor.elbil_total_omkostning` (`DKK`, `state_class: total`, `(delta Wh / 1000) × import_dkk`)
- `sensor.elbil_total_energi` (`kWh`, `total_increasing`, `Wh / 1000`)

### `utility_meter` Tracking
- **Grid (daily & monthly):** `dagens_{import_forbrug,eksport_maengde,import_omkostning,eksport_indtaegt,egenforbrug,besparelse}`, monthly totals (`elektricitet_total_*_maned` / `..._maaned`)
- **EV (daily, monthly & yearly):** `elbil_{energi,omkostning}_{i_dag,maned,ar}`

### Battery Economics, Health & Optimizer Sensors/Helpers
- **Helpers:** `input_select.battery_forecast_horizon` (`48 timer` / `24 timer`, persists across restarts), `input_select.battery_wear_cost_mode` (`Forventet levetid` / `Garanti` / `Manuel`, default **`Forventet levetid`**), `input_number.battery_cost_eur` (`9098.87`), `input_number.battery_eur_dkk_rate` (`7.46`), `input_number.battery_warranty_cycles` (`3010`), `input_number.battery_expected_cycles` (`4500`), `input_number.battery_manual_cost_ore` (`46 øre`)
- **Calculated / Live:** `sensor.batteri_pris_dkk`, `sensor.batteri_pris_pr_kwh_garanti` (`176.2 øre/kWh`), `sensor.batteri_pris_pr_kwh_forventet` (`117.8 øre/kWh`), `sensor.batteri_aktiv_slitagepris`, `sensor.batteri_backup_reserve_soc` (Modbus `40723`, fallback `25%`), `sensor.batteri_soh_historik` (`state_class: measurement`), `sensor.batteri_cyklusser_total`, `sensor.batteri_virkningsgrad_arlig`, `sensor.batteri_virkningsgrad_rullende`, `sensor.batteri_break_even_forskel` (`%`), `sensor.batteri_forventet_dagsforbrug`
- **JSON Summary (`command_line`):** `sensor.battery_health_summary` (`1800s`), `sensor.battery_plan_status` (`60s`)

### EV Smart Charging Helpers
- `input_boolean.ev_smart_charging_enabled`, `input_boolean.ev_battery_lock_enabled` (persists across restarts; on `Elbil → Smart elbilsladning`)
- `input_datetime.ev_departure_deadline`, `input_number.ev_charge_power_kw`
- `input_number.ev_target_soc` (`10–100%`, default `80%`) ↔ `input_text.ev_target_soc_input` (bidirectional sync automations)
- `sensor.elbil_mangler_energi`, `binary_sensor.ev_smart_charge_window`, `sensor.ev_smart_charge_plan`

## Dashboard Layout (Danish, 5 Tabs)
1. **`Hjem` (3-col masonry):**
   - Col 1: Weather (`weather.forecast_hjem`, hourly 48h forecast) + weather `history-graph` + **`Solprognose`** (Solcast remaining/tomorrow) + **`Energiflow`** (`power-flow-card-plus` with live Solar, Grid, Battery+SOC, Home, and `BMW iX3`)
   - Col 2: `Dagens Nøgletal` + `Ladeplan` (shows `dd/mm 00:00–00:00 | 0 min` / `0 t` when disabled; reads directly from `sensor.battery_plan_status`) + `Hjemmebatteri` (single optimizer controls incl. `Plan-horisont` `48 timer` / `24 timer`)
   - Col 3 (aligned 48h `vertical-stack`): **`Købs/ Salgspriser`** (`Købspris` / `Salgspris`) → **`Batteri`** (`custom:battery-timeline-card`) → **`Opladning/ Afladning`** (SOC % + Solcast 48t kW + actual SMA PV kW via 5-min statistics, live `Faktisk sol (i dag)` Wh in header)
2. **`Historie` (2-col sections):** Monthly economy, price history, self-consumption kWh, cumulative economy (2023 → now, from `/local/el_historik_monthly.json`)
3. **`Batteri` (3-col sections):** Annual balance (with `15/02/25` expansion marker), efficiency over time (monthly raw + rolling 12m raw + rolling 12m marginal), SOH % & measured usable AC kWh, module history markdown, `custom:battery-econ-card` (`Batteriøkonomi & slitage` with click-to-expand inline explanations on every field)
4. **`Elbil` (3-col sections):** BMW iX3 vehicle image + `Bilstatus`, `Ladeplan` + `Smart elbilsladning`, `Elbil forbrug & omkostning` + `Dæktryk` + `Sidste tur & klimatisering`
5. **`Sensorer`:** Raw SMA, Solcast & Energi Data Service diagnostic sensors

## Live Automations (`automations.yaml`)
1. **`Solcast: Controlled API Updates`** — every 3 h in daylight + 10 min before sunset.
2. **`EV Charger: Smart Charging Before Deadline`** — activates `boost_charging` during cheapest slots before `ev_departure_deadline` (15-min auto-detected); falls back to `optimized_charging` (PV surplus) outside the window.
3. **`SMA Battery: Optimized Plan & EV Discharge Lock` (`sma_battery_ev_arbiter`)** — single rule driven by `battery_planner.py`, refreshes every 5 min + immediate `fuse_guard` above `15,500 W`:
   - Priority 1: Hold battery at `0 W` whenever EV charger `> 500 W` (and lock enabled or battery planned `grid` charge active).
   - Priority 2: Hold `0 W` on `hold` (save charge for higher-priced peaks).
   - Priority 3: Force-charge on `grid` (when `battery_grid_charge_enabled` is `on`), capped at `min(slider_w, 16000 - (grid_w - bat_chg_w))`.
   - Default: Release Modbus control (`40151 = 803`).
4. **`Batteriplan: Opdater 48t optimeringsplan`** — runs `shell_command.run_battery_planner` every 15 min (`:XX:20`), on startup, and on cost/EV/slider changes.
5. **`El Historik` & `Batterisundhed` nightly jobs** — `03:15:00` (`update_el_historik.py`), `03:15:30` (`update_battery_health.py --soh ...` + `battery_planner.py --learn`).
6. **`Elbil Mål-SOC` bidirectional sync** — keeps `input_number.ev_target_soc` and `input_text.ev_target_soc_input` in sync.

## Battery Efficiency Reference (Ennox 2023–2026)
- **Pre `2025-02-15` (`7.68 kWh`, 3 modules):** `1,935.0 / 3,109.7 kWh` (**`62.2%`** raw, `252.0` cycles)
- **Post `2025-02-15` (`12.80 kWh`, 5 modules):** `2,726.0 / 3,533.3 kWh` (**`77.2%`** raw, `213.0` cycles)
- **Rolling 12m (`2025-12 → 2026-11`):** **`78.2%` raw**, **`85.8%` marginal** (`Dis/d = 0.858 × Chg/d − 0.39 kWh/d`, `R² = 0.991`) — used automatically by `battery_planner.py`.
- **Total so far:** `4,661.0 / 6,643.0 kWh` (**`70.2%`** raw, **`464.9` cycles** — `1,190 kWh`/orig module, `545 kWh`/new module).

## Known Minor Items
- 3 leftover Recorder unit warnings in `homeassistant.log` for pre-reset monthly statistics (`sensor.elektricitet_total_{forbrugsmaengde_maned,eksportmaengde_maned,eksport_indtaegt_maned}`) — clearable via Settings → Repairs.
- Remember to update `input_datetime.ev_departure_deadline` before each scheduled EV charge.
