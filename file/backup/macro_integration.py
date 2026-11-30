"""Publication-gated macro data integration; never invent release dates.

A day-only publication timestamp is usable only from the following day.
This is an intentionally conservative research approximation, not verified intraday PIT.
"""
import pandas as pd
from storage import load_history

MACRO_SOURCES = ('interbank', 'interventions', 'policy_rate', 'reserves', 'cpi', 'eurusd')
UAH_SOURCES = {'policy_rate', 'cpi'}
USD_SOURCES = {'interventions', 'reserves'}

def macro_currency(source, currency='USD'):
    return 'EURUSD' if source == 'eurusd' else 'USD' if source in USD_SOURCES else 'UAH' if source in UAH_SOURCES else currency

def publication_gated_features(dates, currency, end=None, source_loader=load_history, extra_lag_days=0, verified_only=False):
    """Return daily macro values known by each date, plus a source audit.

    `dates` are forecast origin dates; never use observations published on that day
    because time-of-day is unknown. Does not backfill unavailable periods.
    """
    if extra_lag_days not in (0, 1, 3, 5):
        raise ValueError('Затримка має бути 0, 1, 3 або 5 днів')
    frame = pd.DataFrame({'date':pd.to_datetime(pd.Series(dates), errors='coerce')})
    if frame['date'].isna().any() or frame['date'].duplicated().any():
        raise ValueError('Дати мають бути унікальними та коректними')
    frame = frame.sort_values('date').reset_index(drop=True)
    cutoff = pd.to_datetime(end if end is not None else frame['date'].max()).date()
    audit = []
    if verified_only:
        from storage import connect
        with connect() as con:
            con.execute('''CREATE TABLE IF NOT EXISTS publication_evidence (source TEXT, currency TEXT, date TEXT, published_at TEXT, evidence_type TEXT, evidence_note TEXT, evidence_url TEXT, updated_at TEXT, PRIMARY KEY(source,currency,date))''')
            evidence = pd.read_sql_query("SELECT source,currency,date FROM publication_evidence WHERE evidence_type='verified'", con)
        allowed = set(zip(evidence.source,evidence.currency,evidence.date))
    for source in MACRO_SOURCES:
        raw = source_loader(source, macro_currency(source, currency), cutoff)
        total = len(raw)
        if verified_only and total:
            raw = raw.loc[[ (source, macro_currency(source, currency), str(d)[:10]) in allowed for d in raw['date'] ]].copy()
        if total:
            raw = raw.copy()
            raw['published_at'] = pd.to_datetime(raw['published_at'], errors='coerce')
            raw['date'] = pd.to_datetime(raw['date'], errors='coerce')
            raw['value'] = pd.to_numeric(raw['value'], errors='coerce')
            valid = raw.dropna(subset=['date', 'published_at', 'value'])
            valid = valid.loc[(valid['published_at'].dt.normalize() >= valid['date'].dt.normalize()) & (valid['published_at'].dt.normalize() <= pd.Timestamp(cutoff))].copy()
            valid['available_at'] = valid['published_at'].dt.normalize() + pd.Timedelta(days=1+extra_lag_days)
            valid = valid.sort_values(['available_at', 'date']).drop_duplicates('available_at', keep='last')
        else:
            valid = pd.DataFrame(columns=['available_at', 'value'])
        if len(valid):
            frame = pd.merge_asof(frame, valid[['available_at', 'value']].sort_values('available_at'),
                                  left_on='date', right_on='available_at', direction='backward')
            frame = frame.drop(columns=['available_at']).rename(columns={'value': 'macro_'+source})
        else:
            frame['macro_'+source] = float('nan')
        audit.append({'source':source,'stored_rows':total,'rows_with_release_date':len(valid),
                      'available_on_test_dates':int(frame['macro_'+source].notna().sum()),
                      'coverage_pct':round(100*frame['macro_'+source].notna().mean(),2) if len(frame) else 0})
    return frame, pd.DataFrame(audit)

def attach_macro_to_features(feature_frame, currency, min_coverage=0.95, source_loader=load_history):
    """Add ONLY sufficiently covered macro predictors; preserve NaNs in partial series.

    Prevent a model from silently treating an entirely missing economic source as
    present. Return audit and explicit included/excluded source lists.
    """
    if feature_frame.empty:
        return feature_frame.copy(), pd.DataFrame(), []
    macro, audit = publication_gated_features(feature_frame['date'], currency, source_loader=source_loader)
    included = ['macro_'+r.source for r in audit.itertuples() if r.coverage_pct >= min_coverage*100]
    result = feature_frame.merge(macro[['date']+included], on='date', how='left', validate='one_to_one')
    return result, audit, included
