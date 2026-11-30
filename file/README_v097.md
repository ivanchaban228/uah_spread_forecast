# UAH Spread Forecast v0.9.7 — verified code extension, not a completed thesis

Based on the supplied v0.9.6 archive. Existing SQLite database and original app functions are retained.

## Added to the «Абляція та структурні зміни» tab
- Expanding-origin walk-forward ablation with common evaluation origins and target-label embargo (`target_date < origin_date`). Refit interval configurable; 1/5/20 weekday-observation horizons.
- Three training strategies on identical eligible test origins: full history, current regime only, and externally supplied regime indicator. Regime boundary defaults to 2023-10-03, and is a research hypothesis, not a certified break.
- Exploratory circular block bootstrap for Pettitt statistic. Approximate only; block size and stationarity assumptions matter.
- CSV exports for new experiments.

## Verified
- Python compilation and actual calculations using bundled USD/UAH SQLite observations, horizons 1, 5, and 20.
- This is NOT a verified point-in-time backtest; macroeconomic indicators and release histories remain incomplete.
- Existing old holdout analysis is retained for comparison, clearly marked as preliminary.

## Remaining for final v1.0
- Collect and verify all economic data sources and release times, including vintage revisions.
- Add genuine publication-time safe macro features and source-group ablations.
- Validate model selection, all currency pairs, forecast UI, business holiday calendar, statistical assumptions, and end-to-end runs on user Windows machine.
- Document reproducibility and scientific conclusions.

Run `start_windows.bat` or `streamlit run app.py` after installing requirements. Additional experiments can take several minutes.
