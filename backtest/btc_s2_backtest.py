#!/usr/bin/env python3
"""Research-only BTCUSDT 1H daily-S2 reversal event study."""
from __future__ import annotations
import argparse, json, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
import requests

API = "https://data-api.binance.vision/api/v3/klines"
LIMIT = 1000
HORIZONS = (24, 48, 72)

def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    rs = gain / loss.replace(0, float("nan"))
    return 100 - 100 / (1 + rs)

def download(symbol, start_ms, end_ms):
    session = requests.Session()
    rows, cursor = [], start_ms
    while cursor < end_ms:
        response = session.get(API, params={
            "symbol": symbol, "interval": "1h", "startTime": cursor,
            "endTime": end_ms, "limit": LIMIT
        }, timeout=30)
        response.raise_for_status()
        batch = response.json()
        if not batch:
            break
        rows.extend(batch)
        next_cursor = int(batch[-1][0]) + 1
        if next_cursor <= cursor:
            raise RuntimeError("Binance pagination cursor did not advance")
        cursor = next_cursor
        if len(batch) < LIMIT:
            break
        time.sleep(0.08)
    if not rows:
        raise RuntimeError("Binance returned no candles")
    cols = ["open_time","open","high","low","close","volume","close_time",
            "quote_volume","trades","taker_base","taker_quote","ignore"]
    frame = pd.DataFrame(rows, columns=cols).drop_duplicates("open_time")
    frame["timestamp"] = pd.to_datetime(frame.open_time, unit="ms", utc=True)
    for col in ("open","high","low","close","volume"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    # Exclude the currently forming candle.
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    frame = frame[pd.to_numeric(frame.close_time) < now_ms]
    return frame.set_index("timestamp")[["open","high","low","close","volume"]].sort_index()

def prepare(hourly):
    daily = hourly.resample("1D", label="left", closed="left").agg(
        high=("high","max"), low=("low","min"), close=("close","last")
    ).dropna()
    prev = daily[["high","low","close"]].shift(1)
    pp = (prev.high + prev.low + prev.close) / 3
    daily["s2"] = pp - (prev.high - prev.low)
    out = hourly.copy()
    out["s2"] = out.index.floor("D").map(daily.s2)
    out["rsi14"] = rsi(out.close)
    out["signal"] = (out.low <= out.s2) & (out.close > out.s2)
    out["rsi_confirmed"] = (out.rsi14 < 40) & (out.rsi14 > out.rsi14.shift(1))
    return out

def evaluate(data, target):
    events = []
    indices = list(data.index[data.signal.fillna(False)])
    for ts in indices:
        i = data.index.get_loc(ts)
        entry_i = i + 1
        if entry_i >= len(data):
            continue
        entry = float(data.iloc[entry_i].open)
        rec = {
            "signal_time_utc": ts.isoformat(),
            "entry_time_utc": data.index[entry_i].isoformat(),
            "signal_close": float(data.iloc[i].close),
            "s2": float(data.iloc[i].s2),
            "entry_price": entry,
            "target_price": entry + target,
            "rsi14": None if pd.isna(data.iloc[i].rsi14) else round(float(data.iloc[i].rsi14), 2),
            "rsi_confirmed": bool(data.iloc[i].rsi_confirmed),
        }
        for h in HORIZONS:
            future = data.iloc[entry_i:entry_i+h]
            if len(future) < h:
                rec[f"target_hit_{h}h"] = None
                rec[f"mfe_{h}h_points"] = None
                rec[f"mae_{h}h_points"] = None
            else:
                rec[f"target_hit_{h}h"] = bool((future.high >= entry + target).any())
                rec[f"mfe_{h}h_points"] = round(float(future.high.max() - entry), 2)
                rec[f"mae_{h}h_points"] = round(float(future.low.min() - entry), 2)
        events.append(rec)
    return pd.DataFrame(events)

def make_summary(trades):
    rows = []
    groups = [("All S2 reversals", trades),
              ("RSI-confirmed (RSI<40 and rising)", trades[trades.rsi_confirmed] if not trades.empty else trades)]
    for name, group in groups:
        for h in HORIZONS:
            col = f"target_hit_{h}h"
            vals = group[col].dropna() if not group.empty else pd.Series(dtype=bool)
            rows.append({
                "setup": name, "horizon_hours": h, "completed_events": int(len(vals)),
                "target_hits": int(vals.sum()) if len(vals) else 0,
                "target_hit_rate_pct": round(float(vals.mean()*100), 2) if len(vals) else None,
                "avg_mfe_points": round(float(group[f"mfe_{h}h_points"].dropna().mean()), 2) if not group.empty and group[f"mfe_{h}h_points"].notna().any() else None,
                "avg_mae_points": round(float(group[f"mae_{h}h_points"].dropna().mean()), 2) if not group.empty and group[f"mae_{h}h_points"].notna().any() else None,
            })
    return pd.DataFrame(rows)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2021-11-29")
    p.add_argument("--target", type=float, default=500.0)
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--out", default="output")
    a = p.parse_args()
    start = datetime.strptime(a.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    # Include one warm-up day before the requested period for the first valid daily S2.
    start_ms = int((start - timedelta(days=2)).timestamp()*1000)
    end_ms = int(datetime.now(timezone.utc).timestamp()*1000)
    outdir = Path(a.out); outdir.mkdir(parents=True, exist_ok=True)
    candles = download(a.symbol, start_ms, end_ms)
    data = prepare(candles)
    data = data[data.index >= start]
    trades = evaluate(data, a.target)
    summary = make_summary(trades)
    trades.to_csv(outdir/"btc_s2_trades.csv", index=False)
    summary.to_csv(outdir/"btc_s2_summary.csv", index=False)
    if not trades.empty:
        annual = trades.copy()
        annual["year"] = pd.to_datetime(annual.entry_time_utc, utc=True).dt.year
        annual.groupby("year").agg(
            signals=("entry_price","size"),
            rsi_confirmed=("rsi_confirmed","sum"),
            hit_24h=("target_hit_24h","mean"),
            hit_48h=("target_hit_48h","mean"),
            hit_72h=("target_hit_72h","mean"),
            avg_mfe_72h=("mfe_72h_points","mean"),
            avg_mae_72h=("mae_72h_points","mean")
        ).mul(pd.Series({"signals":1,"rsi_confirmed":1,"hit_24h":100,"hit_48h":100,"hit_72h":100,"avg_mfe_72h":1,"avg_mae_72h":1}), axis=1).round(2).to_csv(outdir/"btc_s2_annual.csv")
    else:
        pd.DataFrame().to_csv(outdir/"btc_s2_annual.csv", index=False)
    meta = {
        "symbol": a.symbol, "interval": "1h", "start_utc": start.isoformat(),
        "data_through_utc": candles.index.max().isoformat(),
        "target_points_usd": a.target, "candle_count": int(len(data)),
        "signal_count": int(len(trades)),
        "method": "Previous completed UTC daily classic floor-pivot S2; low touches S2 and candle closes above; entry next 1H open.",
        "limitations": ["No stop-loss", "No fees/slippage", "Overlapping events allowed", "Event study, not portfolio-equity backtest"]
    }
    (outdir/"metadata.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))
    print(summary.to_string(index=False) if not summary.empty else "No qualifying S2 reversals")

if __name__ == "__main__":
    main()
