"""Exploratory diagnostics; NOT a publication-time verified causal study."""
import numpy as np
import pandas as pd
from scipy import stats
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.metrics import mean_absolute_error
from forecasting import prepare, EXCLUDED

GROUPS = {
    'Історія спреду': ('spread_lag_', 'spread_mean_', 'spread_std_', 'spread_change_', 'spread_pct_'),
    'Офіційний курс': ('official_lag_', 'official_mean_', 'official_std_'),
    'Готівковий курс': ('cash_sell_lag_', 'cash_sell_mean_', 'cash_sell_std_', 'bank_margin_'),
    'Календар': ('weekday', 'month', 'days_since_previous_observation'),
    'Міжбанківський курс': ('macro_interbank',),
    'Інтервенції НБУ': ('macro_interventions',),
    'Облікова ставка НБУ': ('macro_policy_rate',),
    'Міжнародні резерви': ('macro_reserves',),
    'Індекс споживчих цін': ('macro_cpi',),
    'Крос-курс EUR/USD': ('macro_eurusd',),
}

def _matrix(frame, horizon):
    df=prepare(frame,horizon).reset_index(drop=True)
    cols=[c for c in df if c not in EXCLUDED and pd.api.types.is_numeric_dtype(df[c]) and df[c].notna().any()]
    if not cols: raise ValueError('Немає доступних числових ознак.')
    return df,cols

def ablation(frame,horizon=1,test_fraction=.2):
    """Single frozen chronological split; embargo target labels crossing test start."""
    df,cols=_matrix(frame,horizon)
    boundary=int(len(df)*(1-test_fraction))
    test=df.iloc[boundary:].copy()
    train=df.iloc[:boundary].loc[lambda d:d.target_date<test.date.min()].copy()
    if len(train)<120 or len(test)<30: raise ValueError('Недостатньо даних для абляції.')
    grouped={k:[c for c in cols if any(c==p or c.startswith(p) for p in prefixes)] for k,prefixes in GROUPS.items()}
    used=set(sum(grouped.values(),[]))
    grouped['Інші числові ознаки']=[c for c in cols if c not in used]
    rows=[]; fitted=None; valid_cols=None
    for removed in [None]+[k for k,v in grouped.items() if v]:
        selected=[c for c in cols if removed is None or c not in grouped[removed]]
        if not selected: continue
        tr=train.dropna(subset=selected+['target'])
        te=test.dropna(subset=selected+['target'])
        if len(tr)<120 or len(te)<30: continue
        model=HistGradientBoostingRegressor(max_iter=130,max_leaf_nodes=15,l2_regularization=1,learning_rate=.055,random_state=42)
        model.fit(tr[selected],tr.target)
        mae=float(mean_absolute_error(te.target,model.predict(te[selected])))
        rows.append({'виключена_група':removed or 'Жодна (повна модель)','MAE':mae,'навчальних':len(tr),'тестових':len(te),'ознак':len(selected)})
        if removed is None: fitted=model;valid_cols=selected
    result=pd.DataFrame(rows)
    if result.empty: raise ValueError('Не вдалося оцінити моделі.')
    baseline=float(result.iloc[0].MAE)
    result['зміна_MAE_від_повної']=result.MAE-baseline
    # Compute permutation importance ONLY on holdout; fixed seed and no data leakage from future labels.
    te=test.dropna(subset=valid_cols+['target'])
    pi=permutation_importance(fitted,te[valid_cols],te.target,scoring='neg_mean_absolute_error',n_repeats=3,random_state=42)
    importance=pd.DataFrame({'ознака':valid_cols,'погіршення_MAE':pi.importances_mean,'std':pi.importances_std}).sort_values('погіршення_MAE',ascending=False)
    return result,importance

