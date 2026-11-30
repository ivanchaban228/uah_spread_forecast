"""Conservative weekday proxy and publication-time audit; NOT an official FX holiday calendar."""
import pandas as pd


def audit_observation_calendar(frame):
    if frame.empty:
        return pd.DataFrame(columns=['date','issue','details'])
    d = pd.DatetimeIndex(pd.to_datetime(frame['date'])).sort_values().unique()
    start, end = d.min(), d.max()
    expected = pd.bdate_range(start, end)
    observed = pd.DatetimeIndex(d)
    issues = []
    for day in expected.difference(observed):
        issues.append({'date':day,'issue':'Відсутнє спостереження у будній день',
                       'details':'Може бути свято, недоступне котирування або прогалина; статус не підтверджено'})
    for day in observed[observed.weekday >= 5]:
        issues.append({'date':day,'issue':'Спостереження у вихідний',
                       'details':'Не використовувати як банківський день без окремої перевірки'})
    return pd.DataFrame(issues,columns=['date','issue','details']).sort_values('date').reset_index(drop=True)


def audit_publications(coverage):
    if coverage.empty:
        return pd.DataFrame(columns=['source','currency','total','verified_publications','unverified'])
    out=coverage.copy()
    out['verified_publications']=out['verified_publications'].fillna(0).astype(int)
    out['unverified']=out['total']-out['verified_publications']
    return out


def weekday_horizon_valid(dates, target_dates, horizon):
    """Strict Monday-Friday continuity proxy; rejects any missing weekday (including holidays).

    It intentionally cannot certify an exchange-business-day horizon. It errs on the
    side of excluding uncertain observations rather than silently skipping weekdays.
    """
    origins=pd.to_datetime(dates)
    targets=pd.to_datetime(target_dates)
    return pd.Series([pd.notna(a) and pd.notna(b) and b==a+pd.offsets.BDay(horizon)
                      for a,b in zip(origins,targets)],index=getattr(dates,'index',None),dtype=bool)
