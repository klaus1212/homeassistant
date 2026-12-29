#!/usr/bin/env python3
"""Incrementally updates www/el_historik_monthly.json from Home Assistant's
SQLite long-term statistics table, scanning ONLY rows newer than `locked_through`
(so it takes a few milliseconds even on a DS218play).

Pure Python stdlib — no extra packages required.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parent.parent
DB_PATH = CONFIG_DIR / "home-assistant_v2.db"
JSON_PATH = CONFIG_DIR / "www" / "el_historik_monthly.json"
DAILY_JSON_PATH = CONFIG_DIR / "www" / "el_historik_daily.json"


def _last_sunday(year: int, month: int) -> dt.date:
    if month == 12:
        last_day = dt.date(year, 12, 31)
    else:
        last_day = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    # weekday(): Monday=0 ... Sunday=6
    return last_day - dt.timedelta(days=(last_day.weekday() + 1) % 7)


def _dk_offset_hours(utc_dt: dt.datetime) -> int:
    """Denmark CET (+1) / CEST (+2): last Sunday of Mar 01:00 UTC to last Sunday of Oct 01:00 UTC."""
    y = utc_dt.year
    dst_start = dt.datetime.combine(_last_sunday(y, 3), dt.time(1, 0), tzinfo=dt.timezone.utc)
    dst_end = dt.datetime.combine(_last_sunday(y, 10), dt.time(1, 0), tzinfo=dt.timezone.utc)
    return 2 if dst_start <= utc_dt < dst_end else 1


SUM_SENSORS = {
    "imp_dkk": "sensor.elektricitet_total_import_omkostning",
    "exp_dkk": "sensor.elektricitet_total_eksport_indtaegt",
    "self_kwh": "sensor.elektricitet_total_egenforbrug",
    "self_dkk": "sensor.elektricitet_total_egenforbrug_besparelse",
}
PRICE_SENSORS = {
    "imp": "sensor.import_pris_historik",
    "exp": "sensor.eksport_pris_historik",
}


def next_month_start_ts(ym: str) -> int:
    y, m = map(int, ym.split("-"))
    if m == 12:
        y, m = y + 1, 1
    else:
        m += 1
    # Midnight local DK time on the 1st of month -> UTC timestamp
    naive_utc_guess = dt.datetime(y, m, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
    offset = _dk_offset_hours(naive_utc_guess - dt.timedelta(hours=1))
    return int((naive_utc_guess - dt.timedelta(hours=offset)).timestamp())


def ym_from_ts(ts: float) -> str:
    utc_dt = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
    local_dt = utc_dt + dt.timedelta(hours=_dk_offset_hours(utc_dt))
    return local_dt.strftime("%Y-%m")


def main() -> None:
    if not JSON_PATH.exists():
        raise FileNotFoundError(f"Missing baseline file: {JSON_PATH}")

    data = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    locked_through = data["locked_through"]
    base_months = [m for m in data["months"] if m["m"] <= locked_through]

    # Cumulative baseline at the end of locked_through
    base_cum_imp = base_months[-1]["cum_imp_dkk"] if base_months else 0.0
    base_cum_exp = base_months[-1]["cum_exp_dkk"] if base_months else 0.0
    base_cum_self = base_months[-1]["cum_self_dkk"] if base_months else 0.0

    since_ts = next_month_start_ts(locked_through)
    # Grab 1 row right before since_ts for exact baseline deltas
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row

    try:
        meta = {
            r["statistic_id"]: r["id"]
            for r in db.execute("SELECT id, statistic_id FROM statistics_meta")
        }

        month_econ: dict[str, dict[str, float]] = {}

        def ensure_econ(ym: str) -> dict[str, float]:
            return month_econ.setdefault(
                ym,
                {"imp_dkk": 0.0, "exp_dkk": 0.0, "self_kwh": 0.0, "self_dkk": 0.0},
            )

        for key, stat_id in SUM_SENSORS.items():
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
                if delta >= 0:
                    ensure_econ(ym_from_ts(r["start_ts"]))[key] += delta

        month_price: dict[str, dict[str, list[float]]] = {}

        for key, stat_id in PRICE_SENSORS.items():
            mid = meta.get(stat_id)
            if mid is None:
                continue
            rows = db.execute(
                "SELECT start_ts, mean, min, max FROM statistics WHERE metadata_id = ? AND start_ts >= ? ORDER BY start_ts ASC",
                (mid, since_ts),
            ).fetchall()
            for r in rows:
                ym = ym_from_ts(r["start_ts"])
                bucket = month_price.setdefault(
                    ym,
                    {
                        "imp_mean": [], "imp_min": [], "imp_max": [],
                        "exp_mean": [], "exp_min": [], "exp_max": [],
                    },
                )
                if r["mean"] is not None:
                    bucket[f"{key}_mean"].append(float(r["mean"]))
                if r["min"] is not None:
                    bucket[f"{key}_min"].append(float(r["min"]))
                if r["max"] is not None:
                    bucket[f"{key}_max"].append(float(r["max"]))
    finally:
        db.close()

    new_yms = sorted(set(month_econ.keys()) | set(month_price.keys()))
    c_imp, c_exp, c_self = base_cum_imp, base_cum_exp, base_cum_self
    new_months = []
    for ym in new_yms:
        e = month_econ.get(ym, {"imp_dkk": 0.0, "exp_dkk": 0.0, "self_kwh": 0.0, "self_dkk": 0.0})
        p = month_price.get(ym, {})
        c_imp += e["imp_dkk"]
        c_exp += e["exp_dkk"]
        c_self += e["self_dkk"]
        imp_means = p.get("imp_mean", [])
        exp_means = p.get("exp_mean", [])
        new_months.append({
            "m": ym,
            "imp_dkk": round(e["imp_dkk"], 2),
            "exp_dkk": round(e["exp_dkk"], 2),
            "self_dkk": round(e["self_dkk"], 2),
            "net_dkk": round(e["imp_dkk"] - e["exp_dkk"], 2),
            "imp_kwh": 0.0,
            "exp_kwh": 0.0,
            "self_kwh": round(e["self_kwh"], 2),
            "cum_imp_dkk": round(c_imp, 2),
            "cum_exp_dkk": round(c_exp, 2),
            "cum_self_dkk": round(c_self, 2),
            "imp_ore": round(sum(imp_means) / len(imp_means), 1) if imp_means else 0.0,
            "imp_min": round(min(p.get("imp_min", [0.0])), 1) if p.get("imp_min") else 0.0,
            "imp_max": round(max(p.get("imp_max", [0.0])), 1) if p.get("imp_max") else 0.0,
            "exp_ore": round(sum(exp_means) / len(exp_means), 1) if exp_means else 0.0,
            "exp_min": round(min(p.get("exp_min", [0.0])), 1) if p.get("exp_min") else 0.0,
            "exp_max": round(max(p.get("exp_max", [0.0])), 1) if p.get("exp_max") else 0.0,
        })

    all_months = base_months + new_months
    out = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "locked_through": locked_through,
        "totals": {
            "imp_dkk": round(sum(x["imp_dkk"] for x in all_months), 2),
            "exp_dkk": round(sum(x["exp_dkk"] for x in all_months), 2),
            "self_dkk": round(sum(x["self_dkk"] for x in all_months), 2),
            "net_dkk": round(sum(x["net_dkk"] for x in all_months), 2),
            "imp_kwh": round(sum(x["imp_kwh"] for x in all_months), 2),
            "exp_kwh": round(sum(x["exp_kwh"] for x in all_months), 2),
            "self_kwh": round(sum(x["self_kwh"] for x in all_months), 2),
        },
        "months": all_months,
    }

    tmp = JSON_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    tmp.replace(JSON_PATH)
    print(f"Updated {JSON_PATH}: {len(all_months)} months, {JSON_PATH.stat().st_size} bytes")

    # Incrementally update el_historik_daily.json for months > locked_through
    if DAILY_JSON_PATH.exists():
        daily_data = json.loads(DAILY_JSON_PATH.read_text(encoding="utf-8"))
        daily_months = daily_data.get("months") or {}
    else:
        daily_months = {}

    daily_sensors = {
        "imp": "sensor.elektricitet_total_import_omkostning",
        "exp": "sensor.elektricitet_total_eksport_indtaegt",
        "self": "sensor.elektricitet_total_egenforbrug_besparelse",
        "ev": "sensor.elbil_total_omkostning",
        "ev_sol": "sensor.elbil_total_sol_vaerdi",
    }
    daily_totals = {}
    db2 = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    db2.row_factory = sqlite3.Row
    try:
        meta2 = {
            r["statistic_id"]: r["id"]
            for r in db2.execute("SELECT id, statistic_id FROM statistics_meta")
        }
        for key, stat_id in daily_sensors.items():
            mid = meta2.get(stat_id)
            if mid is None:
                continue
            prev_row = db2.execute(
                "SELECT sum FROM statistics WHERE metadata_id = ? AND start_ts < ? ORDER BY start_ts DESC LIMIT 1",
                (mid, since_ts),
            ).fetchone()
            prev_sum = float(prev_row["sum"]) if prev_row and prev_row["sum"] is not None else 0.0
            rows = db2.execute(
                "SELECT start_ts, sum FROM statistics WHERE metadata_id = ? AND start_ts >= ? ORDER BY start_ts ASC",
                (mid, since_ts),
            ).fetchall()
            for r in rows:
                if r["sum"] is None:
                    continue
                val = float(r["sum"])
                delta = val - prev_sum
                prev_sum = val
                if delta >= 0:
                    utc_dt = dt.datetime.fromtimestamp(r["start_ts"], tz=dt.timezone.utc)
                    local_dt = utc_dt + dt.timedelta(hours=_dk_offset_hours(utc_dt))
                    ymd = local_dt.strftime("%Y-%m-%d")
                    b = daily_totals.setdefault(ymd, {"imp": 0.0, "exp": 0.0, "self": 0.0, "ev": 0.0, "ev_sol": 0.0})
                    b[key] += delta
    finally:
        db2.close()

    by_ym = {}
    for ymd in sorted(daily_totals.keys()):
        ym = ymd[:7]
        day = int(ymd[8:10])
        v = daily_totals[ymd]
        ev_val = round(v["ev"], 2)
        ev_sol_val = round(v["ev_sol"], 2)
        prev_arr = daily_months.get(ym) or []
        prev_row = next((row for row in prev_arr if int(row[0]) == day), None)
        # Preserve backfilled Nov/Dec 1-29 EV grid/solar values from before grid-only split started
        if ymd < "2026-12-30" and prev_row is not None:
            if len(prev_row) >= 5:
                ev_val = float(prev_row[4])
            if len(prev_row) >= 6:
                ev_sol_val = float(prev_row[5])
        by_ym.setdefault(ym, []).append([day, round(v["imp"], 2), round(v["exp"], 2), round(v["self"], 2), ev_val, ev_sol_val])
    for ym, arr in by_ym.items():
        daily_months[ym] = arr

    daily_out = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "months": daily_months,
    }
    dtmp = DAILY_JSON_PATH.with_suffix(".json.tmp")
    dtmp.write_text(json.dumps(daily_out, separators=(",", ":")), encoding="utf-8")
    dtmp.replace(DAILY_JSON_PATH)
    print(f"Updated {DAILY_JSON_PATH}: {len(daily_months)} months, {DAILY_JSON_PATH.stat().st_size} bytes")


if __name__ == "__main__":
    main()