def structural_breaks(frame,min_segment=80):
    """Descriptive regime diagnostics, not a formal multi-break model selection."""
    df=frame[['date','spread']].dropna().sort_values('date').copy()
    df.date=pd.to_datetime(df.date)
    if len(df)<2*min_segment: raise ValueError('Замало спостережень для тестів.')
    y=df.spread.to_numpy(float)
    # Pettitt single-change test; approximate p, sensitive to serial correlation.
    ranks=stats.rankdata(y)
    u=2*np.cumsum(ranks)-np.arange(1,len(y)+1)*(len(y)+1)
    k=int(np.argmax(np.abs(u))); stat=float(abs(u[k])); n=len(y)
    p=min(1.,float(2*np.exp(-6*stat**2/(n**3+n**2))))
    rows=[{'метод':'Pettitt (одна зміна рівня)','дата':df.date.iloc[k].date().isoformat(),'статистика':stat,'p_наближене':p,'застереження':'Автокореляція може змінювати значущість'}]
    # Supremum mean difference is a diagnostic, not a significance test.
    candidates=np.arange(min_segment,n-min_segment)
    diffs=np.abs(np.cumsum(y)[candidates-1]/candidates-(np.sum(y)-np.cumsum(y)[candidates-1])/(n-candidates))
    idx=int(candidates[np.argmax(diffs)])
    rows.append({'метод':'Максимальна різниця середніх (описово)','дата':df.date.iloc[idx].date().isoformat(),'статистика':float(diffs.max()),'p_наближене':np.nan,'застереження':'Без p-value; діагностичний показник'})
    return pd.DataFrame(rows)


def walkforward_ablation(frame, horizon=1, test_fraction=.2, refit_every=20, min_train=120):
    """Expanding-origin ablation with label embargo and identical evaluation origins.

    Historical diagnostics only: publication-time provenance remains unverified.
    """
    from sklearn.metrics import mean_squared_error
    if refit_every < 1:
        raise ValueError('refit_every має бути додатним.')
    df, cols = _matrix(frame, horizon)
    df = df.dropna(subset=cols + ['target']).reset_index(drop=True)
    boundary = int(len(df) * (1 - test_fraction))
    if boundary < min_train + horizon or len(df)-boundary < 30:
        raise ValueError('Недостатньо спостережень для walk-forward абляції.')
    grouped = {k:[c for c in cols if any(c == p or c.startswith(p) for p in prefixes)]
               for k,prefixes in GROUPS.items()}
    used = set(sum(grouped.values(), []))
    grouped['Інші числові ознаки'] = [c for c in cols if c not in used]
    configurations = {'Жодна (повна модель)':cols}
    configurations.update({f'Без: {k}':[c for c in cols if c not in v]
                           for k,v in grouped.items() if v and len(v)<len(cols)})
    test = df.iloc[boundary:].copy().reset_index(drop=True)
    predictions = {}
    for name, selected in configurations.items():
        model = None
        output = []
        for j, (_, origin) in enumerate(test.iterrows()):
            if model is None or j % refit_every == 0:
                # Only completed training labels, not just earlier feature dates.
                eligible = df.iloc[:boundary+j]
                train = eligible.loc[eligible.target_date < origin.date]
                if len(train) < min_train:
                    raise ValueError('Недостатньо відомих цілей для навчання.')
                model = HistGradientBoostingRegressor(max_iter=130,max_leaf_nodes=15,
                    l2_regularization=1,learning_rate=.055,random_state=42)
                model.fit(train[selected],train.target)
            output.append(float(model.predict(origin[selected].to_frame().T.astype(float))[0]))
        predictions[name] = np.asarray(output)
    truth = test.target.to_numpy(float)
    base = float(mean_absolute_error(truth,predictions['Жодна (повна модель)']))
    rows = []
    for name, pred in predictions.items():
        rows.append({'виключена_група':name,'MAE':float(mean_absolute_error(truth,pred)),
                     'RMSE':float(np.sqrt(mean_squared_error(truth,pred))),
                     'зміна_MAE_від_повної':float(mean_absolute_error(truth,pred))-base,
                     'тестових':len(test),'ознак':len(configurations[name]),
                     'горизонт':horizon,'refit_every':refit_every})
    return pd.DataFrame(rows)


