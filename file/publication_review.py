"""Evidence-first publication audit. Never infer verified status from API coverage."""
import pandas as pd
from storage import connect, publication_coverage
from auto_publications import ensure_schema

MACRO = ('interbank','interventions','policy_rate','reserves','cpi','eurusd')

def audit():
    df=publication_coverage()
    return df[df.source.isin(MACRO)].copy() if not df.empty else df

def save_verified(source, currency, observation_date, publication_date, evidence_url, note):
    if source not in MACRO: raise ValueError('Невідоме макроджерело')
    od=pd.Timestamp(observation_date).date()
    pd_=pd.Timestamp(publication_date).date()
    if pd_<od: raise ValueError('Дата публікації не може передувати даті спостереження')
    if not str(evidence_url).strip().startswith(('https://','http://')):
        raise ValueError('Потрібне посилання на незалежне документальне джерело')
    if not str(note).strip(): raise ValueError('Опиши, що саме підтверджує джерело')
    with connect() as c:
        ensure_schema(c)
        row=c.execute('SELECT 1 FROM observations WHERE source=? AND currency=? AND date=?',
                      (source,currency,od.isoformat())).fetchone()
        if row is None: raise ValueError('Такого спостереження немає в базі')
        c.execute('''INSERT INTO publication_evidence
          (source,currency,date,published_at,evidence_type,evidence_note,evidence_url)
          VALUES (?,?,?,?,?,?,?) ON CONFLICT(source,currency,date) DO UPDATE SET
          published_at=excluded.published_at,evidence_type=excluded.evidence_type,
          evidence_note=excluded.evidence_note,evidence_url=excluded.evidence_url,updated_at=CURRENT_TIMESTAMP''',
          (source,currency,od.isoformat(),pd_.isoformat(),'verified',str(note).strip(),str(evidence_url).strip()))
        c.execute('UPDATE observations SET published_at=? WHERE source=? AND currency=? AND date=?',
                  (pd_.isoformat(),source,currency,od.isoformat()))

def sensitivity_table(currency, start, end):
    """Descriptive availability under extra publication delays; NOT model re-evaluation."""
    from macro_integration import macro_currency
    results=[]
    with connect() as c:
        ensure_schema(c)
        for source in MACRO:
            cur=macro_currency(source,currency)
            df=pd.read_sql_query('''SELECT o.date,o.published_at,e.evidence_type FROM observations o
              LEFT JOIN publication_evidence e ON o.source=e.source AND o.currency=e.currency AND o.date=e.date
              WHERE o.source=? AND o.currency=? AND o.date<=? ORDER BY o.date''',c,params=(source,cur,str(end)))
            if df.empty: continue
            dates=pd.to_datetime(df.published_at,errors='coerce')
            for lag in (0,1,3,5):
                available=dates+pd.to_timedelta(1+lag,unit='D')
                eligible=(available<=pd.Timestamp(end)) & available.notna()
                results.append({'джерело':source,'валюта':cur,'додаткова_затримка_днів':lag,
                  'доступних_до_кінця_періоду':int(eligible.sum()),
                  'із_підтвердженою_датою':int((eligible & df.evidence_type.eq('verified')).sum()),
                  'всього_спостережень':len(df)})
    return pd.DataFrame(results)


def import_official_cpi_calendar():
    '''Import documented *scheduled* CPI release dates for 2024 and 2025.

    These are planned publication dates, not independently verified actual releases.
    Does not overwrite user-verified evidence or observations.published_at.
    '''
    import calendar
    from datetime import date
    schedules={
      2024: ([15,14,13,12,15,13,15,14,13,15,13,13],
        'https://www.km.ukrstat.gov.ua/ukr/statinf/kalendar24.htm'),
      2025: ([15,13,13,14,14,13,14,13,12,14,13,12],
        'https://km.ukrstat.gov.ua/ukr/statinf/kalendar25.htm'),
    }
    inserted=0
    with connect() as c:
        ensure_schema(c)
        for year,(days,url) in schedules.items():
            for release_month, day in enumerate(days,1):
                period_year=year if release_month>1 else year-1
                period_month=release_month-1 if release_month>1 else 12
                # CPI observation dates are monthly: support both first and last day conventions.
                first=date(period_year,period_month,1).isoformat()
                last=date(period_year,period_month,calendar.monthrange(period_year,period_month)[1]).isoformat()
                pub=date(year,release_month,day).isoformat()
                for obs_date in (first,last):
                    cur=c.execute("SELECT currency FROM observations WHERE source='cpi' AND date=?",(obs_date,)).fetchall()
                    for (currency,) in cur:
                        result=c.execute('''INSERT OR IGNORE INTO publication_evidence
                          (source,currency,date,published_at,evidence_type,evidence_note,evidence_url)
                          VALUES ('cpi',?,?,?,'scheduled','Офіційний календар: запланована дата, не підтвердження фактичного виходу',?)''',
                          (currency,obs_date,pub,url))
                        inserted+=result.rowcount
    return inserted

def run_lag_backtest(currency,start,end,horizon,refit_every=20,test_fraction=.2,verified_only=False):
    '''Re-train ML under each publication lag, preserving test origins and target dates.'''
    from datetime import timedelta
    import numpy as np
    from features import build_features
    from storage import load
    from macro_integration import publication_gated_features
    from forecasting import evaluate_walk_forward
    hstart=pd.Timestamp(start).date()-timedelta(days=100)
    base=build_features(load('official',currency,hstart,end),
                        load('cash_sell',currency,hstart,end),
                        load('cash_buy',currency,hstart,end),business_days=True)
    base=base.loc[base.date.dt.date.between(start,end)].copy()
    if len(base)<200: raise ValueError('Недостатньо даних курсів для повторного тестування')
    result=[]; detail=[]
    for lag in (0,1,3,5):
        macro,audit=publication_gated_features(base.date,currency,extra_lag_days=lag,verified_only=verified_only)
        included=[c for c in macro.columns if c.startswith('macro_') and macro[c].notna().mean()>=.95]
        features=base.merge(macro[['date']+included],on='date',how='left',validate='one_to_one')
        # Keep identical test set; fill only past-observed macro gaps with a causal sentinel,
        # and use explicit availability flags. No future data or backward filling.
        for col in included:
            features[col+'_present']=features[col].notna().astype(int)
            features[col]=features[col].fillna(-999999.0)
        scores,preds,meta=evaluate_walk_forward(features,horizon=horizon,
            test_fraction=test_fraction,refit_every=refit_every,include_arima=False)
        row=scores.loc[scores.model=='Градієнтний бустинг'].iloc[0]
        result.append({'lag_days':lag,'horizon':horizon,'MAE':float(row.MAE),
            'RMSE':float(row.RMSE),'n_test':int(row.n_test),
            'macro_features':len(included),'included':', '.join(included),
            'verified_only':verified_only})
        preds['lag_days']=lag
        detail.append(preds)
    detail=pd.concat(detail,ignore_index=True)
    # Prevent misleading metric comparisons on different origins.
    dates=[set(zip(d.origin_date,d.target_date)) for _,d in detail.groupby('lag_days')]
    if len(set(map(frozenset,dates)))!=1:
        raise ValueError('Різні тестові дати між сценаріями; порівняння заблоковано')
    return pd.DataFrame(result),detail
