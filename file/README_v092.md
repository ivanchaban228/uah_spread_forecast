# UAH Spread Forecast v0.9.2

Added ARIMA(1,0,0) and ARIMAX(1,0,0) to historical expanding-window walk-forward. ARIMAX exogenous variables are deterministic calendar sin/cos terms only (weekday/month), not economic indicators. Statistical models are refitted at each test origin on a maximum of 250 contiguous prior observations. Historical quotes are not publication-time verified; horizons are observed weekdays, not certified bank working days.

Select Walk-forward, enable ARIMA/ARIMAX, and run the comparison. Holdout remains unchanged and does not include ARIMA. Long test periods may be slow. Database is read-only during modelling. Existing research.sqlite3 preserved.
