#!/usr/bin/env python3
"""BTCUSDT 1H S2 reversal portfolio-style simulation. Research only."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from btc_s2_backtest import download, prepare

HORIZON_HOURS = 72
FIXED_STOPS = (250.0, 500.0, 750.0)


def add_daily_atr(hourly: pd.DataFrame) -> pd.DataFrame:
    """Attach the previous completed UTC daily ATR(14), avoiding look-ahead."""
    daily = hourly.resample("1D", label="left", closed="left").agg(
        high=("high", "max"), low=("low", "min"), close=("close", "last")
    ).dropna()
    prev_close = daily.close.shift(1)
    tr = pd.concat(
        [daily.high - daily.low, (daily.high - prev_close).abs(),
         (daily.low - prev_close).abs()], axis=1
    ).max(axis=1)
    daily_atr = tr.rolling(14, min_periods=14).mean().shift(1)
    out = hourly.copy()
    out["daily_atr14_prev"] = out.index.floor("D").map(daily_atr)
    return out


def simulate(data: pd.DataFrame, stop_kind: str, stop_value: float,
             target: float, fee_bps: float, slippage_bps: float,
             atr_multiple: float) -> pd.DataFrame:
    """One position at a time; if stop and target hit in one bar, stop wins."""
    rows = []
    last_exit_idx = -1
    signal_indices = list(data.index[data.signal.fillna(False)])
    index_positions = {ts: i for i, ts in enumerate(data.index)}

    for signal_ts in signal_indices:
        signal_i = index_positions[signal_ts]
        entry_i = signal_i + 1
        if entry_i + HORIZON_HOURS > len(data) or entry_i <= last_exit_idx:
            continue

        entry_bar = data.iloc[entry_i]
        entry_raw = float(entry_bar.open)
        if stop_kind == "atr":
            atr = data.iloc[signal_i].daily_atr14_prev
            if pd.isna(atr) or float(atr) <= 0:
                continue
            stop_distance = float(atr) * atr_multiple
        else:
            stop_distance = stop_value

        if stop_distance <= 0:
            continue
        stop_price = entry_raw - stop_distance
        target_price = entry_raw + target
        last_i = min(entry_i + HORIZON_HOURS - 1, len(data) - 1)
        exit_i = last_i
        exit_raw = float(data.iloc[last_i].close)
        exit_reason = "time_exit_72h"

        for j in range(entry_i, last_i + 1):
            bar = data.iloc[j]
            stop_hit = float(bar.low) <= stop_price
            target_hit = float(bar.high) >= target_price
            bar_open = float(bar.open)
            if stop_hit:
                # Conservative intrabar ordering when both levels are touched.
                # A gap below the stop is filled at the worse opening price.
                stop_fill = min(stop_price, bar_open)
                exit_i, exit_raw, exit_reason = j, stop_fill, "stop_loss"
                break
            if target_hit:
                # Limit target is not credited with favorable gap improvement.
                exit_i, exit_raw, exit_reason = j, target_price, "target"
                break

        # Apply adverse slippage on both sides, then percentage fees on executed notionals.
        slip = slippage_bps / 10000.0
        entry_fill = entry_raw * (1.0 + slip)
        exit_fill = exit_raw * (1.0 - slip)
        gross = exit_fill - entry_fill  # USD P&L for exactly 1 BTC
        fees = (entry_fill + exit_fill) * (fee_bps / 10000.0)
        net = gross - fees

        rows.append({
            "stop_type": stop_kind,
            "stop_distance_points": round(stop_distance, 2),
            "signal_time_utc": signal_ts.isoformat(),
            "entry_time_utc": data.index[entry_i].isoformat(),
            "exit_time_utc": data.index[exit_i].isoformat(),
            "entry_price_raw": round(entry_raw, 2),
            "entry_fill": round(entry_fill, 2),
            "stop_price": round(stop_price, 2),
            "target_price": round(target_price, 2),
            "exit_price_raw": round(exit_raw, 2),
            "exit_fill": round(exit_fill, 2),
            "exit_reason": exit_reason,
            "holding_hours": int(exit_i - entry_i + 1),
            "gross_pnl_usd_per_btc": round(gross, 2),
            "fees_usd_per_btc": round(fees, 2),
            "net_pnl_usd_per_btc": round(net, 2),
            "net_return_pct": round(net / entry_fill * 100.0, 4),
            "rsi14": None if pd.isna(data.iloc[signal_i].rsi14) else round(float(data.iloc[signal_i].rsi14), 2),
            "rsi_confirmed": bool(data.iloc[signal_i].rsi_confirmed),
        })
        last_exit_idx = exit_i

    return pd.DataFrame(rows)


def summarize(trades: pd.DataFrame) -> dict:
    if trades.empty:
        return {
            "trades": 0, "wins": 0, "losses": 0, "win_rate_pct": None,
            "net_pnl_usd_per_btc": 0.0, "avg_net_pnl_usd_per_btc": None,
            "profit_factor": None, "max_drawdown_usd_per_btc": 0.0,
            "avg_holding_hours": None, "target_exits": 0, "stop_exits": 0,
            "time_exits": 0,
        }
    pnl = trades.net_pnl_usd_per_btc.astype(float)
    equity = pnl.cumsum()
    drawdown = equity - equity.cummax().clip(lower=0)
    gains = float(pnl[pnl > 0].sum())
    losses = float(-pnl[pnl < 0].sum())
    return {
        "trades": int(len(trades)),
        "wins": int((pnl > 0).sum()),
        "losses": int((pnl <= 0).sum()),
        "win_rate_pct": round(float((pnl > 0).mean() * 100), 2),
        "net_pnl_usd_per_btc": round(float(pnl.sum()), 2),
        "avg_net_pnl_usd_per_btc": round(float(pnl.mean()), 2),
        "profit_factor": round(gains / losses, 3) if losses else None,
        "max_drawdown_usd_per_btc": round(float(drawdown.min()), 2),
        "avg_holding_hours": round(float(trades.holding_hours.mean()), 2),
        "target_exits": int((trades.exit_reason == "target").sum()),
        "stop_exits": int((trades.exit_reason == "stop_loss").sum()),
        "time_exits": int((trades.exit_reason == "time_exit_72h").sum()),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2021-11-30")
    parser.add_argument("--target", type=float, default=500.0)
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--fee-bps", type=float, default=10.0,
                        help="Fee per side in basis points; default 10 bps (0.10%%).")
    parser.add_argument("--slippage-bps", type=float, default=5.0,
                        help="Adverse slippage per side in basis points; default 5 bps.")
    parser.add_argument("--atr-multiple", type=float, default=1.5)
    parser.add_argument("--out", default="output_phase2")
    args = parser.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    start_ms = int((start - timedelta(days=20)).timestamp() * 1000)
    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    hourly = download(args.symbol, start_ms, end_ms)
    prepared = add_daily_atr(prepare(hourly))
    data = prepared[prepared.index >= start].copy()

    configs = [(f"fixed_{int(stop)}", "fixed", stop) for stop in FIXED_STOPS]
    configs.append((f"atr_{args.atr_multiple:g}x_daily_atr14", "atr", args.atr_multiple))
    summaries = []
    all_trades = []

    for label, kind, value in configs:
        trades = simulate(data, kind, value, args.target, args.fee_bps,
                          args.slippage_bps, args.atr_multiple)
        if not trades.empty:
            trades.insert(0, "scenario", label)
            all_trades.append(trades)
        summary = summarize(trades)
        summary.update({
            "scenario": label,
            "target_points": args.target,
            "fee_bps_per_side": args.fee_bps,
            "slippage_bps_per_side": args.slippage_bps,
            "stop_parameter": value,
        })
        summaries.append(summary)

    trade_frame = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
    summary_frame = pd.DataFrame(summaries)
    trade_frame.to_csv(outdir / "btc_s2_phase2_trades.csv", index=False)
    summary_frame.to_csv(outdir / "btc_s2_phase2_summary.csv", index=False)

    if not trade_frame.empty:
        annual = trade_frame.copy()
        annual["year"] = pd.to_datetime(annual.entry_time_utc, utc=True).dt.year
        annual_rows = []
        for (scenario, year), group in annual.groupby(["scenario", "year"]):
            row = {"scenario": scenario, "year": int(year)}
            row.update(summarize(group))
            annual_rows.append(row)
        pd.DataFrame(annual_rows).to_csv(outdir / "btc_s2_phase2_annual.csv", index=False)
    else:
        pd.DataFrame().to_csv(outdir / "btc_s2_phase2_annual.csv", index=False)

    metadata = {
        "symbol": args.symbol, "interval": "1h", "start_utc": start.isoformat(),
        "data_through_utc": hourly.index.max().isoformat(),
        "target_points_usd": args.target, "max_holding_hours": HORIZON_HOURS,
        "execution": "Entry next 1H open; one trade at a time; next eligible signal only after prior exit.",
        "intrabar_rule": "If stop and target are both touched in the same 1H candle, stop is assumed first (conservative).",
        "costs": {"fee_bps_per_side": args.fee_bps, "slippage_bps_per_side": args.slippage_bps},
        "position_unit": "Exactly 1 BTC; P&L is USD per 1 BTC, not account-level returns.",
        "stops": {"fixed_points": list(FIXED_STOPS), "atr": f"{args.atr_multiple} x previous completed UTC daily ATR(14)"},
        "limitations": [
            "Spot long-only simulation; no leverage, funding, borrow, or capital allocation model.",
            "Fee and slippage assumptions are configurable estimates, not the user's actual exchange tier.",
            "OHLC bars cannot reveal intrabar order; stop-first is a conservative tie-break only.",
            "No partial fills, spread model, latency, or market impact.",
            "A one-BTC unit is a normalization; it does not imply account sizing.",
            "Research only; not financial advice or live execution."
        ]
    }
    (outdir / "btc_s2_phase2_metadata.json").write_text(json.dumps(metadata, indent=2))
    print(summary_frame.to_string(index=False))
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
