"""Exploratory historical horizon evaluation. Not a verified point-in-time backtest."""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error
from statsmodels.tsa.arima.model import ARIMA
from calendar_audit import weekday_horizon_valid

EXCLUDED={'date','official','cash_sell','cash_buy','spread','spread_pct','target','target_date'}

def prepare(frame, horizon=1, max_gap_days=4):
    if horizon not in (1,5,20):
        raise ValueError('Горизонт має бути 1, 5 або 20 будніх днів (консервативне наближення).')
    df=frame.sort_values('date').drop_duplicates('date').reset_index(drop=True).copy()
    df['date']=pd.to_datetime(df['date'])
    df['target']=df['spread'].shift(-horizon)
    df['target_date']=df['date'].shift(-horizon)
    # Reject a forecast if any adjacent observation along the horizon crosses a large data gap.
    step_gap=df['date'].diff().dt.days.gt(max_gap_days).astype(int)
    crossed=sum(step_gap.shift(-j,fill_value=1) for j in range(1,horizon+1))
    # Conservative business-weekday proxy: reject horizons that skip any weekday.
    # Holidays are not verified; they are excluded, not silently counted as business days.
    continuous=weekday_horizon_valid(df['date'],df['target_date'],horizon)
    df=df.loc[crossed.eq(0) & continuous & df['target'].notna()].copy()
    return df

