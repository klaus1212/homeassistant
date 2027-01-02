#!/usr/bin/env python3
"""48-hour chronological home battery charge/discharge optimizer.

Pure Python 3.8 stdlib (no zoneinfo, no pip deps) for Synology DS218play.

Inputs:
  - 15-min DK1 import prices (today + tomorrow) passed via --input-json or stdin
  - 30-min Solcast PV forecast from /config/solcast_solar/solcast.json
  - Learned non-EV hourly house load profile from /config/data/house_profile.json
  - Live parameters: battery SOC, min backup reserve SOC (register 40723),
    max charge kW, round-trip efficiency, battery wear cost (øre/kWh),
    and EV reserved slots.

Outputs:
  - /config/www/battery_plan.json (~8-12 KB, 192 x 15-min slots for today + tomorrow)
  - Optional daily profile learning mode (--learn) reading HA SQLite stats
    and subtracting EV charger meter reading (Wh -> kWh).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

CONFIG_DIR = Path(__file__).resolve().parent.parent
SOLCAST_PATH = CONFIG_DIR / "solcast_solar" / "solcast.json"
PROFILE_PATH = CONFIG_DIR / "data" / "house_profile.json"
DW_PROFILE_PATH = CONFIG_DIR / "data" / "dishwasher_profile.json"
DW_HISTORY_PATH = CONFIG_DIR / "data" / "dishwasher_history.jsonl"
WS_HISTORY_PATH = CONFIG_DIR / "data" / "washer_history.jsonl"
EV_HISTORY_PATH = CONFIG_DIR / "data" / "ev_charge_history.jsonl"
EV_PROFILE_PATH = CONFIG_DIR / "data" / "ev_charge_profile.json"
EVAL_HISTORY_PATH = CONFIG_DIR / "data" / "battery_eval.jsonl"
HEALTH_PATH = CONFIG_DIR / "www" / "battery_health.json"
OUT_PATH = CONFIG_DIR / "www" / "battery_plan.json"
DB_PATH = CONFIG_DIR / "home-assistant_v2.db"

EPS = 1e-6
SLOT_HOURS = 0.25  # 15 minutes


# ---------------------------------------------------------------------------
# Denmark CET (+1) / CEST (+2) helpers (Python 3.8 compatible, no zoneinfo)
# ---------------------------------------------------------------------------
def _last_sunday(year: int, month: int) -> dt.date:
    if month == 12:
        last_day = dt.date(year, 12, 31)
    else:
        last_day = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    return last_day - dt.timedelta(days=(last_day.weekday() + 1) % 7)


def _dk_offset_hours(utc_dt: dt.datetime) -> int:
    y = utc_dt.year
    dst_start = dt.datetime.combine(_last_sunday(y, 3), dt.time(1, 0), tzinfo=dt.timezone.utc)
    dst_end = dt.datetime.combine(_last_sunday(y, 10), dt.time(1, 0), tzinfo=dt.timezone.utc)
    return 2 if dst_start <= utc_dt < dst_end else 1


def _utc_to_dk(utc_dt: dt.datetime) -> dt.datetime:
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=dt.timezone.utc)
    else:
        utc_dt = utc_dt.astimezone(dt.timezone.utc)
    off = _dk_offset_hours(utc_dt)
    return (utc_dt + dt.timedelta(hours=off)).replace(tzinfo=dt.timezone(dt.timedelta(hours=off)))


def _dk_local_naive_to_utc(naive_local: dt.datetime) -> dt.datetime:
    guess = naive_local.replace(tzinfo=dt.timezone.utc)
    off = _dk_offset_hours(guess - dt.timedelta(hours=1))
    return (naive_local - dt.timedelta(hours=off)).replace(tzinfo=dt.timezone.utc)


def _parse_iso_to_utc(s: str) -> dt.datetime:
    # Python 3.8 fromisoformat does not accept trailing 'Z'
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        return _dk_local_naive_to_utc(d)
    return d.astimezone(dt.timezone.utc)


def _floor_15(utc_dt: dt.datetime) -> dt.datetime:
    return utc_dt.replace(minute=(utc_dt.minute // 15) * 15, second=0, microsecond=0)


# ---------------------------------------------------------------------------
# Solcast & house profile loaders
# ---------------------------------------------------------------------------
def load_solcast_15m(path: Path) -> Dict[int, float]:
    """Return mapping of unix_ts (floored to 15 min) -> pv_estimate kW."""
    out: Dict[int, float] = {}
    if not path.exists():
        return out
    data = json.loads(path.read_text(encoding="utf-8"))
    for info in (data.get("siteinfo") or {}).values():
        for fc in info.get("forecasts") or []:
            ps = fc.get("period_start")
            if not ps:
                continue
            kw = float(fc.get("pv_estimate") or 0.0)
            t0 = _parse_iso_to_utc(ps)
            # Solcast period_start is 30-min interval; map to both 15-min halves
            for delta_m in (0, 15):
                ts = int((t0 + dt.timedelta(minutes=delta_m)).timestamp())
                out[ts] = out.get(ts, 0.0) + kw
    return out


def load_house_profile(path: Path) -> Dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "default_kw": [0.30, 0.28, 0.26, 0.25, 0.26, 0.27, 0.44, 0.44,
                       0.51, 0.58, 0.63, 0.72, 0.71, 0.67, 0.65, 0.69,
                       0.72, 0.90, 0.70, 0.72, 0.63, 0.57, 0.42, 0.33],
        "efficiency": {"round_trip_marginal_2026": 0.87},
        "learned_days": 0,
    }


def predict_house_kw(profile: Dict[str, Any], dk_dt: dt.datetime) -> float:
    is_weekend = dk_dt.weekday() >= 5
    is_winter = dk_dt.month in (10, 11, 12, 1, 2, 3)
    if is_weekend and is_winter and "weekend_winter_kw" in profile:
        arr = profile["weekend_winter_kw"]
    elif is_weekend and not is_winter and "weekend_summer_kw" in profile:
        arr = profile["weekend_summer_kw"]
    elif not is_weekend and is_winter and "weekday_winter_kw" in profile:
        arr = profile["weekday_winter_kw"]
    elif not is_weekend and not is_winter and "weekday_summer_kw" in profile:
        arr = profile["weekday_summer_kw"]
    else:
        arr = profile["default_kw"]
    return float(arr[dk_dt.hour])


# ---------------------------------------------------------------------------
# Core chronological 48h battery optimizer
# ---------------------------------------------------------------------------
def optimize_plan(
    slots_in: List[Dict[str, Any]],
    now_utc: dt.datetime,
    battery_cap_kwh: float = 12.8,
    current_soc_pct: float = 25.0,
    min_soc_pct: float = 25.0,
    max_charge_kw: float = 5.0,
    max_discharge_kw: float = 8.0,
    eta_rt: float = 0.87,
    wear_cost_ore: float = 46.0,
    ev_reserved_labels: Optional[Set[str]] = None,
    ev_reserved_ts: Optional[Set[int]] = None,
    allow_grid_charge: bool = True,
    horizon_hours: int = 48,
) -> Dict[str, Any]:
    """Optimize battery charge/discharge/hold over 15-min slots.

    Each slot in slots_in must have:
      ts (int unix), dk_dt (datetime), label (str 'dd/mm HH:MM'),
      price_ore (float), pv_kw (float), house_kw (float)
    """
    ev_labels = ev_reserved_labels or set()
    ev_ts = ev_reserved_ts or set()
    eta_rt = max(0.5, min(0.99, float(eta_rt)))
    eta_c = math.sqrt(eta_rt)
    eta_d = math.sqrt(eta_rt)
    e_min = battery_cap_kwh * max(0.0, min(95.0, min_soc_pct)) / 100.0
    e_max = battery_cap_kwh
    e_now = max(e_min, min(e_max, battery_cap_kwh * current_soc_pct / 100.0))
    max_chg_slot = max(0.0, max_charge_kw * SLOT_HOURS)
    max_dis_slot = max(0.0, max_discharge_kw * SLOT_HOURS)

    n = len(slots_in)
    now_floor_ts = int(_floor_15(now_utc).timestamp())

    # Identify first actionable slot index (>= now)
    start_idx = 0
    for i, s in enumerate(slots_in):
        if s["ts"] >= now_floor_ts:
            start_idx = i
            break
    else:
        start_idx = n

    # Per-slot energy flows (positive kWh quantities, AC-side except bat_e)
    solar_chg_ac = [0.0] * n   # AC-equivalent surplus solar put into battery
    grid_chg_ac = [0.0] * n    # AC grid energy bought to charge battery
    bat_dis_ac = [0.0] * n     # AC energy delivered by battery to house
    ev_lock = [False] * n
    save_hold = [False] * n    # true when discharge was deferred to a pricier peak
    deficit_ac = [0.0] * n     # remaining house load not covered by PV
    surplus_ac = [0.0] * n     # PV exceeding house load

    for i, s in enumerate(slots_in):
        pv = max(0.0, s["pv_kw"] * SLOT_HOURS)
        load = max(0.0, s["house_kw"] * SLOT_HOURS)
        if pv >= load:
            surplus_ac[i] = pv - load
        else:
            deficit_ac[i] = load - pv
        if s["label"] in ev_labels or s["ts"] in ev_ts:
            ev_lock[i] = True

    def simulate_energy() -> List[float]:
        """Return battery stored energy E[0..n] (length n+1)."""
        e = [e_now] * (n + 1)
        cur = e_now
        for i in range(start_idx, n):
            d_e = (solar_chg_ac[i] + grid_chg_ac[i]) * eta_c - (bat_dis_ac[i] / eta_d)
            cur = cur + d_e
            e[i + 1] = cur
        return e

    # --- Pass 1: Natural solar surplus charging + naive deficit discharging ---
    cur = e_now
    for i in range(start_idx, n):
        if ev_lock[i]:
            # Hold battery at 0 W during EV charging slots (do not discharge into car)
            continue
        if surplus_ac[i] > EPS:
            can_chg_ac = min(surplus_ac[i], max_chg_slot, max(0.0, (e_max - cur) / eta_c))
            solar_chg_ac[i] = can_chg_ac
            cur += can_chg_ac * eta_c
        elif deficit_ac[i] > EPS:
            can_dis_ac = min(deficit_ac[i], max_dis_slot, max(0.0, (cur - e_min) * eta_d))
            bat_dis_ac[i] = can_dis_ac
            cur -= can_dis_ac / eta_d

    # --- Pass 2: Peak-saving reallocation (cheap bridge -> expensive peak) ---
    # Reallocate already-scheduled discharge from cheaper earlier slots to higher-
    # priced uncovered peaks whenever doing so doesn't overflow solar headroom.
    uncovered_order = sorted(
        [i for i in range(start_idx, n) if (deficit_ac[i] - bat_dis_ac[i]) > EPS and not ev_lock[i]],
        key=lambda i: slots_in[i]["price_ore"],
        reverse=True,
    )

    for d in uncovered_order:
        need_dis = min(deficit_ac[d] - bat_dis_ac[d], max_dis_slot - bat_dis_ac[d])
        if need_dis <= EPS:
            continue
        p_d = slots_in[d]["price_ore"]

        # Candidates: earlier slots currently discharging at a strictly lower price
        # (prefer shifting from the cheapest bridge slot first!)
        bridge_cands = sorted(
            [c for c in range(start_idx, d) if bat_dis_ac[c] > EPS and slots_in[c]["price_ore"] < p_d - 0.5],
            key=lambda c: slots_in[c]["price_ore"],
        )
        for c in bridge_cands:
            if need_dis <= EPS:
                break
            e_traj = simulate_energy()
            # Max extra stored energy allowed between c and d without exceeding e_max
            max_stored_between = max(e_traj[c + 1 : d + 1])
            room_stored = max(0.0, e_max - max_stored_between)
            room_ac = room_stored * eta_d
            shift_ac = min(need_dis, bat_dis_ac[c], room_ac)
            if shift_ac > EPS:
                bat_dis_ac[c] -= shift_ac
                bat_dis_ac[d] += shift_ac
                need_dis -= shift_ac
                if bat_dis_ac[c] < 1e-4:
                    bat_dis_ac[c] = 0.0
                save_hold[c] = True

    # --- Pass 3: Profitable chronological grid-to-battery arbitrage ---
    # Re-sort remaining uncovered peak slots from highest price downward.
    # For each peak d, buy from the cheapest earlier eligible slot g < d ONLY if:
    #   1) p_d - p_g / eta_rt > wear_cost_ore   (strictly profitable after losses + wear)
    #   2) Path SOC from g..d-1 stays <= E_max  (leaves full headroom for solar!)
    #   3) g is not EV-reserved and not above max_charge_kw
    if allow_grid_charge:
        uncovered_order = sorted(
            [i for i in range(start_idx, n) if (deficit_ac[i] - bat_dis_ac[i]) > EPS and not ev_lock[i]],
            key=lambda i: slots_in[i]["price_ore"],
            reverse=True,
        )
    else:
        uncovered_order = []

    for d in uncovered_order:
        need_dis = min(deficit_ac[d] - bat_dis_ac[d], max_dis_slot - bat_dis_slot_used(bat_dis_ac, d))
        if need_dis <= EPS:
            continue
        p_d = slots_in[d]["price_ore"]
        # Maximum grid charge price that still beats break-even + wear cost
        max_buy_price = (p_d - wear_cost_ore) * eta_rt

        buy_cands = sorted(
            [
                g for g in range(start_idx, d)
                if not ev_lock[g]
                and (solar_chg_ac[g] + grid_chg_ac[g]) < max_chg_slot - EPS
                and slots_in[g]["price_ore"] < max_buy_price - 0.1
            ],
            key=lambda g: slots_in[g]["price_ore"],
        )

        for g in buy_cands:
            if need_dis <= EPS:
                break
            e_traj = simulate_energy()
            # Ensure adding energy at g doesn't overflow battery before d (protects solar headroom!)
            max_stored_between = max(e_traj[g + 1 : d + 1])
            room_stored = max(0.0, e_max - max_stored_between)
            if room_stored <= EPS:
                continue

            # If g was currently discharging, avoid charging AND discharging in the same slot
            if bat_dis_ac[g] > EPS:
                continue

            chg_cap_slot = max_chg_slot - (solar_chg_ac[g] + grid_chg_ac[g])
            need_chg_ac = need_dis / eta_rt
            room_chg_ac = room_stored / eta_c
            buy_ac = min(need_chg_ac, chg_cap_slot, room_chg_ac)
            if buy_ac <= EPS:
                continue

            deliver_ac = buy_ac * eta_rt
            grid_chg_ac[g] += buy_ac
            bat_dis_ac[d] += deliver_ac
            need_dis -= deliver_ac

    # Final trajectory & slot classification
    e_final = simulate_energy()
    slots_out: List[Dict[str, Any]] = []
    totals = {
        "solar_chg_kwh": 0.0,
        "grid_chg_kwh": 0.0,
        "bat_dis_kwh": 0.0,
        "grid_buy_kwh": 0.0,
        "grid_buy_dkk": 0.0,
        "grid_charge_dkk": 0.0,
        "avoided_peak_dkk": 0.0,
        "wear_cost_dkk": 0.0,
        "net_arbitrage_dkk": 0.0,
        "mode_minutes": {"solar": 0, "grid": 0, "discharge": 0, "hold": 0, "idle": 0},
    }

    for i, s in enumerate(slots_in):
        if i < start_idx:
            # Past slot: emit SOC unavailable (null) & idle
            slots_out.append({
                "t": s["ts"],
                "l": s["label"],
                "m": "past",
                "r": "past",
                "soc": None,
                "pv": round(s["pv_kw"], 3),
                "load": round(s["house_kw"], 3),
                "p": round(s["price_ore"], 1),
                "kw": 0.0,
            })
            continue

        sc = solar_chg_ac[i]
        gc = grid_chg_ac[i]
        bd = bat_dis_ac[i]
        soc_end = round((e_final[i + 1] / battery_cap_kwh) * 100.0, 1)

        if gc > 0.005:
            mode = "grid"
            reason = "grid_arbitrage"
            bat_kw = -round(gc / SLOT_HOURS, 2)
        elif sc > 0.005:
            mode = "solar"
            reason = "solar_charge"
            bat_kw = -round(sc / SLOT_HOURS, 2)
        elif bd > 0.005:
            mode = "discharge"
            reason = "peak_discharge"
            bat_kw = round(bd / SLOT_HOURS, 2)
        elif ev_lock[i]:
            mode = "hold"
            reason = "ev_lock"
            bat_kw = 0.0
        elif save_hold[i] and deficit_ac[i] > 0.005 and e_final[i] > e_min + 0.05:
            mode = "hold"
            reason = "save_for_peak"
            bat_kw = 0.0
        else:
            mode = "idle"
            reason = "reserve_empty" if e_final[i] <= e_min + 0.05 else "full_or_idle"
            bat_kw = 0.0

        # Accounting
        grid_imp_house = max(0.0, deficit_ac[i] - bd)
        grid_imp_total = grid_imp_house + gc
        totals["solar_chg_kwh"] += sc
        totals["grid_chg_kwh"] += gc
        totals["bat_dis_kwh"] += bd
        totals["grid_buy_kwh"] += grid_imp_total
        totals["grid_buy_dkk"] += grid_imp_total * s["price_ore"] / 100.0
        totals["grid_charge_dkk"] += gc * s["price_ore"] / 100.0
        totals["mode_minutes"][mode] += 15

        slots_out.append({
            "t": s["ts"],
            "l": s["label"],
            "m": mode,
            "r": reason,
            "soc": soc_end,
            "pv": round(s["pv_kw"], 3),
            "load": round(s["house_kw"], 3),
            "p": round(s["price_ore"], 1),
            "kw": bat_kw,
        })

    # Compute arbitrage profit strictly attributable to grid-charged energy
    dis_val_dkk = sum(
        bat_dis_ac[i] * slots_in[i]["price_ore"] / 100.0
        for i in range(start_idx, n)
    )
    avg_dis_ore = (dis_val_dkk * 100.0) / totals["bat_dis_kwh"] if totals["bat_dis_kwh"] > EPS else 0.0

    # Surplus battery energy (AC kWh) over the next 24h beyond min reserve & planned discharges
    end_24h_ts = now_floor_ts + 24 * 3600
    e_slice = [e_final[i + 1] for i in range(start_idx, n) if slots_in[i]["ts"] < end_24h_ts]
    min_e_24h = min(e_slice) if e_slice else e_now
    free_ev_kwh = max(0.0, (min_e_24h - e_min) * eta_d)

    grid_delivered_kwh = totals["grid_chg_kwh"] * eta_rt
    if grid_delivered_kwh > EPS:
        # Compare value of discharged energy vs cost of grid-charged energy
        avg_chg_ore = (totals["grid_charge_dkk"] * 100.0) / totals["grid_chg_kwh"]
        totals["avoided_peak_dkk"] = grid_delivered_kwh * avg_dis_ore / 100.0
        totals["wear_cost_dkk"] = grid_delivered_kwh * wear_cost_ore / 100.0
        totals["net_arbitrage_dkk"] = totals["avoided_peak_dkk"] - totals["grid_charge_dkk"] - totals["wear_cost_dkk"]
    else:
        avg_chg_ore = 0.0

    # Compact ranges per mode (for dashboard tables / debugging)
    def merge_ranges(target_mode: str) -> List[Dict[str, Any]]:
        out_r: List[Dict[str, Any]] = []
        cs = ce = None
        cr = None
        for row in slots_out:
            if row["m"] == target_mode:
                s_dt = _utc_to_dk(dt.datetime.fromtimestamp(row["t"], tz=dt.timezone.utc))
                e_dt = s_dt + dt.timedelta(minutes=15)
                if ce is not None and s_dt == ce and row["r"] == cr:
                    ce = e_dt
                else:
                    if cs is not None:
                        out_r.append(_fmt_range(cs, ce, cr))
                    cs, ce, cr = s_dt, e_dt, row["r"]
            else:
                if cs is not None:
                    out_r.append(_fmt_range(cs, ce, cr))
                    cs = ce = cr = None
        if cs is not None:
            out_r.append(_fmt_range(cs, ce, cr))
        return out_r

    def _fmt_range(cs: dt.datetime, ce: dt.datetime, reason: Optional[str]) -> Dict[str, Any]:
        mins = int(round((ce - cs).total_seconds() / 60.0))
        end_str = ce.strftime("%H:%M") if cs.date() == ce.date() else ce.strftime("%d/%m %H:%M")
        return {"range": f"{cs.strftime('%d/%m %H:%M')}–{end_str}", "min": mins, "reason": reason}

    active_slot = slots_out[start_idx] if start_idx < n else None
    predicted_today_kwh = 0.0
    dk_today = _utc_to_dk(now_utc).date()
    for s in slots_in:
        if s["dk_dt"].date() == dk_today:
            predicted_today_kwh += s["house_kw"] * SLOT_HOURS

    # Round summary
    summary = {
        "battery_cap_kwh": battery_cap_kwh,
        "current_soc_pct": round(current_soc_pct, 1),
        "min_soc_pct": round(min_soc_pct, 1),
        "horizon_hours": int(horizon_hours),
        "allow_grid_charge": bool(allow_grid_charge),
        "eta_rt": round(eta_rt, 3),
        "wear_cost_ore": round(wear_cost_ore, 1),
        "predicted_today_kwh": round(predicted_today_kwh, 2),
        "solar_forecast_today_kwh": round(sum(s["pv_kw"] * SLOT_HOURS for s in slots_in if s["dk_dt"].date() == dk_today), 2),
        "solar_forecast_tomorrow_kwh": round(sum(s["pv_kw"] * SLOT_HOURS for s in slots_in if s["dk_dt"].date() == dk_today + dt.timedelta(days=1)), 2),
        "solar_chg_kwh": round(totals["solar_chg_kwh"], 2),
        "grid_chg_kwh": round(totals["grid_chg_kwh"], 2),
        "avg_grid_chg_ore": round(avg_chg_ore, 1),
        "avg_dis_ore": round(avg_dis_ore, 1),
        "free_ev_kwh": round(free_ev_kwh, 2),
        "bat_dis_kwh": round(totals["bat_dis_kwh"], 2),
        "grid_buy_kwh": round(totals["grid_buy_kwh"], 2),
        "grid_buy_dkk": round(totals["grid_buy_dkk"], 2),
        "grid_charge_dkk": round(totals["grid_charge_dkk"], 2),
        "avoided_peak_dkk": round(totals["avoided_peak_dkk"], 2),
        "wear_cost_dkk": round(totals["wear_cost_dkk"], 2),
        "net_arbitrage_dkk": round(totals["net_arbitrage_dkk"], 2),
        "mode_minutes": totals["mode_minutes"],
    }

    return {
        "updated": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "active_mode": active_slot["m"] if active_slot else "idle",
        "active_reason": active_slot["r"] if active_slot else "no_data",
        "active_kw": active_slot["kw"] if active_slot else 0.0,
        "summary": summary,
        "ranges": {
            "grid": merge_ranges("grid"),
            "hold": merge_ranges("hold"),
            "solar": merge_ranges("solar"),
            "discharge": merge_ranges("discharge"),
        },
        "slots": slots_out,
    }


def bat_dis_slot_used(bat_dis_ac: List[float], idx: int) -> float:
    return bat_dis_ac[idx]


# ---------------------------------------------------------------------------
# Daily non-EV house consumption auto-learner (reads HA SQLite stats)
# ---------------------------------------------------------------------------
def learn_from_ha_db(profile_path: Path = PROFILE_PATH, db_path: Path = DB_PATH, days: int = 14) -> Dict[str, Any]:
    """Update house_profile.json using recent hourly SMA Home Manager stats
    minus EV charger meter reading (Wh -> kWh).
    """
    profile = load_house_profile(profile_path)
    if not db_path.exists():
        return profile

    since_ts = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).timestamp())
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        meta = {
            r["statistic_id"]: r["id"]
            for r in db.execute("SELECT id, statistic_id FROM statistics_meta")
        }

        def read_hourly_deltas(stat_id: str, scale: float = 1.0) -> Dict[int, float]:
            mid = meta.get(stat_id)
            if mid is None:
                return {}
            rows = db.execute(
                "SELECT start_ts, sum FROM statistics WHERE metadata_id = ? AND start_ts >= ? ORDER BY start_ts ASC",
                (mid, since_ts),
            ).fetchall()
            out: Dict[int, float] = {}
            prev = None
            for r in rows:
                if r["sum"] is None:
                    continue
                v = float(r["sum"])
                if prev is not None:
                    d = (v - prev) * scale
                    if 0.0 <= d <= 50.0:  # sanity cap
                        out[int(r["start_ts"])] = d
                prev = v
            return out

        grid_imp = read_hourly_deltas("sensor.sn_3012375391_metering_total_absorbed", 1.0)
        grid_exp = read_hourly_deltas("sensor.sn_3012375391_metering_total_yield", 1.0)
        pv_gen = read_hourly_deltas("sensor.sn_3012375391_pv_gen_meter", 1.0)
        bat_chg = read_hourly_deltas("sensor.sn_3012375391_battery_charge_total", 1.0)
        bat_dis = read_hourly_deltas("sensor.sn_3012375391_battery_discharge_total", 1.0)
        # IMPORTANT: SMA eCharger meter reading is in Wh! Scale by 1/1000 -> kWh
        ev_kwh = read_hourly_deltas("sensor.smaev_3023614148_charging_station_meter_reading", 0.001)
    finally:
        db.close()

    # Distribute logged dishwasher & washer runs into exact hourly buckets so
    # house_profile.json learns a pure "Basishus" curve without double-counting.
    def read_jsonl_hourly_kwh(jsonl_path: Path, default_dur_min: float) -> Dict[int, float]:
        out: Dict[int, float] = {}
        if not jsonl_path.exists():
            return out
        for line in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                kwh = float(rec.get("kwh") or rec.get("est_kwh") or 0.0)
                if kwh <= 0.0:
                    continue
                end_dt = _parse_iso_to_utc(str(rec["ts"]))
                dur_min = float(rec.get("duration_min") or default_dur_min)
                dur_min = max(10.0, min(600.0, dur_min))
                start_ts = end_dt.timestamp() - dur_min * 60.0
                end_ts = end_dt.timestamp()
                h_cur = int(start_ts // 3600) * 3600
                total_s = end_ts - start_ts
                while h_cur < end_ts:
                    ov = max(0.0, min(end_ts, h_cur + 3600.0) - max(start_ts, float(h_cur)))
                    if ov > 0.0:
                        out[h_cur] = out.get(h_cur, 0.0) + kwh * (ov / total_s)
                    h_cur += 3600
            except Exception:
                continue
        return out

    dw_hourly_kwh = read_jsonl_hourly_kwh(DW_HISTORY_PATH, 195.0)
    ws_hourly_kwh = read_jsonl_hourly_kwh(WS_HISTORY_PATH, 160.0)

    buckets: Dict[str, List[List[float]]] = {
        "weekday_winter_kw": [[] for _ in range(24)],
        "weekend_winter_kw": [[] for _ in range(24)],
        "weekday_summer_kw": [[] for _ in range(24)],
        "weekend_summer_kw": [[] for _ in range(24)],
    }
    valid_hours = 0
    for ts, imp in grid_imp.items():
        if ts not in grid_exp or ts not in pv_gen:
            continue
        app_kwh = dw_hourly_kwh.get(ts, 0.0) + ws_hourly_kwh.get(ts, 0.0)
        house = imp - grid_exp[ts] + pv_gen[ts] - bat_chg.get(ts, 0.0) + bat_dis.get(ts, 0.0) - ev_kwh.get(ts, 0.0) - app_kwh
        # Filter invalid/negative or unlogged EV spike hours
        if house < 0.05 or house > 6.0:
            continue
        dk = _utc_to_dk(dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc))
        is_we = dk.weekday() >= 5
        is_win = dk.month in (10, 11, 12, 1, 2, 3)
        key = f"{'weekend' if is_we else 'weekday'}_{'winter' if is_win else 'summer'}_kw"
        buckets[key][dk.hour].append(house)
        valid_hours += 1

    # Exponential moving average blend with existing baseline (so 1 odd day never ruins curve)
    alpha = 0.25
    for key, hrs in buckets.items():
        base = list(profile.get(key) or profile["default_kw"])
        for h in range(24):
            if len(hrs[h]) >= 2:
                avg_h = sum(hrs[h]) / len(hrs[h])
                base[h] = round((1.0 - alpha) * base[h] + alpha * avg_h, 3)
        profile[key] = base

    profile["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    profile["learned_days"] = int(profile.get("learned_days", 0)) + (1 if valid_hours >= 12 else 0)
    profile["last_learn_hours"] = valid_hours

    profile_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = profile_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    tmp.replace(profile_path)
    return profile


# ---------------------------------------------------------------------------
# Slot builder from Energi Data Service price list + Solcast + house profile
# ---------------------------------------------------------------------------
def build_slots(
    raw_prices: List[Dict[str, Any]],
    solcast_15m: Dict[int, float],
    profile: Dict[str, Any],
) -> List[Dict[str, Any]]:
    by_ts: Dict[int, float] = {}
    for entry in raw_prices:
        h = entry.get("hour") or entry.get("t") or entry.get("h")
        p = entry.get("price") if "price" in entry else (entry.get("p") if "p" in entry else None)
        if h is None or p is None:
            continue
        if isinstance(h, (int, float)):
            t_utc = dt.datetime.fromtimestamp(float(h), tz=dt.timezone.utc)
        else:
            t_utc = _parse_iso_to_utc(str(h))
        t_f = _floor_15(t_utc)
        by_ts[int(t_f.timestamp())] = float(p)

    # Auto-expand 60-min prices to 15-min slots if needed
    ts_sorted = sorted(by_ts.keys())
    if len(ts_sorted) >= 2 and (ts_sorted[1] - ts_sorted[0]) >= 3000:
        expanded: Dict[int, float] = {}
        for ts in ts_sorted:
            for m in (0, 15, 30, 45):
                expanded[ts + m * 60] = by_ts[ts]
        by_ts = expanded
        ts_sorted = sorted(by_ts.keys())

    slots: List[Dict[str, Any]] = []
    for ts in ts_sorted:
        utc_dt = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
        dk_dt = _utc_to_dk(utc_dt)
        slots.append({
            "ts": ts,
            "dk_dt": dk_dt,
            "label": dk_dt.strftime("%d/%m %H:%M"),
            "price_ore": by_ts[ts],
            "pv_kw": solcast_15m.get(ts, 0.0),
            "house_kw": predict_house_kw(profile, dk_dt),
        })
    return slots


def load_dishwasher_profile(path: Path = DW_PROFILE_PATH) -> Dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "default_kwh": 1.2,
        "programs": {
            "Automatic": {"avg_kwh": 1.2, "runs": 0, "seed_kwh": 1.2},
        },
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _norm_dw_program(program: str) -> str:
    p = (program or "").strip().lower()
    if p in ("auto", "automatic"):
        return "automatic"
    return p


def lookup_dishwasher_est(profile: Dict[str, Any], program: str) -> Tuple[float, int]:
    """Return (estimated_kwh, measured_runs) for program name (case-insensitive)."""
    programs = profile.get("programs") or {}
    prog_l = _norm_dw_program(program)
    for name, info in programs.items():
        if _norm_dw_program(name) == prog_l:
            est = float(info.get("avg_kwh", profile.get("default_kwh", 1.2)))
            runs = int(info.get("runs", 0))
            return max(0.1, min(5.0, est)), runs
    return float(profile.get("default_kwh", 1.2)), 0


def log_dishwasher_run(
    dw_payload: Dict[str, Any],
    profile_path: Path = DW_PROFILE_PATH,
    history_path: Path = DW_HISTORY_PATH,
) -> Dict[str, Any]:
    """Append a completed wash cycle to dishwasher_history.jsonl and update
    the per-program average in dishwasher_profile.json.
    """
    kwh = float(dw_payload.get("kwh") or 0.0)
    if kwh < 0.05 or kwh > 5.0:
        raise ValueError(f"Dishwasher kWh out of valid range: {kwh}")

    program = str(dw_payload.get("program") or "Unknown").strip() or "Unknown"
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _opt_float(val: Any) -> Optional[float]:
        try:
            f = float(val)
            return round(f, 3) if math.isfinite(f) else None
        except Exception:
            return None

    record = {
        "ts": now_iso,
        "program": program,
        "kwh": round(kwh, 3),
        "water_l": _opt_float(dw_payload.get("water_l")),
        "duration_min": _opt_float(dw_payload.get("duration_min")),
        "price_ore": _opt_float(dw_payload.get("price_ore")),
        "energy_forecast_pct": _opt_float(dw_payload.get("energy_forecast_pct")),
        "water_forecast_pct": _opt_float(dw_payload.get("water_forecast_pct")),
    }
    history_path.parent.mkdir(parents=True, exist_ok=True)
    with history_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    profile = load_dishwasher_profile(profile_path)
    programs = profile.setdefault("programs", {})
    match_key = next((k for k in programs if _norm_dw_program(k) == _norm_dw_program(program)), program)
    entry = programs.get(match_key) or {"avg_kwh": kwh, "runs": 0}
    runs = int(entry.get("runs", 0))
    old_avg = float(entry.get("avg_kwh", kwh))
    if runs == 0:
        new_avg = kwh
    elif runs < 10:
        new_avg = (old_avg * runs + kwh) / (runs + 1)
    else:
        new_avg = 0.8 * old_avg + 0.2 * kwh
    entry["avg_kwh"] = round(new_avg, 3)
    entry["runs"] = runs + 1
    entry["last_kwh"] = round(kwh, 3)
    entry["last_ts"] = now_iso
    programs[match_key] = entry
    profile["updated"] = now_iso

    profile_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = profile_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(profile_path)
    return record


def load_ev_profile(path: Path = EV_PROFILE_PATH) -> Dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "bands": {
            "cold": {"label": "<0°C", "eff": 0.86, "runs": 0},
            "cool": {"label": "0-8°C", "eff": 0.89, "runs": 0},
            "mild": {"label": ">8°C", "eff": 0.92, "runs": 0},
        },
        "pending_session": None,
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _ev_temp_band(temp_c: float) -> str:
    if temp_c < 0.0:
        return "cold"
    if temp_c <= 8.0:
        return "cool"
    return "mild"


def get_ev_efficiency(profile: Dict[str, Any], temp_c: float) -> float:
    band = _ev_temp_band(temp_c)
    b = (profile.get("bands") or {}).get(band) or {}
    default_eff = 0.86 if band == "cold" else (0.89 if band == "cool" else 0.92)
    eff = float(b.get("eff", default_eff))
    return max(0.75, min(0.96, eff))


def log_washer_run(
    ws_payload: Dict[str, Any],
    history_path: Path = WS_HISTORY_PATH,
) -> Dict[str, Any]:
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    def _opt_float(val: Any) -> Optional[float]:
        try:
            f = float(val)
            return round(f, 3) if math.isfinite(f) else None
        except Exception:
            return None
    record = {
        "ts": now_iso,
        "program": str(ws_payload.get("program") or "unknown").strip(),
        "temperature": str(ws_payload.get("temperature") or "unknown").strip(),
        "est_kwh": _opt_float(ws_payload.get("est_kwh")) or 0.75,
        "duration_min": _opt_float(ws_payload.get("duration_min")) or 160.0,
        "price_ore": _opt_float(ws_payload.get("price_ore")),
    }
    history_path.parent.mkdir(parents=True, exist_ok=True)
    with history_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def mark_ev_start(
    ev_payload: Dict[str, Any],
    profile_path: Path = EV_PROFILE_PATH,
) -> Dict[str, Any]:
    profile = load_ev_profile(profile_path)
    # Keep existing pending_session across brief multi-slot price pauses
    if profile.get("pending_session"):
        return profile["pending_session"]
    soc = float(ev_payload.get("soc") or 0.0)
    if soc <= 0.0 or soc >= 100.0:
        return profile
    pending = {
        "start_ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "start_soc": round(soc, 1),
        "start_kwh": round(float(ev_payload.get("session_kwh") or 0.0), 3),
        "temp_c": round(float(ev_payload.get("temp_c") or 5.0), 1),
        "precond": str(ev_payload.get("precond") or "off"),
    }
    profile["pending_session"] = pending
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = profile_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(profile_path)
    return pending


def log_ev_session(
    ev_payload: Dict[str, Any],
    profile_path: Path = EV_PROFILE_PATH,
    history_path: Path = EV_HISTORY_PATH,
) -> Optional[Dict[str, Any]]:
    profile = load_ev_profile(profile_path)
    pending = profile.get("pending_session")
    if not pending:
        return None
    raw_session_kwh = float(ev_payload.get("session_kwh") or 0.0)
    start_kwh = float(pending.get("start_kwh") or 0.0)
    session_kwh = (raw_session_kwh - start_kwh) if raw_session_kwh >= start_kwh else raw_session_kwh
    end_soc = float(ev_payload.get("end_soc") or 0.0)
    hv_max = float(ev_payload.get("hv_max_kwh") or 108.9)
    start_soc = float(pending.get("start_soc") or 0.0)
    dsoc = end_soc - start_soc
    profile["pending_session"] = None
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rec: Optional[Dict[str, Any]] = None
    # Only record clean meaningful sessions (>= 5 kWh and >= 4% SOC gain)
    if session_kwh >= 5.0 and dsoc >= 4.0:
        net_kwh = (dsoc / 100.0) * hv_max
        eff = net_kwh / session_kwh
        temp_c = float(ev_payload.get("temp_c") if ev_payload.get("temp_c") is not None else pending.get("temp_c", 5.0))
        if 0.72 <= eff <= 0.99:
            band = _ev_temp_band(temp_c)
            b = profile.setdefault("bands", {}).setdefault(band, {"eff": 0.89, "runs": 0})
            runs = int(b.get("runs", 0))
            old_eff = float(b.get("eff", eff))
            b["eff"] = round((old_eff * runs + eff) / (runs + 1) if runs < 10 else (0.8 * old_eff + 0.2 * eff), 4)
            b["runs"] = runs + 1
            b["last_eff"] = round(eff, 4)
            b["last_ts"] = now_iso
        rec = {
            "ts": now_iso,
            "start_ts": pending.get("start_ts"),
            "temp_c": round(temp_c, 1),
            "start_soc": round(start_soc, 1),
            "end_soc": round(end_soc, 1),
            "hv_max_kwh": round(hv_max, 2),
            "session_kwh": round(session_kwh, 3),
            "net_kwh": round(net_kwh, 3),
            "eff_pct": round(eff * 100.0, 1),
            "precond": str(pending.get("precond") or "off"),
        }
        history_path.parent.mkdir(parents=True, exist_ok=True)
        with history_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    profile["updated"] = now_iso
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = profile_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(profile_path)
    return rec


def main() -> None:
    parser = argparse.ArgumentParser(description="48h chronological home battery optimizer")
    parser.add_argument("--input-json", help="JSON payload string (from HA shell_command)")
    parser.add_argument("--input-file", help="Path to JSON payload file (for testing)")
    parser.add_argument("--solcast-file", default=str(SOLCAST_PATH))
    parser.add_argument("--profile-file", default=str(PROFILE_PATH))
    parser.add_argument("--output-file", default=str(OUT_PATH))
    parser.add_argument("--learn", action="store_true", help="Update house_profile.json from HA SQLite stats")
    parser.add_argument("--log-dishwasher", action="store_true", help="Log a completed dishwasher cycle and update average")
    parser.add_argument("--dw-json", help="JSON payload for --log-dishwasher")
    parser.add_argument("--log-washer", action="store_true", help="Log a completed washer cycle")
    parser.add_argument("--ws-json", help="JSON payload for --log-washer")
    parser.add_argument("--mark-ev-start", action="store_true", help="Record pending EV charging session start")
    parser.add_argument("--log-ev-session", action="store_true", help="Log completed EV charging session efficiency")
    parser.add_argument("--ev-json", help="JSON payload for --mark-ev-start / --log-ev-session")
    parser.add_argument("--print-summary", action="store_true")
    args = parser.parse_args()

    if args.log_dishwasher:
        raw_dw = args.dw_json if args.dw_json else sys.stdin.read()
        rec = log_dishwasher_run(json.loads(raw_dw))
        print(json.dumps(rec, ensure_ascii=False))
        return

    if args.log_washer:
        raw_ws = args.ws_json if args.ws_json else sys.stdin.read()
        rec = log_washer_run(json.loads(raw_ws))
        print(json.dumps(rec, ensure_ascii=False))
        return

    if args.mark_ev_start:
        raw_ev = args.ev_json if args.ev_json else sys.stdin.read()
        print(json.dumps(mark_ev_start(json.loads(raw_ev)), ensure_ascii=False))
        return

    if args.log_ev_session:
        raw_ev = args.ev_json if args.ev_json else sys.stdin.read()
        rec = log_ev_session(json.loads(raw_ev))
        print(json.dumps(rec, ensure_ascii=False))
        return

    profile_path = Path(args.profile_file)
    if args.learn:
        prof = learn_from_ha_db(profile_path=profile_path)
        print(f"Learned profile: {prof.get('last_learn_hours', 0)} valid hours")
        if not args.input_json and not args.input_file:
            return

    if args.input_file:
        payload = json.loads(Path(args.input_file).read_text(encoding="utf-8"))
    elif args.input_json:
        payload = json.loads(args.input_json)
    else:
        payload = json.loads(sys.stdin.read())

    now_str = payload.get("now")
    now_utc = _parse_iso_to_utc(now_str) if now_str else dt.datetime.now(dt.timezone.utc)
    raw_prices = payload.get("prices") or (payload.get("raw_today") or []) + (payload.get("raw_tomorrow") or [])
    ev_labels = set(payload.get("ev_reserved") or [])

    profile = load_house_profile(profile_path)
    solcast_15m = load_solcast_15m(Path(args.solcast_file))

    # Closed-loop read of rolling 12m marginal efficiency & real effective capacity
    default_eta = float(profile.get("efficiency", {}).get("round_trip_marginal_2026", 0.858))
    default_cap = 12.8
    if HEALTH_PATH.exists():
        try:
            hdata = json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
            r12_marg = hdata.get("rolling_12m", {}).get("marg_eff_pct")
            if r12_marg is not None:
                default_eta = max(0.70, min(0.95, float(r12_marg) / 100.0))
            eff_cap = hdata.get("totals", {}).get("effective_cap_kwh")
            if eff_cap is not None and 5.0 <= float(eff_cap) <= 30.0:
                default_cap = float(eff_cap)
        except Exception:
            pass

    if "solcast_override_15m" in payload:
        solcast_15m = {int(k): float(v) for k, v in payload["solcast_override_15m"].items()}

    slots = build_slots(raw_prices, solcast_15m, profile)
    if not slots:
        raise ValueError("No valid price slots supplied")

    # Track per-slot breakdown for unified 48h Loadplan (energy avg + 25A fuse peak)
    for s in slots:
        s["base_kw"] = s["house_kw"]
        s["dw_kw"] = 0.0
        s["dw_peak_kw"] = 0.0
        s["ws_kw"] = 0.0
        s["ws_peak_kw"] = 0.0

    # Apply planned Smart Opvask (or manual Miele timer) load & peak reservation
    dw_profile = load_dishwasher_profile(DW_PROFILE_PATH)
    dw_in = payload.get("dishwasher") or {}
    dw_prog = str(dw_in.get("program") or "Automatic").strip() or "Automatic"
    dw_est_kwh, dw_runs = lookup_dishwasher_est(dw_profile, dw_prog)
    dw_limit_w = float(dw_in.get("solar_limit_w") or 500.0)
    dw_limit_kw = max(0.1, dw_limit_w / 1000.0)
    dw_summary: Dict[str, Any] = {
        "active": False,
        "source": str(dw_in.get("source") or "none"),
        "program": dw_prog,
        "est_kwh": round(dw_est_kwh, 2),
        "runs": dw_runs,
        "solar_expected": False,
        "solar_limit_w": int(round(dw_limit_w)),
        "solar_peak_surplus_w": 0,
        "solar_first_hhmm": "",
        "backup_hhmm": "",
    }
    now_floor_ts = int(_floor_15(now_utc).timestamp())
    dw_dur_min = int(dw_in.get("duration_min") or 0)
    dw_dl_str = str(dw_in.get("deadline") or "").strip()
    dw_dl_utc: Optional[dt.datetime] = None
    if dw_dl_str and dw_summary["source"] != "manual":
        try:
            dw_dl_utc = _parse_iso_to_utc(dw_dl_str)
            dw_dl_ts = int(dw_dl_utc.timestamp())
            surplus_slots = 0
            peak_surplus_kw = 0.0
            first_surplus_slot: Optional[Dict[str, Any]] = None
            for s in slots:
                if now_floor_ts <= s["ts"] < dw_dl_ts:
                    surp = max(0.0, s["pv_kw"] - s["house_kw"])
                    if surp > peak_surplus_kw:
                        peak_surplus_kw = surp
                    if surp >= dw_limit_kw:
                        surplus_slots += 1
                        if first_surplus_slot is None:
                            first_surplus_slot = s
            dw_summary["solar_peak_surplus_w"] = int(round(peak_surplus_kw * 1000.0))
            if surplus_slots >= 2 and first_surplus_slot is not None:
                dw_summary["solar_expected"] = True
                dw_summary["solar_first_hhmm"] = first_surplus_slot["dk_dt"].strftime("%H:%M")
                dw_summary["solar_first_iso"] = first_surplus_slot["dk_dt"].isoformat()
            if dw_dur_min > 0:
                bk_dk = _utc_to_dk(dw_dl_utc - dt.timedelta(minutes=dw_dur_min))
                dk_today = _utc_to_dk(now_utc).date()
                dw_summary["backup_hhmm"] = bk_dk.strftime("%H:%M") if bk_dk.date() == dk_today else bk_dk.strftime("%d/%m %H:%M")
        except Exception:
            pass

    reserve_start = dw_summary.get("solar_first_iso") if (dw_summary["source"] != "manual" and dw_summary["solar_expected"]) else dw_in.get("start")
    if dw_in.get("active") and reserve_start and dw_dur_min > 0:
        try:
            dw_start_ts = int(_floor_15(_parse_iso_to_utc(str(reserve_start))).timestamp())
            dw_n_slots = max(1, int(math.ceil(dw_dur_min / 15.0)))
            dw_end_ts = dw_start_ts + dw_n_slots * 900
            extra_kw = dw_est_kwh / (dw_n_slots * SLOT_HOURS)
            applied = 0
            for s in slots:
                if dw_start_ts <= s["ts"] < dw_end_ts:
                    s["house_kw"] = s["house_kw"] + extra_kw
                    s["dw_kw"] = s["dw_kw"] + extra_kw
                    s["dw_peak_kw"] = max(s["dw_peak_kw"], 2.0)
                    applied += 1
            if applied > 0:
                dw_summary["active"] = True
                dw_summary["start"] = str(reserve_start)
                dw_summary["duration_min"] = dw_dur_min
                dw_summary["slots_applied"] = applied
        except Exception:
            pass

    # Apply planned Smart Vask (or manual AEG timer) load & peak reservation
    ws_in = payload.get("washer") or {}
    ws_prog = str(ws_in.get("program") or "cotton").strip() or "cotton"
    try:
        ws_est_kwh = max(0.1, min(5.0, float(ws_in.get("est_kwh") or 0.75)))
    except Exception:
        ws_est_kwh = 0.75
    ws_limit_w = float(ws_in.get("solar_limit_w") or 500.0)
    ws_limit_kw = max(0.1, ws_limit_w / 1000.0)
    ws_summary: Dict[str, Any] = {
        "active": False,
        "source": str(ws_in.get("source") or "none"),
        "program": ws_prog,
        "est_kwh": round(ws_est_kwh, 2),
        "solar_expected": False,
        "solar_limit_w": int(round(ws_limit_w)),
        "solar_peak_surplus_w": 0,
        "solar_first_hhmm": "",
        "backup_hhmm": "",
    }
    ws_dur_min = int(ws_in.get("duration_min") or 0)
    ws_dl_str = str(ws_in.get("deadline") or "").strip()
    if ws_dl_str and ws_summary["source"] != "manual":
        try:
            ws_dl_utc = _parse_iso_to_utc(ws_dl_str)
            ws_dl_ts = int(ws_dl_utc.timestamp())
            surplus_slots = 0
            peak_surplus_kw = 0.0
            first_surplus_slot = None
            for s in slots:
                if now_floor_ts <= s["ts"] < ws_dl_ts:
                    surp = max(0.0, s["pv_kw"] - s["house_kw"])
                    if surp > peak_surplus_kw:
                        peak_surplus_kw = surp
                    if surp >= ws_limit_kw:
                        surplus_slots += 1
                        if first_surplus_slot is None:
                            first_surplus_slot = s
            ws_summary["solar_peak_surplus_w"] = int(round(peak_surplus_kw * 1000.0))
            if surplus_slots >= 2 and first_surplus_slot is not None:
                ws_summary["solar_expected"] = True
                ws_summary["solar_first_hhmm"] = first_surplus_slot["dk_dt"].strftime("%H:%M")
                ws_summary["solar_first_iso"] = first_surplus_slot["dk_dt"].isoformat()
            if ws_dur_min > 0:
                bk_dk = _utc_to_dk(ws_dl_utc - dt.timedelta(minutes=ws_dur_min))
                dk_today_ws = _utc_to_dk(now_utc).date()
                ws_summary["backup_hhmm"] = bk_dk.strftime("%H:%M") if bk_dk.date() == dk_today_ws else bk_dk.strftime("%d/%m %H:%M")
        except Exception:
            pass

    ws_reserve_start = ws_summary.get("solar_first_iso") if (ws_summary["source"] != "manual" and ws_summary["solar_expected"]) else ws_in.get("start")
    if ws_in.get("active") and ws_reserve_start and ws_dur_min > 0:
        try:
            ws_start_ts = int(_floor_15(_parse_iso_to_utc(str(ws_reserve_start))).timestamp())
            ws_n_slots = max(1, int(math.ceil(ws_dur_min / 15.0)))
            ws_end_ts = ws_start_ts + ws_n_slots * 900
            ws_extra_kw = ws_est_kwh / (ws_n_slots * SLOT_HOURS)
            ws_applied = 0
            for s in slots:
                if ws_start_ts <= s["ts"] < ws_end_ts:
                    s["house_kw"] = s["house_kw"] + ws_extra_kw
                    s["ws_kw"] = s["ws_kw"] + ws_extra_kw
                    s["ws_peak_kw"] = max(s["ws_peak_kw"], 2.0)
                    ws_applied += 1
            if ws_applied > 0:
                ws_summary["active"] = True
                ws_summary["start"] = str(ws_reserve_start)
                ws_summary["duration_min"] = ws_dur_min
                ws_summary["slots_applied"] = ws_applied
        except Exception:
            pass

    # Weather-indexed EV AC->DC charging efficiency (learned in ev_charge_profile.json)
    ev_profile = load_ev_profile(EV_PROFILE_PATH)
    try:
        outdoor_temp_c = float(payload.get("outdoor_temp_c")) if payload.get("outdoor_temp_c") is not None else 5.0
    except Exception:
        outdoor_temp_c = 5.0
    ev_eff = get_ev_efficiency(ev_profile, outdoor_temp_c)
    try:
        ev_max_kw = min(15.4, max(1.4, float(payload.get("ev_max_kw") or 15.4)))
    except Exception:
        ev_max_kw = 15.4

    horizon_hours = 24 if int(payload.get("horizon_hours", 48)) <= 24 else 48
    if horizon_hours == 24:
        horizon_end_ts = int((_floor_15(now_utc) + dt.timedelta(hours=24)).timestamp())
        slots = [s for s in slots if s["ts"] < horizon_end_ts] or slots

    allow_grid_charge = bool(payload.get("allow_grid_charge", True))

    # Allow live SOH % override from HA directly
    soh_override = payload.get("soh_pct")
    if soh_override is not None and 50.0 <= float(soh_override) <= 105.0:
        cap_kwh = 12.8 * float(soh_override) / 100.0
    else:
        cap_kwh = float(payload.get("battery_cap_kwh", default_cap))

    plan = optimize_plan(
        slots_in=slots,
        now_utc=now_utc,
        battery_cap_kwh=cap_kwh,
        current_soc_pct=float(payload.get("soc", 25.0)),
        min_soc_pct=float(payload.get("min_soc", 25.0)),
        max_charge_kw=float(payload.get("max_charge_kw", 5.0)),
        max_discharge_kw=float(payload.get("max_discharge_kw", 8.0)),
        eta_rt=float(payload.get("eta_rt", default_eta)),
        wear_cost_ore=float(payload.get("wear_cost_ore", 117.8)),
        ev_reserved_labels=ev_labels,
        allow_grid_charge=allow_grid_charge,
        horizon_hours=horizon_hours,
    )

    # Always emit full 48h Solcast PV curve (today 00:00 -> tomorrow 24:00 DK local)
    # even before tomorrow's electricity prices are published around 13:00.
    dk_today = _utc_to_dk(now_utc).date()
    win_start_utc = _dk_local_naive_to_utc(dt.datetime.combine(dk_today, dt.time(0, 0)))
    win_end_utc = _dk_local_naive_to_utc(dt.datetime.combine(dk_today + dt.timedelta(days=2), dt.time(0, 0)))
    t_cur = win_start_utc
    solcast_48h: List[List[float]] = []
    tom_date = dk_today + dt.timedelta(days=1)
    sol_tom_kwh = 0.0
    while t_cur < win_end_utc:
        ts_k = int(t_cur.timestamp())
        kw = round(float(solcast_15m.get(ts_k, 0.0)), 3)
        solcast_48h.append([ts_k, kw])
        if _utc_to_dk(t_cur).date() == tom_date:
            sol_tom_kwh += kw * SLOT_HOURS
        t_cur += dt.timedelta(minutes=15)
    plan["solcast_48h"] = solcast_48h
    plan["summary"]["solar_forecast_tomorrow_kwh"] = round(sol_tom_kwh, 2)
    plan["summary"]["dishwasher"] = dw_summary
    plan["summary"]["washer"] = ws_summary
    plan["summary"]["ev_eff_pct"] = round(ev_eff * 100.0, 1)
    plan["summary"]["outdoor_temp_c"] = round(outdoor_temp_c, 1)

    # Build 48h hourly stacked Loadplan ([ts_hour, base_kw, dw_kw, ws_kw, ev_kw, bat_grid_kw, peak_kw])
    # preserving 15-min peak_kw (incl. ~2.0 kW heating spikes) for 25 A / 16 kW fuse visibility.
    slot_by_ts = {s["ts"]: s for s in slots}
    plan_by_ts = {p["t"]: p for p in plan["slots"]}
    hourly_buckets: Dict[int, Dict[str, Any]] = {}
    t_cur = win_start_utc
    while t_cur < win_end_utc:
        h_ts = int(t_cur.timestamp() // 3600) * 3600
        ts_k = int(t_cur.timestamp())
        s_obj = slot_by_ts.get(ts_k)
        p_obj = plan_by_ts.get(ts_k)
        base_kw = float(s_obj["base_kw"]) if s_obj else predict_house_kw(profile, _utc_to_dk(t_cur))
        dw_kw = float(s_obj["dw_kw"]) if s_obj else 0.0
        dw_pk = float(s_obj["dw_peak_kw"]) if s_obj else 0.0
        ws_kw = float(s_obj["ws_kw"]) if s_obj else 0.0
        ws_pk = float(s_obj["ws_peak_kw"]) if s_obj else 0.0
        is_ev = bool(s_obj and s_obj["label"] in ev_labels)
        ev_kw = max(0.0, min(ev_max_kw, 16.0 - base_kw - dw_pk - ws_pk)) if is_ev else 0.0
        bat_grid_kw = max(0.0, -float(p_obj["kw"])) if (p_obj and p_obj["m"] == "grid") else 0.0
        # 15-min peak includes appliance heating spikes (not averaged) for 25 A fuse check
        slot_peak_kw = base_kw + dw_pk + ws_pk + ev_kw + bat_grid_kw
        b = hourly_buckets.setdefault(h_ts, {"n": 0, "base": 0.0, "dw": 0.0, "ws": 0.0, "ev": 0.0, "bat": 0.0, "peak": 0.0})
        b["n"] += 1
        b["base"] += base_kw
        b["dw"] += dw_kw
        b["ws"] += ws_kw
        b["ev"] += ev_kw
        b["bat"] += bat_grid_kw
        if slot_peak_kw > b["peak"]:
            b["peak"] = slot_peak_kw
        t_cur += dt.timedelta(minutes=15)

    load_plan_48h: List[List[float]] = []
    lp_totals = {"base_kwh": 0.0, "dw_kwh": 0.0, "ws_kwh": 0.0, "ev_kwh": 0.0, "bat_kwh": 0.0, "max_peak_kw": 0.0}
    for h_ts in sorted(hourly_buckets.keys()):
        b = hourly_buckets[h_ts]
        n_q = max(1, b["n"])
        b_avg = b["base"] / n_q
        d_avg = b["dw"] / n_q
        w_avg = b["ws"] / n_q
        e_avg = b["ev"] / n_q
        g_avg = b["bat"] / n_q
        pk = b["peak"]
        load_plan_48h.append([h_ts, round(b_avg, 2), round(d_avg, 2), round(w_avg, 2), round(e_avg, 2), round(g_avg, 2), round(pk, 2)])
        lp_totals["base_kwh"] += b_avg
        lp_totals["dw_kwh"] += d_avg
        lp_totals["ws_kwh"] += w_avg
        lp_totals["ev_kwh"] += e_avg
        lp_totals["bat_kwh"] += g_avg
        if pk > lp_totals["max_peak_kw"]:
            lp_totals["max_peak_kw"] = pk

    plan["load_plan_48h"] = load_plan_48h
    plan["summary"]["load_plan"] = {
        "base_kwh": round(lp_totals["base_kwh"], 1),
        "dw_kwh": round(lp_totals["dw_kwh"], 2),
        "ws_kwh": round(lp_totals["ws_kwh"], 2),
        "ev_kwh": round(lp_totals["ev_kwh"], 1),
        "ev_net_kwh": round(lp_totals["ev_kwh"] * ev_eff, 1),
        "ev_eff_pct": round(ev_eff * 100.0, 1),
        "bat_grid_kwh": round(lp_totals["bat_kwh"], 2),
        "max_peak_kw": round(lp_totals["max_peak_kw"], 1),
        "fuse_kw": 16.0,
        "outdoor_temp_c": round(outdoor_temp_c, 1),
    }

    out_path = Path(args.output_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plan, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out_path)

    # Append compact 15-min planned-vs-actual snapshot for long-term evaluation
    try:
        dk_now = _utc_to_dk(_floor_15(now_utc))
        slot_lbl = dk_now.strftime("%d/%m %H:%M")
        # Deduplicate inside the same 15-min slot (slider changes etc.)
        last_slot = ""
        if EVAL_HISTORY_PATH.exists():
            with EVAL_HISTORY_PATH.open("rb") as fh:
                fh.seek(0, 2)
                sz = fh.tell()
                fh.seek(max(0, sz - 512))
                tail = fh.read().decode("utf-8", errors="ignore").strip().splitlines()
                if tail:
                    try:
                        last_slot = str(json.loads(tail[-1]).get("slot") or "")
                    except Exception:
                        last_slot = ""
        if slot_lbl != last_slot:
            active_s = next((x for x in plan["slots"] if x["l"] == slot_lbl), None)
            live_in = payload.get("live") or {}
            def _opt_int(k: str) -> Optional[int]:
                v = live_in.get(k)
                try:
                    return int(round(float(v))) if v is not None else None
                except Exception:
                    return None
            rec = {
                "ts": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "slot": slot_lbl,
                "mode": plan["active_mode"],
                "reason": plan["active_reason"],
                "plan_kw": plan["active_kw"],
                "soc": plan["summary"]["current_soc_pct"],
                "min_soc": plan["summary"]["min_soc_pct"],
                "price_ore": active_s["p"] if active_s else None,
                "fc_pv_kw": active_s["pv"] if active_s else None,
                "fc_load_kw": active_s["load"] if active_s else None,
                "live_pv_w": _opt_int("pv_w"),
                "live_bat_chg_w": _opt_int("bat_chg_w"),
                "live_bat_dis_w": _opt_int("bat_dis_w"),
                "live_imp_w": _opt_int("imp_w"),
                "live_exp_w": _opt_int("exp_w"),
                "live_ev_w": _opt_int("ev_w"),
                "wear_ore": plan["summary"]["wear_cost_ore"],
                "eta_rt": plan["summary"]["eta_rt"],
                "grid_chg_on": plan["summary"]["allow_grid_charge"],
                "pred_arb_dkk": plan["summary"]["net_arbitrage_dkk"],
                "dw_on": bool(dw_summary.get("active", False)),
                "ws_on": bool(ws_summary.get("active", False)),
            }
            EVAL_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            with EVAL_HISTORY_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
    except Exception:
        pass

    if args.print_summary:
        print(json.dumps({
            "active_mode": plan["active_mode"],
            "active_reason": plan["active_reason"],
            "summary": plan["summary"],
            "ranges": plan["ranges"],
        }, indent=2, ensure_ascii=False))
    else:
        print(f"Wrote {out_path}: {len(plan['slots'])} slots, {out_path.stat().st_size} bytes, active={plan['active_mode']}")


if __name__ == "__main__":
    main()
