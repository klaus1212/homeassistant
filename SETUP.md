# Home Assistant Setup

Encryptionkey: !secret ha_encryption_key

## System Info
- **Device:** Synology DS218play
- **HA Version:** 2026.12.2 (SynoCommunity package `2026.12.2-28`, Core install method)
- **IP:** !secret syn_ds218play_ip:8123
- **SSH:** ssh -p 49153 ehman@!secret syn_ds218play_ip

## Inverter & EV Charger (SMA)
- **Latitude, Longitude:** 54.91838390036865, 9.886179598483615
- **Type:** SMA Home Manager 2
  - **IP:** !secret sma_home_manager2_ip
- **Inverter:** SMA hybrid inverter STP8.0-3SE-40
  - **Serial / Model / Firmware:** !secret sma_inverter_serial / !secret sma_inverter_model / !secret sma_inverter_firmware
  - **IP:** !secret sma_inverter_ip
  - **Nominal PV power:** 12 kWp
- **Battery:**
  - **Nominal battery capacity:** 12.8 kWh
  - **Min SOC:** 25%
  - **Max SOC:** 100%
  - **Max charge capacity:** 10600 W
  - **Max discharge capacity:** 10600 W
  - **BMS type:** Battery-Box Premium HVS
- **EV Charger:** SMA EV Charger EVC22-3AC-20
  - **IP:** !secret sma_ev_charger_ip
  - **Max charge power:** 11 kW / 22 kW (3-phase)
- **Key Sensors:**
  - `sensor.sn_3012375391_metering_total_yield` (export)
  - `sensor.sn_3012375391_metering_total_absorbed` (import)
  - `sensor.sn_3012375391_metering_power_supplied`
  - `sensor.sn_3012375391_daily_yield`
  - `sensor.sn_3012375391_battery_soc_total`, Power, Charge/Discharge

## Energy Provider & Pricing
- **Provider:** Norlys (DK1 — `West of the great belt`)
- **Net Operator:** N1 (`N1 A/S - 131`, GLN `5790001089030`, type `CD`)
- **Integration:** Energi Data Service (`MTrab/energidataservice v1.6.24`, replaces Nordpool)
- **Unit:** øre/kWh (hourly average)

### Energi Data Service Entries
- **Import (`sensor.vaerksted_energi_data_service`):**
  - DK1, VAT **on** (25%), `øre/kWh`, hourly average, automatic tariffs **on** (`N1` + `Elafgift` + `Systemtarif` + `Transmissions nettarif`)
  - Additional cost template: `{{0.0927|float}}` (Norlys Tillæg in DKK/kWh excl. VAT)
  - Bonus CO₂ sensor: `sensor.vaerksted_energi_data_service_co2` (`g/kWh`)
  - Key attributes: `raw_today`, `raw_tomorrow` (`hour`, `price`), `today_min`, `today_max`, `today_mean`, `today_remaining_*`
- **Export (`sensor.energi_data_service_export`):**
  - DK1, VAT **off**, `øre/kWh`, hourly average, automatic tariffs **off**
  - Additional cost template: `{{-0.0354|float}}` (export tariffs in DKK/kWh)

### Manual Tariff Reference (øre/kWh, excl. VAT)
- **Import:** Norlys Tillæg `9.27` *(Energinet, Elafgift & N1 gridfee are fetched automatically from DatahubPricelist)*
- **Export:** Energinet Indfødningstarif `0.5` + Energinet Balancetarif `0.65` + Netselskab Indfødningstarif `1.39` + Vindstød Balancetarif `1` = **`3.54`**

## File Paths
- **Config:** `/volume1/@appdata/homeassistant/config/configuration.yaml` (`H:\config\configuration.yaml`)
- **Log:** `/volume1/@appdata/homeassistant/homeassistant.log` (`H:\homeassistant.log`)
- **Backups:** `/volume1/@appdata/homeassistant/config/backups/` (`H:\config\backups\`)
- **Git Repo:** https://github.com/klaus1212/homeassistant.git (working directory directly in `H:\config\`, no symlink)
- **Shared Folder:** `\\ds218play\homeassistant` (mapped as `H:\`; symlink `/volume1/homeassistant -> /volume1/@appdata/homeassistant`, no bind mount)

## Active Custom Integrations
- **Energi Data Service** (`v1.6.24`) — DK1 Import/Export prices & N1 tariffs
- **Solcast PV Forecast** (`v4.7.0`) — updated via `solcast_solar.update_forecasts`
- **Blueprint Studio** (`v3.0.8`)
- **Frontend Card:** `apexcharts-card` (48h today + tomorrow Import/Export price chart on `Home` view; dashboard stored in `.storage/lovelace.lovelace`, ignored by Git)

## Custom Sensors (`configuration.yaml`)
### Price Sensors (øre/kWh)
- `sensor.vaerksted_energi_data_service` (Import, from Energi Data Service)
- `sensor.energi_data_service_export` (Export, from Energi Data Service)
- Elektricitet Månedlig Gennemsnitspris Import
- Elektricitet Månedlig Gennemsnitspris Eksport

### Cost/Revenue Sensors (DKK)
- Elektricitet Total Import Omkostning
- Elektricitet Total Eksport Indtægt

### Monthly Tracking (`utility_meter`)
- Elektricitet Import Omkostning Måned
- Elektricitet Eksport Indtægt Måned
- Elektricitet Total Forbrugsmængde Måned
- Elektricitet Total Eksportmængde Måned

## Weather Forecast
- **Solcast:** https://solcast.com
- **API key:** !secret solcast_api_key
- **Automation:** `Solcast: Controlled API Updates (Interval + Sunset Capture)` (every 3 hours during daylight + 10 min before sunset, action `solcast_solar.update_forecasts`)

## Planned Automation Rules
1. **Home Battery Grid Charging:** Charge from grid during cheapest hours ONLY if `(Daily Max Import Price - Daily Min Import Price) > 1.50 DKK` (150 øre, using `sensor.vaerksted_energi_data_service` `today_max` / `today_min`) AND Solcast forecast predicts insufficient solar to fill the battery.
2. **EV Smart Charging:** Charge EV before a user-defined departure deadline during the cheapest possible hours (using `sensor.vaerksted_energi_data_service` `raw_today` / `raw_tomorrow`).
3. **Battery Lock During EV Charging:** Lock home battery discharge (`0 W` via Modbus TCP on !secret sma_inverter_ip) whenever the EV charger is actively charging so the car pulls strictly from the grid.