def evaluate(frame, horizon=1, test_fraction=.2, min_train=120):
    """Chronological holdout; train labels must predate the FIRST test origin.

    All test predictions are made with one frozen model; this is not walk-forward.
    At the forecast origin the current spread is assumed observable (end-of-day).
    """
    df=prepare(frame,horizon)
    predictors=[c for c in df.columns if c not in EXCLUDED and pd.api.types.is_numeric_dtype(df[c])]
    predictors=[c for c in predictors if df[c].notna().any()]
    df=df.dropna(subset=predictors).reset_index(drop=True)
    if len(df)<min_train+40:
        raise ValueError(f'Замало повних історичних рядків ({len(df)}). Потрібно принаймні {min_train+40}.')
    boundary=int(len(df)*(1-test_fraction))
    test=df.iloc[boundary:].copy()
    first_origin=test['date'].min()
    train=df.iloc[:boundary].loc[lambda x:x['target_date']<first_origin].copy()
    if len(train)<min_train: raise ValueError('Замало навчальних даних після захисту від витоку через горизонт прогнозу.')
    # Baselines assume origin's observed spread is known after close.
    predictions={'Випадкове блукання':test['spread'].to_numpy(dtype=float)}
    # Seasonal naive uses the value one 5-business-observation season before target.
    # For h<=5 this value can be known at the origin; for h>5 use a prior season aligned to horizon.
    seasonal_lag=5*((horizon+4)//5)-horizon
    # seasonal_lag==0 means target season's prior value is the origin's observed spread.
    original=frame.sort_values('date').drop_duplicates('date').reset_index(drop=True).copy()
    lookup=original.set_index(pd.to_datetime(original['date']))['spread']
    if seasonal_lag==0:
        seasonal=test['spread'].to_numpy(dtype=float)
    else:
        # Shift from the origin backward by seasonal_lag *observations*, not calendar days.
        original['seasonal_origin']=original['spread'].shift(seasonal_lag)
        seasonal=test[['date']].merge(original[['date','seasonal_origin']],on='date',how='left')['seasonal_origin'].to_numpy(dtype=float)
    predictions['Сезонна наївна']=seasonal
    model=HistGradientBoostingRegressor(max_iter=130,max_leaf_nodes=15,l2_regularization=1.0,learning_rate=.055,random_state=42)
    model.fit(train[predictors],train['target'])
    predictions['Градієнтний бустинг']=model.predict(test[predictors])
    rows=[]; detail=test[['date','target_date','spread','target']].rename(columns={'date':'origin_date','spread':'origin_spread','target':'actual_spread'}).reset_index(drop=True)
    for name,pred in predictions.items():
        pred=np.asarray(pred,dtype=float)
        mask=np.isfinite(pred)
        truth=test['target'].to_numpy(dtype=float)[mask]
        if not len(truth):continue
        delta_truth=truth-test['spread'].to_numpy(dtype=float)[mask]
        delta_pred=pred[mask]-test['spread'].to_numpy(dtype=float)[mask]
        rows.append({'model':name,'horizon':horizon,'n_test':int(mask.sum()),'MAE':mean_absolute_error(truth,pred[mask]),'RMSE':np.sqrt(mean_squared_error(truth,pred[mask])),'direction_accuracy':float(np.mean(np.sign(delta_truth)==np.sign(delta_pred)))})
        detail[f'pred_{name}']=pred
    return pd.DataFrame(rows),detail,{'train':len(train),'test':len(test),'first_test_origin':first_origin.date().isoformat(),'predictors':len(predictors),'last_train_target':train['target_date'].max().date().isoformat()}


def _calendar_exog(dates):
    """Only deterministic calendar regressors; no future observed prices."""
    d = pd.DatetimeIndex(pd.to_datetime(dates))
    weekday = d.dayofweek.to_numpy(dtype=float)
    month = d.month.to_numpy(dtype=float)
    return pd.DataFrame({'weekday_sin':np.sin(2*np.pi*weekday/7),
                         'weekday_cos':np.cos(2*np.pi*weekday/7),
                         'month_sin':np.sin(2*np.pi*month/12),
                         'month_cos':np.cos(2*np.pi*month/12)})


def _arima_predictions(history, future_dates, horizon, max_history=250):
    """Refit on observed spread up to origin. Exog future = known calendar only.

    Fit on a contiguous history, never interpolate or cross a >4-day gap.
    """
    hist=history.sort_values('date').tail(max_history).copy()
    gaps=hist['date'].diff().dt.days.gt(4)
    if gaps.any():
        hist=hist.iloc[np.flatnonzero(gaps.to_numpy())[-1]:].copy()
    if len(hist)<35:
        return np.nan,np.nan
    y=hist['spread'].to_numpy(dtype=float)
    past_x=_calendar_exog(hist['date'])
    future_x=_calendar_exog(future_dates)
    try:
        with __import__('warnings').catch_warnings():
            __import__('warnings').simplefilter('ignore')
            basic=ARIMA(y,order=(1,0,0),trend='c').fit(method_kwargs={'maxiter':35})
            pred_arima=float(np.asarray(basic.forecast(steps=horizon))[-1])
    except Exception:
        pred_arima=np.nan
    try:
        with __import__('warnings').catch_warnings():
            __import__('warnings').simplefilter('ignore')
            with_exog=ARIMA(y,exog=past_x,order=(1,0,0),trend='c').fit(method_kwargs={'maxiter':35})
            pred_arimax=float(np.asarray(with_exog.forecast(steps=horizon,exog=future_x))[-1])
    except Exception:
        pred_arimax=np.nan
    return pred_arima,pred_arimax


def evaluate_walk_forward(frame, horizon=1, test_fraction=.2, min_train=120, refit_every=10, include_arima=True):
    """Expanding-window, refitted historical evaluation on observed weekdays.

    Targets are h observed weekday rows ahead, NOT certified h exchange-business days.
    Model at origin t is trained only on rows whose target_date < t.
    Historical rates are not publication-time verified, so NOT point-in-time backtest.
    """
    df=prepare(frame,horizon).copy()
    predictors=[c for c in df if c not in EXCLUDED and pd.api.types.is_numeric_dtype(df[c]) and df[c].notna().any()]
    df=df.dropna(subset=predictors).reset_index(drop=True)
    if len(df)<min_train+40:
        raise ValueError(f'Замало повних рядків ({len(df)}).')
    boundary=int(len(df)*(1-test_fraction))
    test=df.iloc[boundary:].copy().reset_index(drop=True)
    records=[]
    original=frame.sort_values('date').drop_duplicates('date').reset_index(drop=True).copy()
    original['date']=pd.to_datetime(original['date'])
    model=None
    last_fit=-refit_every
    first_train=0
    for i, row in test.iterrows():
        origin=row['date']
        available=df.iloc[:boundary+i]
        train=available.loc[available['target_date']<origin]
        if len(train)<min_train:
            continue
        if model is None or i-last_fit>=refit_every:
            model=HistGradientBoostingRegressor(max_iter=130,max_leaf_nodes=15,l2_regularization=1.0,learning_rate=.055,random_state=42)
            model.fit(train[predictors],train['target'])
            last_fit=i
            first_train=len(train)
        current=float(row['spread'])
        # A weekly-seasonal naive forecast: most recent previous 5-row-season
        # aligned to target, never from a future observation.
        season_back=5*((horizon+4)//5)-horizon
        if season_back:
            origin_idx=frame.sort_values('date').drop_duplicates('date').reset_index(drop=True)
            # index mapping is intentionally by original observed row order
            matches=origin_idx.index[pd.to_datetime(origin_idx['date']).eq(origin)]
            seasonal=float(origin_idx.loc[matches[0]-season_back,'spread']) if len(matches) and matches[0]>=season_back else np.nan
        else:
            seasonal=current
        stat_preds=(np.nan,np.nan)
        if include_arima:
            hist=original.loc[original['date']<=origin]
            future=original.loc[(original['date']>origin)&(original['date']<=row['target_date']),'date']
            if len(future)==horizon:
                stat_preds=_arima_predictions(hist,future,horizon)
        records.append({'origin_date':origin,'target_date':row['target_date'],
                        'origin_spread':current,'actual_spread':float(row['target']),
                        'pred_Випадкове блукання':current,
                        'pred_Сезонна наївна':seasonal,
                        'pred_Градієнтний бустинг':float(model.predict(row[predictors].to_frame().T)[0]),
                        'pred_ARIMA':stat_preds[0], 'pred_ARIMAX (календар)':stat_preds[1],
                        'train_size':len(train),'last_train_target':train['target_date'].max()})
    detail=pd.DataFrame(records)
    if detail.empty: raise ValueError('Не вдалося сформувати тестові прогнози.')
    rows=[]
    names=['Випадкове блукання','Сезонна наївна','Градієнтний бустинг']
    if include_arima: names+=['ARIMA','ARIMAX (календар)']
    for name in names:
        pred=detail[f'pred_{name}'].to_numpy(dtype=float)
        truth=detail['actual_spread'].to_numpy(dtype=float)
        origin=detail['origin_spread'].to_numpy(dtype=float)
        valid=np.isfinite(pred)
        dt=np.sign(truth[valid]-origin[valid]);dp=np.sign(pred[valid]-origin[valid])
        # Flat predictions are scored as unclassified, not as a directional success.
        nonflat=dp!=0
        directional=float(np.mean(dt[nonflat]==dp[nonflat])) if nonflat.any() else np.nan
        rows.append({'model':name,'horizon':horizon,'n_test':int(valid.sum()),
                     'MAE':mean_absolute_error(truth[valid],pred[valid]),
                     'RMSE':np.sqrt(mean_squared_error(truth[valid],pred[valid])),
                     'direction_accuracy_nonflat':directional,
                     'direction_coverage':float(nonflat.mean())})
    return pd.DataFrame(rows),detail,{'train':first_train,'test':len(detail),
       'first_test_origin':detail['origin_date'].iloc[0].date().isoformat(),
       'predictors':len(predictors),'last_train_target':detail['last_train_target'].iloc[0].date().isoformat(),
       'refit_every':refit_every,'evaluation':'expanding-window historical walk-forward',
       'statistical_models':'ARIMA(1,0,0); ARIMAX(1,0,0) with deterministic calendar exogenous variables' if include_arima else 'disabled'}
