# BTC S2 1H Backtest (Research Only)

This repository workflow downloads public Binance Spot BTCUSDT hourly candles and evaluates daily S2 reversal events over the five-year window beginning 2021-11-30.

## Run it
1. Open **Actions** in the GitHub repository.
2. Select **BTC S2 1H Backtest**.
3. Choose **Run workflow**. Defaults: start date 2021-11-30 and target +500 USD points.
4. Open the completed run and download the **btc-s2-backtest** artifact.

A scheduled run also executes daily at 00:40 UTC.

## Method
- Daily S2 is the classic floor-pivot S2 calculated from the previous completed UTC daily candle.
- Signal: a completed 1H candle has low <= S2 and closes above S2.
- Entry: next 1H candle open.
- Target: entry + configured USD points (default +$500).
- Horizons: 24, 48 and 72 hours.
- RSI comparison: RSI(14) below 40 and rising on the signal candle.

## Output
- `btc_s2_summary.csv`: target-hit rate and average favorable/adverse excursion by setup and horizon.
- `btc_s2_annual.csv`: year-by-year event statistics.
- `btc_s2_trades.csv`: individual signal/entry outcomes.
- `metadata.json`: run parameters and data coverage.

## Important limitations
This is an event study, not a complete portfolio backtest. It currently has no stop-loss, fees, slippage, position sizing, capital constraints, or overlapping-trade handling. Results must not be interpreted as live-trading performance. No exchange API keys or live-order permissions are used.
