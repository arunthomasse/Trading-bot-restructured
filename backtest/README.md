# BTC S2 1H Backtest (Research Only)

The GitHub Actions workflow downloads public Binance Spot BTCUSDT hourly candles and runs three research phases over the five-year window beginning 2021-11-30.

## Run it
1. Open **Actions** in the repository.
2. Select **BTC S2 1H Backtest** and choose **Run workflow**.
3. Defaults: UTC start date 2021-11-30, Phase 1/2 target +500 USD points, estimated fee 10 bps per side, and slippage 5 bps per side.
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
- Entries without a full 72-hour observation window are excluded.
- Estimated costs: 10 bps fee and 5 bps adverse slippage per side by default; configurable in manual workflow.
- New signals are ignored while a trade is open.

## Phase 3 — Filters, R-multiple targets and out-of-sample validation
- Uses the same S2 reversal event and next-hour-open entry.
- Initial stop: 1.5 x previous completed UTC daily ATR(14).
- Targets: 1R, 1.5R and 2R, where R is the initial stop distance.
- Compares S2-only baseline against:
  - Last completed 4H trend: 4H close > EMA200 and EMA50 > EMA200.
  - 1H close > EMA200.
  - A mechanical 24H lower-low / higher-RSI divergence proxy.
  - Combined 4H trend + 1H EMA200.
- Chronological split: training period 2021-11-30 through 2024-12-31; out-of-sample period starts 2025-01-01.
- One position at a time per scenario, 72-hour maximum hold, conservative stop-first handling, gap-aware stop fill.
- The divergence rule is a reproducible proxy, not a manually validated chart-pattern label. Filters are hypotheses, not proven improvements.

## Artifacts
- `phase1/`: event-study trades, summary, annual report and metadata.
- `phase2/`: fixed-stop and ATR-stop trade simulation reports.
- `phase3/btc_s2_phase3_trades.csv`: trades by filter and R target.
- `phase3/btc_s2_phase3_summary.csv`: training and out-of-sample metrics by filter/target.
- `phase3/btc_s2_phase3_metadata.json`: assumptions and limitations.

## Important limitations
All P&L is USD per normalized 1 BTC, not account-level P&L or return on allocated capital. Costs are estimates and may differ from actual exchange tier, spread and fills. There is no leverage, funding, partial-fill, latency, market-impact, account-capital or position-sizing model. OHLC bars cannot reveal exact intrabar sequencing. Small samples, multiple comparisons and regime changes can cause overfitting; the out-of-sample period is not a guarantee of future performance. Research only; no exchange API keys or live-order permissions are used.
