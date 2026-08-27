# Phase 9.1.1 — Alternative Strategy Research Pack v1: final report

## VERDICT: DONE

Research-only architecture, six preregistered hypotheses, controls, temporal
guards, metrics, robustness, overlap, immutable artifacts, tests and one bounded
real run are complete. No hypothesis passed the exploratory gate. Nothing is
approved for production, Paper, Phase 8.6 or forward enrollment.

> **No edge is proven.** This is exploratory research on one 30-day development
> sample. A verdict is not a production decision, and the same sample must not
> be used to tune and re-test these configs.

## Architecture and isolation

`monster.strategy_research` contains immutable models, the common strategy
contract, six pure strategies, frozen configs, shared exit, existing RiskPolicy
adapter, metrics, manifest, controls and a shared streaming runner. One
point-in-time FeatureCalculator pass supplies all six isolated in-memory
portfolios. Production Scanner, Decision, Risk, Paper, execution and Forward do
not import the package. There is no live subscription or database writer.

The explicit script writes a sealed manifest before processing and refuses to
overwrite either artifact. `monster.cmd research-strategies` only reads the last
saved result; it cannot start replay.

## Exact preregistered configs

| Strategy | Config | Config fingerprint |
|---|---|---|
| Trend | `return15>=0.002; return60>=0.004; EMA spread>=0.0005; volume>=1.05; RV60<=0.025` | `fc19942c282a4c07b4af3e5f0ff17f4da5090ea0879e57b79114d97f341e5ec2` |
| Breakout | `buffer=0.0002; prior range<=0.012; volume>=1.20; RV expansion>=1.10` | `ad73298de84c89cf1ad4ea85e2e0b29d04bdf6e965fb85daa9baa6fc9ac00011` |
| Mean Reversion long | `BB position<=0.05; RSI<=30; SMA20 distance<=-0.008; return5<=-0.002; RV60<=0.030` | `440dc7d5981a69b15dc4b44825a0f011605b13f3e8396621b12ae1b5e5e097d4` |
| Volatility Expansion long | `RV multiple>=1.50; ATR/close>=0.0015; volume>=1.30; return5>=0.002` | `1e8139d84471ab9960a2e3755040bdeeaac4321785b9708584d8678645f34672` |
| Relative Strength | `excess15>=0.0025; excess60>=0.004; volume>=1.0` | `eeb0c6f993dff4188ea6ba64b63d1e5f0a51148009141a3a9099df68fdabe344` |
| Multi-Horizon Momentum | `return5>=0.001; return15>=0.002; return60>=0.004; volume>=1.0` | `2b47c3414ce5901855e33771b71bf23315eec99a988c01aedfcaa5054ead636d` |

Additional direction/EMA/SMA/momentum conditions are deterministic and listed
in `ALTERNATIVE_STRATEGY_RESEARCH.md` and the immutable manifest. No router or
secondary variant was added.

## Manifest, data and assumptions

- Experiment: `7e8968b49911f4fde4d6d03dd57b6189be28`.
- Preregistered at: 2026-08-18 00:00 UTC; seed 0.
- Period: 2026-07-09 00:00 UTC — 2026-08-08 00:00 UTC.
- Universe: BTC, ETH, SOL, BNB, XRP, DOGE, ADA, AVAX, LINK, DOT, LTC, BCH;
  Binance Spot, 1m, 500-candle warmup.
- 524,400 candles including warmup; 43,200 evaluation steps; no gaps,
  duplicates, forming candles or insufficient symbols in the sealed dataset.
- Dataset fingerprint:
  `8d674d2b85f551c5837ad01dfacf76a2ed0deceb181cef5afb34b05f779101fd`.
- Dataset manifest fingerprint:
  `9205fea27401450ccf7d3e44833cda36799a1751ad6fd8bcd72f98491372130f`.
- Universe fingerprint:
  `d06f1cf73a237b16da2af91debe2b8f10f5c739e2eae4d79c4f77f938260149a`.
- Research manifest fingerprint:
  `a828c97560b206713e97f80be2da24a8932686e560be8f2ff56656bd3957f67f`.
- Result fingerprint:
  `676dfa0f7da2ef0484f4de7cb41f72784d5b2dcc3c3d991908fb60bdc1562e6f`.
- Execution: historical OHLCV approximation at close, spread 5 bps, slippage
  5 bps, fee 10 bps; fingerprint
  `e4b5ed49ecd66f2e35f24c4870a65f39851961d220028820c1dc82fb9f5a7b87`.
