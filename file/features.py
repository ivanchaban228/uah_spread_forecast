"""Leakage-conscious historical feature engineering for exploratory modelling.

All price-derived features use observations strictly before the target date.
No synthetic rates, interpolations, or unverified macro releases are introduced.
"""
import pandas as pd


def build_features(official, cash_sell, cash_buy=None, business_days=True):
    """Return supervised learning table; target is contemporaneous spread.

    Features at date t only depend on exchange-rate observations before t.
    This is a *historical research dataset*, not a validated point-in-time backtest:
    intraday publication timestamps and official revisions are not established.
    """
    cols = ['date', 'official', 'cash_sell', 'spread']
    if official.empty or cash_sell.empty:
        return pd.DataFrame(columns=cols)
    o = official[['date', 'value']].rename(columns={'value': 'official'})
    s = cash_sell[['date', 'value']].rename(columns={'value': 'cash_sell'})
    df = o.merge(s, on='date', how='inner', validate='one_to_one')
    if cash_buy is not None and not cash_buy.empty:
        b = cash_buy[['date', 'value']].rename(columns={'value': 'cash_buy'})
        df = df.merge(b, on='date', how='left', validate='one_to_one')
    df['date'] = pd.to_datetime(df['date'])
    df = df.sort_values('date').drop_duplicates('date').reset_index(drop=True)
    df['spread'] = df['cash_sell'] - df['official']
    df['spread_pct'] = 100 * df['spread'] / df['official'].where(df['official'] != 0)
    if business_days:
        df = df.loc[df['date'].dt.weekday < 5].copy().reset_index(drop=True)
    df['weekday'] = df['date'].dt.weekday
    df['month'] = df['date'].dt.month
    df['days_since_previous_observation'] = df['date'].diff().dt.days
    for col in ('spread', 'spread_pct', 'official', 'cash_sell'):
        for lag in (1, 2, 5, 10, 20):
            df[f'{col}_lag_{lag}'] = df[col].shift(lag)
        prior = df[col].shift(1)
        for window in (5, 10, 20):
            df[f'{col}_mean_{window}'] = prior.rolling(window, min_periods=window).mean()
            df[f'{col}_std_{window}'] = prior.rolling(window, min_periods=window).std()
    df['spread_change_previous'] = df['spread'].shift(1) - df['spread'].shift(2)
    if 'cash_buy' in df:
        df['bank_margin_lag_1'] = (df['cash_sell'] - df['cash_buy']).shift(1)
    # Calendar features known at forecast time; actual same-day rates remain targets only.
    return df


def feature_quality(df):
    if df.empty:
        return pd.DataFrame(columns=['feature', 'non_null', 'missing'])
    predictors = df.drop(columns=[c for c in ['date', 'spread', 'spread_pct', 'official', 'cash_sell', 'cash_buy'] if c in df])
    return pd.DataFrame({'feature': predictors.columns,
                         'non_null': predictors.notna().sum().values,
                         'missing': predictors.isna().sum().values})