def regime_strategy_comparison(frame, horizon=1, regime_date='2023-10-03',
                               test_fraction=.2, refit_every=20, min_train=120):
    """Compare full-history, current-regime, and regime-as-feature on same origins.

    Regime date is an externally chosen hypothesis, not a detected causal break.
    """
    from sklearn.metrics import mean_squared_error
    df, cols = _matrix(frame,horizon)
    df = df.dropna(subset=cols+['target']).reset_index(drop=True)
    boundary = int(len(df)*(1-test_fraction))
    regime_date = pd.Timestamp(regime_date)
    if len(df)-boundary<30 or boundary<min_train:
        raise ValueError('Недостатньо спостережень.')
    df['regime_indicator'] = (df.date>=regime_date).astype(int)
    test = df.iloc[boundary:].reset_index(drop=True)
    results=[]
    for name, strategy in [('Повна історія','full'),('Лише поточний режим','current'),
                           ('Режим як ознака','indicator')]:
        selected=cols+(['regime_indicator'] if strategy=='indicator' else [])
        model=None; predictions=[]; eligible_count=[]
        for j,(_, origin) in enumerate(test.iterrows()):
            eligible=df.iloc[:boundary+j]
            train=eligible.loc[eligible.target_date<origin.date]
            if strategy=='current':
                train=train.loc[train.regime_indicator==origin.regime_indicator]
            if len(train)<min_train:
                predictions.append(np.nan);eligible_count.append(len(train));continue
            if model is None or j%refit_every==0:
                model=HistGradientBoostingRegressor(max_iter=130,max_leaf_nodes=15,
                    l2_regularization=1,learning_rate=.055,random_state=42)
                model.fit(train[selected],train.target)
            predictions.append(float(model.predict(origin[selected].to_frame().T.astype(float))[0]))
            eligible_count.append(len(train))
        test[name]=predictions
    # Only origins with predictions from ALL strategies are comparable.
    valid=test.dropna(subset=['Повна історія','Лише поточний режим','Режим як ознака'])
    if len(valid)<30:
        raise ValueError('Менше 30 спільних прогнозів: змініть дату режиму або період.')
    for name in ['Повна історія','Лише поточний режим','Режим як ознака']:
        pred=valid[name].to_numpy(float);actual=valid.target.to_numpy(float)
        results.append({'стратегія':name,'MAE':float(mean_absolute_error(actual,pred)),
                        'RMSE':float(np.sqrt(mean_squared_error(actual,pred))),
                        'спільних_тестових':len(valid),'горизонт':horizon,
                        'дата_межі_режиму':regime_date.date().isoformat()})
    return pd.DataFrame(results)


def block_bootstrap_pettitt(frame, block_size=20, iterations=300, seed=42):
    """Exploratory block-resampling null distribution; NOT a formal regime proof.

    Centered circular blocks preserve local serial dependence approximately.
    """
    df=frame[['date','spread']].dropna().sort_values('date')
    y=df.spread.to_numpy(float)
    if len(y)<160 or block_size<2 or iterations<50:
        raise ValueError('Потрібно >=160 точок, block_size>=2, iterations>=50.')
    def statistic(x):
        n=len(x);r=stats.rankdata(x)
        return float(np.max(np.abs(2*np.cumsum(r)-np.arange(1,n+1)*(n+1))))
    observed=statistic(y)
    rng=np.random.default_rng(seed)
    centered=y-np.mean(y)
    n=len(y)
    sampled=[]
    for _ in range(iterations):
        starts=rng.integers(0,n,size=int(np.ceil(n/block_size)))
        indices=(starts[:,None]+np.arange(block_size)[None,:])%n
        sampled.append(statistic(centered[indices.ravel()[:n]]))
    p=(1+sum(s>=observed for s in sampled))/(iterations+1)
    return pd.DataFrame([{'метод':'Pettitt: круговий блоковий bootstrap (діагностика)',
                          'статистика':observed,'p_блокове_наближене':p,
                          'довжина_блоку':block_size,'повторів':iterations,
                          'застереження':'Евристичний bootstrap; залежить від довжини блоку та стаціонарності'}])