- Risk: unchanged existing deterministic RiskPolicy through a pure adapter;
  fingerprint `2a65fbfd121d48d4c8476b119ab897ee379e1ce97ac7e5f09c21857b1e031ca7`.
- Shared exit: stop `max(close-2*ATR, low20-0.25*ATR)`, +1R half, +2R
  full, max hold 60m; fingerprint
  `0651669e28198368f80bcb0d493b5862eec3cd03dc22ab0e1d6378b45b560b50`.

## Financial comparison

All monetary values are RUB. `Costs` is fee plus reported spread/slippage cost;
spread/slippage is already reflected in execution prices, so it is not deducted
twice. Gross and net expectancy are intentionally separate.

| Strategy | Trades | Return | Gross exp. | Net exp. | PF | Max DD | Costs | Exposure | Profitable symbols | Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Trend | 390 | -10.020% | -0.1358 | -0.2569 | 0.219 | 10.002% | 94.448 | 6.419% | 0/12 | REJECT |
| Breakout | 407 | -10.023% | -0.1268 | -0.2463 | 0.113 | 10.023% | 97.280 | 7.204% | 0/12 | REJECT |
| Mean Reversion | 162 | -5.092% | -0.1357 | -0.3143 | 0.381 | 5.092% | 57.875 | 3.806% | 0/12 | REJECT |
| Volatility Expansion | 67 | -2.712% | -0.2202 | -0.4047 | 0.448 | 2.929% | 24.731 | 1.792% | 1/12 | REJECT |
| Relative Strength | 361 | -10.011% | -0.1507 | -0.2773 | 0.234 | 9.993% | 91.444 | 10.808% | 0/12 | REJECT |
| Multi-Horizon Momentum | 422 | -10.025% | -0.1183 | -0.2376 | 0.252 | 10.007% | 100.624 | 7.303% | 0/12 | REJECT |
| Cash | 0 | 0.000% | n/a | n/a | n/a | 0.000% | 0 | 0% | 0/12 | MIXED control |
| Equal-weight Buy & Hold | 12 | +1.577% | +1.4823 | +1.3144 | 1.786 | endpoint-only* | 4.032 | 100% | 6/12 | MIXED control |
| Frozen baseline-v1 | 115 | -4.806% | -0.2312 | -0.4179 | 0.449 | 4.878% | 42.941 | 5.025% | 0/12 | REJECT control |

`*` Buy & Hold path drawdown was not reconstructed; the saved metric uses only
start/end equity and must not be interpreted as true zero drawdown.

Volatility Expansion lost less capital than baseline, but it still had negative
gross/net expectancy, PF below 0.45, only one profitable symbol and 59.6% symbol
concentration. It is therefore not a winner. Cash and Buy & Hold beat all active
hypotheses on this sample.

## Robustness by symbol

Cells are `closed trades / net PnL RUB`.

| Symbol | Trend | Breakout | MeanRev | VolExp | Relative | Momentum |
|---|---:|---:|---:|---:|---:|---:|
| BTC | 20 / -6.643 | 41 / -12.287 | 1 / -0.154 | 0 / 0 | 0 / 0 | 25 / -6.789 |
| ETH | 35 / -9.097 | 51 / -16.298 | 11 / -3.108 | 4 / -1.088 | 6 / -1.405 | 39 / -8.547 |
| SOL | 32 / -6.021 | 35 / -8.941 | 6 / -1.906 | 4 / -2.013 | 8 / -2.880 | 36 / -8.153 |
| BNB | 16 / -3.532 | 39 / -8.524 | 1 / -0.182 | 0 / 0 | 5 / -1.524 | 16 / -3.142 |
| XRP | 20 / -4.868 | 34 / -7.049 | 1 / -0.724 | 0 / 0 | 8 / -2.053 | 25 / -5.234 |
| DOGE | 24 / -5.077 | 31 / -6.145 | 13 / -4.248 | 2 / -0.694 | 14 / -4.634 | 28 / -4.892 |
| ADA | 42 / -12.287 | 25 / -6.296 | 47 / -9.104 | 30 / -17.184 | 77 / -19.928 | 48 / -11.259 |
| AVAX | 48 / -11.137 | 37 / -6.952 | 24 / -11.833 | 12 / **+0.854** | 45 / -10.301 | 50 / -10.058 |
| LINK | 38 / -8.861 | 25 / -5.530 | 14 / -4.623 | 1 / -0.748 | 21 / -5.157 | 44 / -9.019 |
| DOT | 54 / -13.680 | 26 / -5.003 | 20 / -5.790 | 6 / -0.745 | 75 / -21.141 | 57 / -16.787 |
| LTC | 11 / -3.039 | 28 / -6.959 | 3 / -0.333 | 0 / 0 | 33 / -7.376 | 10 / -2.602 |
| BCH | 50 / -15.956 | 35 / -10.246 | 21 / -8.913 | 8 / -5.500 | 69 / -23.709 | 44 / -13.770 |

