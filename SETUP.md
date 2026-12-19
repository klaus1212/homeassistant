# Home Assistant Setup

Encryptionkey: !secret ha_encryption_key

## System Info
- **Device:** Synology DS218play
- **HA Version:** 2026.9.4 (SynoCommunity package)
- **IP:** !secret syn_ds218play_ip:8123
- **SSH:** ssh -p 49153 ehman@!secret syn_ds218play_ip

## Inverter & EV Charger (SMA)
- **Latitude, Longitude:** 54.91838390036865, 9.886179598483615
- **Type:** SMA Home Manager 2
  - **IP:** !secret sma_home_manager2_ip
- **Inverter:** SMA hybrid inverter STP8.0-3SE-40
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
  - Metering Total Yield (export)
  - Metering Total Absorbed (import)
  - Metering Power Supplied
  - Daily Yield
  - Battery SOC, Power, Charge/Discharge

## Energy Provider
- **Provider:** Norlys (DK1)
- **Nordpool Sensor:** sensor.nordpool_kwh_dk1_dkk_3_10_025
- **Unit:** øre/kWh

### Import Tariffs (øre/kWh)
- Energinet: 14
- Elafgift: 1
- Norlys Tillæg: 9.27
- Gridfee: 32.95 (time & season dependent)

### Export Tariffs (øre/kWh)
- Energinet Indfødningstarif: 0.5
- Energinet Balancetarif: 0.65
- Netselskab Indfødningstarif: 1.39
- Vindstød Balancetarif: 1

## File Paths
- **Config:** `/volume1/@appdata/homeassistant/config/configuration.yaml`
- **Log:** `/volume1/@appdata/homeassistant/config/home-assistant.log`
- **Git Repo:** https://github.com/klaus1212/homeassistant.git
- **Shared Folder:** `\\ds218play\homeassistant_config`

## Custom Sensors
### Price Sensors (øre/kWh)
- Nordpool Pris
- Elektricitet Import Pris per kWh
- Elektricitet Eksport Pris per kWh
- Elektricitet Månedlig Gennemsnitspris Import
- Elektricitet Månedlig Gennemsnitspris Eksport

### Cost/Revenue Sensors (DKK)
- Elektricitet Total Import Omkostning
- Elektricitet Total Eksport Indtægt

### Monthly Tracking
- Elektricitet Import Omkostning Måned
- Elektricitet Eksport Indtægt Måned
- Elektricitet Total Forbrugsmængde Måned
- Elektricitet Total Eksportmængde Måned

## Weather Forecast
- **Solcast:** https://solcast.com
- **API key:** !secret solcast_api_key

## Planned Automation Rules
1. **Home Battery Grid Charging:** Charge from grid during cheapest hours ONLY if `(Daily Max Import Price - Daily Min Import Price) > 1.50 DKK` (150 øre) AND Solcast forecast predicts insufficient solar to fill the battery.
2. **EV Smart Charging:** Charge EV before a user-defined departure deadline during the cheapest possible hours (using `Elektricitet Import Pris per kWh`).
3. **Battery Lock During EV Charging:** Lock home battery discharge (`0 W` via Modbus TCP on !secret sma_inverter_ip) whenever the EV charger is actively charging so the car pulls strictly from the grid.
