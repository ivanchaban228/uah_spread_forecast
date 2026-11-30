# UAH Spread Forecast v0.9.6 — research diagnostics

This is an incremental tested update of the supplied v0.9.5 archive, **not a completed thesis-ready v1.0**.

## Added
- New Streamlit tab «Абляція та структурні зміни» with one-click diagnostics.
- Ablation of available feature groups (spread history, official rate, cash rate, calendar) using chronological holdout, target-date embargo, identical split, fixed gradient boosting settings.
- Permutation importance on test set, tables and CSV exports.
- Pettitt approximate single-change test and descriptive maximum mean shift, with caveats on serial dependence.
- All original data and backup databases retained.

## Verified locally
- Python compileall passes.
- USD historical SQLite data: 1369 official observations, 1363 cash observations.
- Smoke test: ablation computed for 49 numeric features with 760 train and 196 test samples; structural diagnostics returned two rows.

## Still required for thesis
- Actual interbank, NBU interventions, reserves, CPI, ECB EUR/USD data and *verified release timing*, integrated into features and experimental protocols. Existing database only contains official/cash rates and 26 policy rate observations.
- True macroeconomic ARIMAX (current ARIMAX uses calendar only).
- Regime strategy comparison (full-history/current regime/regime-as-feature), formal structural-break robustness, point-in-time audit.
- Repeated walk-forward ablation, final 1/5/20 results, robustness checks and practical forward forecasting.

## Launch
`python -m pip install -r requirements.txt` then `streamlit run app.py`.
Optional LSTM/GRU: install `torch` separately.

No network downloads or fabricated economic observations were added during this update.
