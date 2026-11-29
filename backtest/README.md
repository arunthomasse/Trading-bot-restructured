# BTC S2 1H Backtest (Research Only)

The GitHub Actions workflow downloads public Binance Spot BTCUSDT hourly candles and runs two complementary analyses over the five-year window beginning 2021-11-30.

## Run it
1. Open **Actions** in the repository.
2. Select **BTC S2 1H Backtest** and choose **Run workflow**.
3. Defaults: UTC start date 2021-11-30, target +500 USD points, estimated fee 10 bps per side, and slippage 5 bps per side.
4. Download the artifact from the completed run.

A scheduled run executes daily at 00:40 UTC.

## Phase 1 — Event study
- Daily S2 uses the previous completed UTC daily candle: PP=(H+L+C)/3; S2=PP-(H-L).
- Signal: completed 1H candle low <= S2 and close > S2.
- Entry: next 1H open; target: entry + configured points.
- Horizons: 24, 48 and 72 hours; includes RSI(14)<40 and rising comparison.
- This is an event study and allows overlapping events.

## Phase 2 — Trade simulation
- Long-only BTCUSDT Spot; one position at a time, normalized to exactly 1 BTC.
- Entry: next 1H open after the S2 signal.
- Fixed stop scenarios: $250, $500 and $750 below raw entry.
- ATR scenario: 1.5 x previous completed UTC daily ATR(14), calculated without look-ahead.
- Target: +$500 by default; maximum holding period: 72 hours; otherwise exit at 72-hour close.
- If stop and target are both touched in one hourly candle, stop is assumed first (conservative); a gap below the stop is filled at the worse candle open.
- Entries without a full 72-hour observation window are excluded from Phase 2 to avoid counting incomplete trades.
- Estimated costs: 10 bps fee and 5 bps adverse slippage per side by default; both configurable in the manual workflow.
- New signals are ignored while a trade is open. The next eligible signal must occur after the prior exit.
- P&L is reported in USD per 1 BTC. It is not account-level P&L or a return on allocated capital.

## Artifacts
- `phase1/`: original event-study trades, summary, annual report and metadata.
- `phase2/btc_s2_phase2_trades.csv`: each simulated trade by stop scenario.
- `phase2/btc_s2_phase2_summary.csv`: trades, win rate, net P&L, profit factor, drawdown and exit counts by scenario.
- `phase2/btc_s2_phase2_annual.csv`: annual scenario statistics.
- `phase2/btc_s2_phase2_metadata.json`: assumptions and limitations.

## Important limitations
This is still a simplified historical simulation, not a live-trading system. OHLC data cannot reveal exact intrabar sequencing; stop-first is a conservative assumption when both levels are touched. Fees/slippage are estimates and may differ from actual Delta/Binance fees, spreads and fills. There is no leverage, funding, partial-fill, latency, market-impact, account-capital or position-sizing model. Results require robustness checks and out-of-sample validation before any operational use. No exchange API keys or live-order permissions are used.
