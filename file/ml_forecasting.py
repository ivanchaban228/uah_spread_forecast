# -*- coding: utf-8 -*-
"""Leakage-aware experimental forecasts; publication dates must be verified for production research."""
import csv
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error

DATA = Path(__file__).resolve().parent / 'data'
FILES = {
 'usd_nbu':'usd_nbu.csv', 'cash_usd_privat_sale':'cash_usd_privat.csv',
 'eur_usd':'eur_usd.csv', 'key_rate_percent':'key_rate_nbu.csv',
 'mid':'interbank_usd_uah.csv', 'balance_billion_usd':'interventions_nbu.csv',
 'gross_reserves_usd_bn':'reserves_nbu.csv', 'cpi_index_prev_month':'cpi_sssu.csv'
}
MONTHLY={'balance_billion_usd','gross_reserves_usd_bn','cpi_index_prev_month'}

def load_features():
    series={}
    for col, filename in FILES.items():
        path=DATA/filename
        if not path.exists(): raise ValueError(f'Немає файлу {filename}')
        frame=pd.read_csv(path,encoding='utf-8-sig')
        if col not in frame or 'date' not in frame: raise ValueError(f'Немає колонки {col} у {filename}')
        frame['date']=pd.to_datetime(frame['date'],errors='coerce')
        frame[col]=pd.to_numeric(frame[col],errors='coerce')
        frame=frame.dropna(subset=['date',col]).drop_duplicates('date',keep='last').sort_values('date')
        if col in MONTHLY:
            # Conservative PROVISIONAL rule, not a verified publication timestamp:
            # month-labelled observations are released no earlier than month-end + 45 days.
            declared=next((c for c in ('available_at','publication_date','release_date') if c in frame.columns),None)
            if declared:
                parsed=pd.to_datetime(frame[declared],errors='coerce')
                fallback=frame['date']+pd.offsets.MonthEnd(0)+pd.Timedelta(days=45)
                frame['available']=parsed.fillna(fallback)
                if (frame['available']<frame['date']).any():raise ValueError(f'{filename}: дата публікації раніше дати спостереження')
            else:
                frame['available']=frame['date']+pd.offsets.MonthEnd(0)+pd.Timedelta(days=45)
        elif col=='key_rate_percent':
            # Event effective date. Exact public release time is not known.
            frame['available']=frame['date']
        else:
            # Same-day closing data may only be used at the next business-day origin.
            frame['available']=frame['date']+pd.offsets.BDay(1)
        series[col]=frame[['available',col]].sort_values('available')
    spread_path=DATA/'spread_usd_uah.csv'
    if not spread_path.exists():raise ValueError('Спочатку перерахуй спред в Інструментах')
    target=pd.read_csv(spread_path,encoding='utf-8-sig')
    target['date']=pd.to_datetime(target['date'],errors='coerce')
    target['spread_uah']=pd.to_numeric(target['spread_uah'],errors='coerce')
    target=target.dropna(subset=['date','spread_uah']).drop_duplicates('date').sort_values('date')
    # Only observed business-day targets: never invent weekend prices.
    target=target[target['date'].dt.dayofweek<5].copy()
    base=target[['date','spread_uah']].rename(columns={'spread_uah':'target'}).reset_index(drop=True)
    for col, frame in series.items():
        base=pd.merge_asof(base.sort_values('date'),frame,left_on='date',right_on='available',direction='backward')
        base=base.drop(columns=['available'])
    # Target history: only prior observed business-day spread.
    for lag in (1,2,3,5,10,20):base[f'spread_lag_{lag}']=base['target'].shift(lag)
    base['spread_roll5']=base['target'].shift(1).rolling(5).mean()
    base['weekday']=base['date'].dt.dayofweek
    base['regime_2022_07']=(base['date']>=pd.Timestamp('2022-07-21')).astype(int)
    base['regime_2023_10']=(base['date']>=pd.Timestamp('2023-10-03')).astype(int)
    # Regime dates are documented contextual markers, not detected change points.
    return base

