#!/usr/bin/env python3
"""BTC S2 Phase 3: filters, R-multiple targets and chronological OOS validation.

Research only. Uses completed Binance Spot BTCUSDT 1h candles.
"""
from __future__ import annotations
import argparse, json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd

from btc_s2_backtest import download, prepare

MAX_HOLD = 72

def add_features(hourly: pd.DataFrame) -> pd.DataFrame:
    out = hourly.copy()
    out["ema200_1h"] = out.close.ewm(span=200, adjust=False, min_periods=200).mean()
    # Completed 4h candles only: shift the resampled trend state before mapping
    # to hourly timestamps so an unfinished 4h bar cannot leak into a signal.
    four = out.resample("4h", label="left", closed="left").agg(
        open=("open","first"), high=("high","max"), low=("low","min"),
        close=("close","last")
    ).dropna()
    four["ema50"] = four.close.ewm(span=50, adjust=False, min_periods=50).mean()
    four["ema200"] = four.close.ewm(span=200, adjust=False, min_periods=200).mean()
    four["bull_4h"] = (four.close > four.ema200) & (four.ema50 > four.ema200)
    # At each hour, use the last fully closed 4h bar.
    four["bull_4h_available"] = four.bull_4h.shift(1)
    out["bull_4h"] = out.index.floor("4h").map(four.bull_4h_available).fillna(False).astype(bool)

    daily = out.resample("1D", label="left", closed="left").agg(
        high=("high","max"), low=("low","min"), close=("close","last")
    ).dropna()
    prev_close = daily.close.shift(1)
    tr = pd.concat([daily.high-daily.low, (daily.high-prev_close).abs(),
                    (daily.low-prev_close).abs()], axis=1).max(axis=1)
    daily["atr14_prev"] = tr.rolling(14, min_periods=14).mean().shift(1)
    out["atr14_prev"] = out.index.floor("D").map(daily.atr14_prev)

    # Conservative bullish RSI divergence proxy: lower 24h low but higher RSI
    # than the prior 24h RSI minimum. Both comparisons use completed hourly data.
    prior_low = out.low.shift(1).rolling(24, min_periods=24).min()
    prior_rsi_low = out.rsi14.shift(1).rolling(24, min_periods=24).min()
    out["rsi_divergence"] = (out.low < prior_low) & (out.rsi14 > prior_rsi_low)
    out["above_ema200_1h"] = out.close > out.ema200_1h
    return out

def run_trades(data: pd.DataFrame, filter_name: str, target_r: float,
               fee_bps: float, slip_bps: float, start: pd.Timestamp,
               end: pd.Timestamp) -> pd.DataFrame:
    if filter_name == "s2_only":
        mask = data.signal.fillna(False)
    elif filter_name == "4h_trend":
        mask = data.signal.fillna(False) & data.bull_4h
    elif filter_name == "ema200_1h":
        mask = data.signal.fillna(False) & data.above_ema200_1h
    elif filter_name == "rsi_divergence":
        mask = data.signal.fillna(False) & data.rsi_divergence
    elif filter_name == "4h_plus_ema200":
        mask = data.signal.fillna(False) & data.bull_4h & data.above_ema200_1h
    else:
        raise ValueError(filter_name)

    positions = {ts:i for i,ts in enumerate(data.index)}
    rows, last_exit = [], -1
    for ts in data.index[mask]:
        i = positions[ts]
        entry_i = i + 1
        if ts < start or ts >= end or entry_i + MAX_HOLD > len(data) or entry_i <= last_exit:
            continue
        atr = data.iloc[i].atr14_prev
        if pd.isna(atr) or float(atr) <= 0:
            continue
        entry_raw = float(data.iloc[entry_i].open)
        risk = float(atr) * 1.5
        stop = entry_raw - risk
        target = entry_raw + risk * target_r
        final_i = entry_i + MAX_HOLD - 1
        exit_i, exit_raw, reason = final_i, float(data.iloc[final_i].close), "time_exit_72h"
        for j in range(entry_i, final_i + 1):
            bar = data.iloc[j]
            if float(bar.low) <= stop:
                exit_i, exit_raw, reason = j, min(stop, float(bar.open)), "stop_loss"
                break
            if float(bar.high) >= target:
                exit_i, exit_raw, reason = j, target, "target"
                break
        slip = slip_bps / 10000
        entry_fill = entry_raw * (1 + slip)
        exit_fill = exit_raw * (1 - slip)
        gross = exit_fill - entry_fill
        fees = (entry_fill + exit_fill) * fee_bps / 10000
        net = gross - fees
        rows.append({
            "filter":filter_name, "target_r":target_r, "signal_time_utc":ts.isoformat(),
            "entry_time_utc":data.index[entry_i].isoformat(),
            "exit_time_utc":data.index[exit_i].isoformat(), "entry_fill":entry_fill,
            "exit_fill":exit_fill, "risk_points":risk, "target_points":risk*target_r,
            "exit_reason":reason, "holding_hours":exit_i-entry_i+1,
            "net_pnl_usd_per_btc":net, "net_return_pct":net/entry_fill*100
        })
        last_exit = exit_i
    return pd.DataFrame(rows)