No broad symbol robustness exists. AVAX/VolExp is one positive cell among 72,
not sufficient evidence. Equal-weight Buy & Hold was positive on BTC, ETH, BNB,
ADA, LINK and LTC; its total was +15.772 RUB. The accepted baseline reference
was non-positive on all symbols (BNB had no trade).

## Robustness by chronological block

Cells are `trades / net PnL RUB`.

| Strategy | First third | Middle third | Last third |
|---|---:|---:|---:|
| Trend | 390 / -100.197 | 0 / 0 | 0 / 0 |
| Breakout | 407 / -100.230 | 0 / 0 | 0 / 0 |
| Mean Reversion | 59 / -20.879 | 50 / -11.373 | 53 / -18.666 |
| Volatility Expansion | 33 / -18.492 | 14 / -7.577 | 20 / -1.048 |
| Relative Strength | 361 / -100.109 | 0 / 0 | 0 / 0 |
| Multi-Horizon Momentum | 422 / -100.252 | 0 / 0 | 0 / 0 |

Trend, Breakout, Relative Strength and Momentum reached the common 10% maximum
drawdown guard in the first third. Their later signals were rejected fail-closed
(9,348 / 3,836 / 2,763 / 7,263 rejections), so zero later trades means a risk
shutdown, not absence of market signals. Mean Reversion and Volatility Expansion
remained active across all thirds, but every block was negative. Baseline block
detail is unavailable in its earlier compact accepted report and was not
invented or regenerated.

## Entry overlap

There are 15 exact timestamp/symbol pair comparisons. The largest overlap is
Trend vs Multi-Horizon Momentum: 256 exact entries, Jaccard 0.4604. Next are
Breakout vs Momentum 0.0894, Relative vs Momentum 0.0830, Trend vs Relative
0.0806 and Trend vs Breakout 0.0727. Every pair involving Mean Reversion has zero
exact overlap. The hypotheses are mostly distinct in timing, but distinct does
not mean profitable.

## Tests and resource telemetry

- 28 new tests: 27 in `tests/strategy_research` plus one Operator CLI artifact
  isolation regression; every required signal/no-signal, forming/future guard,
  execution/risk/exit, dataset/config, metric, isolation, no-Phase-8.6,
  no-private-API, no-LLM and no-GPU case is covered.
- Full suite: **710 passed**; one pre-existing Starlette/httpx deprecation
  warning only.
- Compile check: `python -m compileall -q src scripts tests` passed.
- Runtime: 1,640.12 s (27.34 min), above the 15–25 min estimate.
- Peak RSS: 129.88 MiB; average normalized CPU 8.27% across 12 logical CPUs;
  one worker; GPU false; no resource guard activation.
- SQL: 183 read queries, 23.93 s SQL time, 11,520 peak resident candles,
  6,000 at completion; 524,400 rows streamed, not materialized together.
- Artifacts: manifest 8,921 bytes, comparison 90,903 bytes.

## Production and storage verification

- Production process remained PID 1832 on port 8000 and was never stopped or
  restarted. Uvicorn, Docker and PostgreSQL were not started/restarted.
- During and after replay Monster remained `LIVE`, database `OK`, analytical
  readiness true and `new_risk_allowed=true`. Raw trade/continuity warnings were
  non-blocking and pre-existing readiness semantics remained intact.
- Phase 8.6 remained `COLLECTING`, N=0, with experiment fingerprint
  `bc57bb214150cd7a5718ebe907150fe12e32eb606501bfbe669b42231ff89021`,
  baseline fingerprint
  `656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445`
  and financial fingerprint
  `a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d`.
- `baseline-v1` was not rerun or modified. Current Alembic revision/head is
  `20260817_0021`; Phase 9.1.1 added no migration and made no DB writes.

## Recommendation

Do not tune these six configs on this dataset, deploy a “least bad” strategy,
or enroll one into Phase 8.6. All active hypotheses are rejected as currently
specified. The next research stage, if separately approved, should preregister
an unseen period and a multiple-testing-aware evaluation protocol. It may study
why the common exit/cost structure produces negative gross expectancy and why
four families hit the drawdown guard early, but that diagnosis must not become
post-hoc threshold tuning on these same 30 days. Population/Evolution and live
strategy replacement remain out of scope.