def evaluate(model='Gradient Boosting', horizon=5, start='2022-01-01', end='2026-10-30', tests=60):
    if horizon not in (1,5,20):raise ValueError('Горизонт: 1, 5 або 20 робочих спостережень')
    frame=load_features()
    # Target on the h-th subsequent *observed* business day, not calendar day.
    frame['future']=frame['target'].shift(-horizon)
    frame['future_date']=frame['date'].shift(-horizon)
    frame=frame[(frame['date']>=pd.Timestamp(start)) & (frame['date']<=pd.Timestamp(end))].copy()
    predictors=[c for c in frame if c not in ('date','target','future','future_date')]
    frame=frame.dropna(subset=predictors+['future']).reset_index(drop=True)
    if len(frame)<180:raise ValueError(f'Недостатньо повних спостережень для оцінювання: {len(frame)} (потрібно 180). Перевір доступність джерел.')
    # Hold out last origins. Expanding train window with embargo: labels used to fit
    # must have future_date <= forecast origin date (no look-ahead in walk-forward).
    n=min(tests,max(15,len(frame)//5))
    origins=range(len(frame)-n,len(frame))
    X=frame[predictors].to_numpy(dtype=float)
    y=frame['future'].to_numpy(dtype=float)
    actual=[]; predicted=[]; naive=[]; dates=[]
    for idx in origins:
        valid=np.flatnonzero(frame['future_date'].to_numpy()[:idx] <= frame['date'].iloc[idx].to_datetime64())
        if len(valid)<100:continue
        if model=='Наївний':p=float(frame['spread_lag_1'].iloc[idx])
        elif model=='Сезонний наївний':p=float(frame['spread_lag_5'].iloc[idx])
        else:
            estimator=Ridge(alpha=100.0) if model=='Ridge' else HistGradientBoostingRegressor(max_iter=65,max_leaf_nodes=12,l2_regularization=3,random_state=42)
            estimator.fit(X[valid],y[valid]);p=float(estimator.predict(X[idx:idx+1])[0])
        predicted.append(p);actual.append(float(y[idx]));naive.append(float(frame['spread_lag_1'].iloc[idx]));dates.append(str(frame['future_date'].iloc[idx].date()))
    if not actual:raise ValueError('Недостатньо спостережень для walk-forward')
    result=pd.DataFrame({'date':dates,'actual_spread':actual,'predicted_spread':predicted,'naive_baseline':naive})
    # Direction is relative to last known spread before the origin.
    last_known=frame['spread_lag_1'].iloc[list(origins)[-len(result):]].to_numpy(dtype=float)
    direction=float(np.mean(np.sign(result['actual_spread'].to_numpy()-last_known)==np.sign(result['predicted_spread'].to_numpy()-last_known)))
    metrics={'MAE':float(mean_absolute_error(actual,predicted)),'RMSE':float(np.sqrt(mean_squared_error(actual,predicted))),
             'Naive MAE':float(mean_absolute_error(actual,naive)),'Direction accuracy':direction,'Test origins':len(result),
             'Rows':len(frame),'Last target date':str(frame['future_date'].max().date())}
    return result,metrics


def publication_audit():
    """Source coverage audit. Never claims that an assumed release date is verified."""
    rows=[]
    for col,filename in FILES.items():
        path=DATA/filename
        if not path.exists():
            rows.append({'source':col,'file':filename,'rows':0,'first_date':'','last_date':'','verified_dates':0,'missing_dates':0,'status':'Файл відсутній'});continue
        df=pd.read_csv(path,encoding='utf-8-sig');dates=pd.to_datetime(df.get('date'),errors='coerce')
        declared=next((c for c in ('available_at','publication_date','release_date') if c in df.columns),None)
        pub=pd.to_datetime(df[declared],errors='coerce') if declared else pd.Series(pd.NaT,index=df.index)
        invalid=int(((pub<dates)&pub.notna()&dates.notna()).sum())
        verified=int(pub.notna().sum());missing=int(len(df)-verified)
        status=('ПОМИЛКА: публікація раніше спостереження' if invalid else
                'Потрібна перевірка реальних дат' if col in MONTHLY and missing else
                'Дати в CSV (потрібна перевірка джерела)' if verified else
                'Правило доступності наступного робочого дня / дата події')
        rows.append({'source':col,'file':filename,'rows':len(df),'first_date':str(dates.min().date()) if dates.notna().any() else '',
                     'last_date':str(dates.max().date()) if dates.notna().any() else '',
                     'verified_dates':verified,'missing_dates':missing,'status':status})
    return pd.DataFrame(rows)
