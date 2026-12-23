#!/usr/bin/env python3
"""Incrementally updates www/battery_health.json from Home Assistant SQLite
statistics (battery_charge_total, battery_discharge_total, and optional live
SOH % passed via --soh), scanning ONLY rows newer than `locked_through`.

Pure Python 3.8 stdlib — safe for Synology DS218play.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

CONFIG_DIR = Path(__file__).resolve().parent.parent
DB_PATH = CONFIG_DIR / "home-assistant_v2.db"
HEALTH_PATH = CONFIG_DIR / "www" / "battery_health.json"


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


def _next_month_start_ts(ym: str) -> int:
    y, m = map(int, ym.split("-"))
    if m == 12:
        y, m = y + 1, 1
    else:
        m += 1
    naive_utc_guess = dt.datetime(y, m, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
    off = _dk_offset_hours(naive_utc_guess - dt.timedelta(hours=1))
    return int((naive_utc_guess - dt.timedelta(hours=off)).timestamp())


def _ym_from_ts(ts: float) -> str:
    utc_dt = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
    return (utc_dt + dt.timedelta(hours=_dk_offset_hours(utc_dt))).strftime("%Y-%m")


def _date_from_ts(ts: float) -> str:
    utc_dt = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
    return (utc_dt + dt.timedelta(hours=_dk_offset_hours(utc_dt))).strftime("%Y-%m-%d")


def _linreg(pts: List[Tuple[float, float]]) -> Optional[Dict[str, float]]:
    if len(pts) < 3:
        return None
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    if sxx < 1e-6:
        return None
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pts)
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((p[1] - my) ** 2 for p in pts)
    ss_res = sum((p[1] - (slope * p[0] + intercept)) ** 2 for p in pts)
    return {
        "eta_pct": round(slope * 100.0, 1),
        "standby_kwh_day": round(-intercept, 2),
        "r2": round(1.0 - ss_res / ss_tot, 3) if ss_tot > 0 else 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Update www/battery_health.json nightly")
    parser.add_argument("--soh", type=float, default=None, help="Live SMA battery_capacity_total SOH %")
    args = parser.parse_args()

    if not HEALTH_PATH.exists():
        raise FileNotFoundError(f"Missing baseline file: {HEALTH_PATH}")

    data = json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
    locked = data["locked_through"]
    cap_post = float(data["hardware"]["total_kwh"])
    base_months = [m for m in data["months"] if m["m"] <= locked]
    since_ts = _next_month_start_ts(locked)

    month_acc: Dict[str, Dict[str, object]] = {}

    def ensure_m(ym: str) -> Dict[str, object]:
        return month_acc.setdefault(ym, {"chg": 0.0, "dis": 0.0, "dates": set()})

    if DB_PATH.exists():
        db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            meta = {
                r["statistic_id"]: r["id"]
                for r in db.execute("SELECT id, statistic_id FROM statistics_meta")
            }
            for key, stat_id in (
                ("chg", "sensor.sn_3012375391_battery_charge_total"),
                ("dis", "sensor.sn_3012375391_battery_discharge_total"),
            ):
                mid = meta.get(stat_id)
                if mid is None:
                    continue
                prev_row = db.execute(
                    "SELECT sum FROM statistics WHERE metadata_id = ? AND start_ts < ? ORDER BY start_ts DESC LIMIT 1",
                    (mid, since_ts),
                ).fetchone()
                prev_sum = float(prev_row["sum"]) if prev_row and prev_row["sum"] is not None else 0.0

                rows = db.execute(
                    "SELECT start_ts, sum FROM statistics WHERE metadata_id = ? AND start_ts >= ? ORDER BY start_ts ASC",
                    (mid, since_ts),
                ).fetchall()
                for r in rows:
                    if r["sum"] is None:
                        continue
                    val = float(r["sum"])
                    delta = val - prev_sum
                    prev_sum = val
                    if 0.0 <= delta <= 50.0:
                        b = ensure_m(_ym_from_ts(r["start_ts"]))
                        b[key] = float(b[key]) + delta  # type: ignore[arg-type]
                        b["dates"].add(_date_from_ts(r["start_ts"]))  # type: ignore[attr-defined]
        finally:
            db.close()

    # Build new months after locked_through
    new_months = []
    for ym in sorted(month_acc.keys()):
        b = month_acc[ym]
        chg = float(b["chg"])
        dis = float(b["dis"])
        days = max(1, len(b["dates"]))  # type: ignore[arg-type]
        new_months.append({
            "m": ym,
            "chg_kwh": round(chg, 1),
            "dis_kwh": round(dis, 1),
            "loss_kwh": round(chg - dis, 1),
            "days": days,
            "cap_kwh": cap_post,
            "cycles": round(dis / cap_post, 1),
            "raw_eff_pct": round(dis / chg * 100.0, 1) if chg > 0 else None,
            "roll12_raw_eff_pct": None,
            "roll12_marg_eff_pct": None,
            "usable_swing_kwh": None,
            "soh_pct": None,
        })

    all_months = base_months + new_months

    # Recompute rolling 12m efficiency on every month (fast: ~45-100 rows)
    for idx, m_obj in enumerate(all_months):
        win = all_months[max(0, idx - 11) : idx + 1]
        wc = sum(float(x["chg_kwh"]) for x in win)
        wd = sum(float(x["dis_kwh"]) for x in win)
        m_obj["roll12_raw_eff_pct"] = round(wd / wc * 100.0, 1) if wc > 0 else None
        pts = [
            (float(x["chg_kwh"]) / int(x["days"]), float(x["dis_kwh"]) / int(x["days"]))
            for x in win
            if int(x["days"]) >= 15 and float(x["chg_kwh"]) > 20.0
        ]
        reg = _linreg(pts)
        m_obj["roll12_marg_eff_pct"] = reg["eta_pct"] if reg else None

    # Recompute annual totals
    by_year: Dict[str, List[Dict[str, object]]] = {}
    for m_obj in all_months:
        ys = str(m_obj["m"])[:4]
        by_year.setdefault(ys, []).append(m_obj)

    years_out = []
    for ys in sorted(by_year.keys()):
        ms = by_year[ys]
        chg = sum(float(x["chg_kwh"]) for x in ms)
        dis = sum(float(x["dis_kwh"]) for x in ms)
        days = sum(int(x["days"]) for x in ms)
        cyc = sum(float(x["cycles"]) for x in ms)
        pts = [
            (float(x["chg_kwh"]) / int(x["days"]), float(x["dis_kwh"]) / int(x["days"]))
            for x in ms
            if int(x["days"]) >= 15 and float(x["chg_kwh"]) > 20.0
        ]
        reg = _linreg(pts)
        years_out.append({
            "y": ys,
            "chg_kwh": round(chg, 1),
            "dis_kwh": round(dis, 1),
            "loss_kwh": round(chg - dis, 1),
            "days": days,
            "cycles": round(cyc, 1),
            "raw_eff_pct": round(dis / chg * 100.0, 1) if chg > 0 else None,
            "marg_eff_pct": reg["eta_pct"] if reg else None,
            "standby_kwh_day": reg["standby_kwh_day"] if reg else None,
            "r2": reg["r2"] if reg else None,
        })

    # Totals & pre/post expansion module throughput
    total_chg = sum(float(x["chg_kwh"]) for x in all_months)
    total_dis = sum(float(x["dis_kwh"]) for x in all_months)
    total_cycles = sum(float(x["cycles"]) for x in all_months)
    pre_cycles = float(data["totals"]["cycles_pre_expansion"])
    post_cycles = max(0.0, total_cycles - pre_cycles)
    pre_dis = pre_cycles * float(data["hardware"]["modules_original"]["total_kwh"])
    post_dis = max(0.0, total_dis - pre_dis)

    # Log live SOH % once per day (if valid)
    soh_log = list(data.get("soh_log") or [])
    latest_soh = float(data["totals"].get("latest_soh_pct") or 93.0)
    if args.soh is not None and 50.0 <= args.soh <= 105.0:
        latest_soh = round(args.soh, 1)
        today_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        if soh_log and soh_log[-1].get("d") == today_str:
            soh_log[-1]["soh_pct"] = latest_soh
            soh_log[-1]["cycles"] = round(total_cycles, 1)
        else:
            soh_log.append({
                "d": today_str,
                "soh_pct": latest_soh,
                "cycles": round(total_cycles, 1),
                "source": "SMA battery_capacity_total",
            })
        # Stamp latest month SOH too
        if all_months:
            all_months[-1]["soh_pct"] = latest_soh

    # Rolling 12m summary
    last12 = all_months[-12:]
    r12_chg = sum(float(x["chg_kwh"]) for x in last12)
    r12_dis = sum(float(x["dis_kwh"]) for x in last12)
    r12_pts = [
        (float(x["chg_kwh"]) / int(x["days"]), float(x["dis_kwh"]) / int(x["days"]))
        for x in last12
        if int(x["days"]) >= 15 and float(x["chg_kwh"]) > 20.0
    ]
    r12_reg = _linreg(r12_pts)

    data["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["totals"] = {
        "chg_kwh": round(total_chg, 1),
        "dis_kwh": round(total_dis, 1),
        "loss_kwh": round(total_chg - total_dis, 1),
        "raw_eff_pct": round(total_dis / total_chg * 100.0, 1) if total_chg > 0 else 70.0,
        "cycles_total": round(total_cycles, 1),
        "cycles_pre_expansion": round(pre_cycles, 1),
        "cycles_post_expansion": round(post_cycles, 1),
        "orig_module_dis_kwh": round(pre_dis / 3.0 + post_dis / 5.0, 1),
        "new_module_dis_kwh": round(post_dis / 5.0, 1),
        "latest_soh_pct": latest_soh,
        "effective_cap_kwh": round(cap_post * latest_soh / 100.0, 2),
    }
    data["rolling_12m"] = {
        "chg_kwh": round(r12_chg, 1),
        "dis_kwh": round(r12_dis, 1),
        "raw_eff_pct": round(r12_dis / r12_chg * 100.0, 1) if r12_chg > 0 else 78.0,
        "marg_eff_pct": r12_reg["eta_pct"] if r12_reg else 87.0,
        "standby_kwh_day": r12_reg["standby_kwh_day"] if r12_reg else 0.47,
        "r2": r12_reg["r2"] if r12_reg else None,
    }
    data["soh_log"] = soh_log
    data["years"] = years_out
    data["months"] = all_months

    tmp = HEALTH_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(HEALTH_PATH)
    print(f"Updated {HEALTH_PATH}: {len(all_months)} months, cycles={total_cycles:.1f}, SOH={latest_soh}%, r12_marg={data['rolling_12m']['marg_eff_pct']}%")


if __name__ == "__main__":
    main()