def stats(frame: pd.DataFrame) -> dict:
    if frame.empty:
        return {"trades":0,"win_rate_pct":None,"net_pnl_usd_per_btc":0.0,
                "avg_pnl_usd_per_btc":None,"profit_factor":None,"max_drawdown_usd_per_btc":0.0}
    pnl = frame.net_pnl_usd_per_btc
    gains, losses = pnl[pnl>0].sum(), -pnl[pnl<0].sum()
    eq = pnl.cumsum()
    dd = eq - eq.cummax().clip(lower=0)
    return {"trades":len(frame),"wins":int((pnl>0).sum()),"losses":int((pnl<=0).sum()),
            "win_rate_pct":round((pnl>0).mean()*100,2),
            "net_pnl_usd_per_btc":round(pnl.sum(),2),
            "avg_pnl_usd_per_btc":round(pnl.mean(),2),
            "profit_factor":round(gains/losses,3) if losses else None,
            "max_drawdown_usd_per_btc":round(dd.min(),2),
            "avg_holding_hours":round(frame.holding_hours.mean(),2),
            "target_exits":int((frame.exit_reason=="target").sum()),
            "stop_exits":int((frame.exit_reason=="stop_loss").sum()),
            "time_exits":int((frame.exit_reason=="time_exit_72h").sum())}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--start",default="2021-11-30")
    p.add_argument("--train-end",default="2025-01-01",help="Exclusive end of training period")
    p.add_argument("--fee-bps",type=float,default=10)
    p.add_argument("--slippage-bps",type=float,default=5)
    p.add_argument("--out",default="output_phase3")
    a=p.parse_args()
    start=datetime.strptime(a.start,"%Y-%m-%d").replace(tzinfo=timezone.utc)
    train_end=datetime.strptime(a.train_end,"%Y-%m-%d").replace(tzinfo=timezone.utc)
    start_ts=pd.Timestamp(start); split_ts=pd.Timestamp(train_end)
    begin_ms=int((start-timedelta(days=100)).timestamp()*1000)
    end_ms=int(datetime.now(timezone.utc).timestamp()*1000)
    raw=download("BTCUSDT",begin_ms,end_ms)
    data=add_features(prepare(raw))
    outdir=Path(a.out); outdir.mkdir(parents=True,exist_ok=True)
    filters=["s2_only","4h_trend","ema200_1h","rsi_divergence","4h_plus_ema200"]
    summaries=[]; all_trades=[]
    for filt in filters:
        for rmult in (1.0,1.5,2.0):
            trades=run_trades(data,filt,rmult,a.fee_bps,a.slippage_bps,start_ts,pd.Timestamp.max.tz_localize("UTC"))
            if not trades.empty:
                all_trades.append(trades)
                for period, lo, hi in [
                    ("train",start_ts,split_ts),("out_of_sample",split_ts,pd.Timestamp.max.tz_localize("UTC"))]:
                    entry_times=pd.to_datetime(trades.entry_time_utc,utc=True)
                    exit_times=pd.to_datetime(trades.exit_time_utc,utc=True)
                    sample=trades[(entry_times>=lo)&(entry_times<hi)]
                    if period == "train":
                        # Do not score a training trade using any post-split price action.
                        sample=sample[exit_times.loc[sample.index] < hi]
                    row={"period":period,"filter":filt,"target_r":rmult}
                    row.update(stats(sample)); summaries.append(row)
            else:
                for period in ("train","out_of_sample"):
                    row={"period":period,"filter":filt,"target_r":rmult}; row.update(stats(trades)); summaries.append(row)
    all_frame=pd.concat(all_trades,ignore_index=True) if all_trades else pd.DataFrame()
    all_frame.to_csv(outdir/"btc_s2_phase3_trades.csv",index=False)
    pd.DataFrame(summaries).to_csv(outdir/"btc_s2_phase3_summary.csv",index=False)
    meta={"symbol":"BTCUSDT","interval":"1h","start_utc":start.isoformat(),
          "train_period":f"{a.start} through {a.train_end} exclusive",
          "out_of_sample_period":f"{a.train_end} through latest completed candle",
          "stop":"1.5 x previous completed UTC daily ATR(14)",
          "targets":"1R, 1.5R, 2R; R equals initial ATR stop distance",
          "filters":{"4h_trend":"last completed 4h close > EMA200 and EMA50 > EMA200",
                     "ema200_1h":"signal-hour close > EMA200",
                     "rsi_divergence":"24h lower-low / higher-RSI proxy, not a hand-labelled divergence"},
          "execution":"next 1h open; one position at a time per scenario; 72h maximum; stop-first; gap-aware stop",
          "costs":{"fee_bps_per_side":a.fee_bps,"slippage_bps_per_side":a.slippage_bps},
          "limitations":["One BTC normalized unit; no account sizing or compounding",
                         "4h trend uses last fully completed 4h candle",
                         "No leverage, funding, partial fills, latency, spread or market impact",
                         "Small samples and multiple comparisons can overfit; OOS is not a guarantee",
                         "Research only; no live execution"]}
    (outdir/"btc_s2_phase3_metadata.json").write_text(json.dumps(meta,indent=2))
    print(pd.DataFrame(summaries).to_string(index=False))
    print(json.dumps(meta,indent=2))
if __name__=="__main__": main()
