import io, json, sqlite3
from pathlib import Path
import numpy as np
import pandas as pd
import requests
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'data' / 'forecast.sqlite3'
SERIES = ['official','cash_sell','interbank','interventions','policy_rate','reserves','cpi','eurusd']
DAILY = {'official','cash_sell','interbank','eurusd'}

def connect():
    DB.parent.mkdir(exist_ok=True)
    c=sqlite3.connect(DB)
    c.execute('''CREATE TABLE IF NOT EXISTS observations(series TEXT NOT NULL,currency TEXT NOT NULL,date TEXT NOT NULL,published_at TEXT NOT NULL,value REAL NOT NULL,source TEXT,PRIMARY KEY(series,currency,date))''')
    c.execute('''CREATE TABLE IF NOT EXISTS experiments(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,currency TEXT,model TEXT,horizon INTEGER,train_start TEXT,train_end TEXT,mae REAL,rmse REAL,direction_accuracy REAL,details TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS forecasts(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,currency TEXT,model TEXT,origin TEXT,horizon INTEGER,predicted_spread REAL)''')
    c.commit(); return c

def save_data(frame,series,currency,source):
    df=frame.copy()
    if 'date' not in df or 'value' not in df: raise ValueError('Потрібні колонки date та value')
    df['date']=pd.to_datetime(df['date'],errors='coerce').dt.normalize()
    df['value']=pd.to_numeric(df['value'],errors='coerce')
    if 'published_at' in df:
        df['published_at']=pd.to_datetime(df['published_at'],errors='coerce')
    else:
        lag=pd.offsets.BDay(1) if series in DAILY else pd.Timedelta(days=35)
        df['published_at']=df['date']+lag
    df=df.dropna(subset=['date','value','published_at'])
    df=df[np.isfinite(df['value'])]
    if series in {'official','cash_sell','interbank','eurusd','reserves','cpi'}: df=df[df.value>0]
    df=df.drop_duplicates('date',keep='last')
    rows=[(series,currency,str(x.date.date()),x.published_at.isoformat(),float(x.value),source) for x in df.itertuples(index=False)]
    with connect() as c: c.executemany('INSERT INTO observations VALUES (?,?,?,?,?,?) ON CONFLICT(series,currency,date) DO UPDATE SET published_at=excluded.published_at,value=excluded.value,source=excluded.source',rows)
    return len(rows)

def read_data(currency):
    with connect() as c: return pd.read_sql_query('SELECT * FROM observations WHERE currency=? ORDER BY date',c,params=[currency],parse_dates=['date','published_at'])

def nbu_download(currency,start,end):
    if currency not in ('USD','EUR','PLN','GBP','CZK'): raise ValueError('Валюта не підтримується')
    chunks=[]
    for left in pd.date_range(pd.Timestamp(start),pd.Timestamp(end),freq='90D'):
        right=min(left+pd.Timedelta(days=89),pd.Timestamp(end))
        url='https://bank.gov.ua/NBU_Exchange/exchange_site'
        response=requests.get(url,params={'start':left.strftime('%Y%m%d'),'end':right.strftime('%Y%m%d'),'valcode':currency,'sort':'exchangedate','order':'asc','json':''},timeout=35)
        response.raise_for_status()
        payload=response.json()
        if isinstance(payload,list): chunks.extend(payload)
    if not chunks:return pd.DataFrame(columns=['date','value'])
    out=[]
    for x in chunks:
        d=x.get('exchangedate') or x.get('date')
        v=x.get('rate')
        if d and v is not None:
            units=float(x.get('units') or 1)
            out.append({'date':pd.to_datetime(d,dayfirst=True),'value':float(v)/units})
    return pd.DataFrame(out).drop_duplicates('date') if out else pd.DataFrame(columns=['date','value'])

def snapshot(currency,cutoff=None):
    df=read_data(currency)
    if df.empty:return pd.DataFrame()
    if cutoff is not None: df=df[df.published_at<=pd.Timestamp(cutoff)]
    if df.empty:return pd.DataFrame()
    wide=df.pivot_table(index='date',columns='series',values='value',aggfunc='last').sort_index()
    if 'official' not in wide or 'cash_sell' not in wide:return pd.DataFrame()
    # Information known at each observation date, not the future value for the same date.
    # Target rows use the historical realized value, while predictors use as-of published values.
    target=wide[['official','cash_sell']].dropna().copy()
    target['spread']=target.cash_sell-target.official
    available={}
    for series in SERIES:
        part=df[df.series==series][['published_at','value']].sort_values('published_at')
        if part.empty:continue
        part=part.drop_duplicates('published_at',keep='last').set_index('published_at')['value']
        # As-of cutoff is close of previous business day to prevent same-day target leakage.
        query=target.index-pd.offsets.BDay(1)
        values=part.reindex(part.index.union(query)).sort_index().ffill().reindex(query).to_numpy()
        available['known_'+series]=values
    for k,v in available.items():target[k]=v
    return target

def features(wide):
    d=wide.copy().sort_index()
    for lag in [1,2,5,10,20]:d[f'spread_lag_{lag}']=d.spread.shift(lag)
    for win in [5,10,20]:
        d[f'spread_ma_{win}']=d.spread.shift(1).rolling(win).mean()
        d[f'spread_std_{win}']=d.spread.shift(1).rolling(win).std()
    d['weekday']=d.index.dayofweek
    d['month']=d.index.month
    d['regime_fixed']=(d.index<pd.Timestamp('2023-10-03')).astype(int)
    d['regime_july22']=(d.index>=pd.Timestamp('2022-07-21')).astype(int)
    return d

def model_columns(frame,mode='all',use_external=True):
    cols=[c for c in frame if c.startswith('spread_lag_') or c.startswith('spread_ma_') or c.startswith('spread_std_') or c in ('weekday','month')]
    if mode=='feature':cols+=['regime_fixed','regime_july22']
    if use_external:cols += [c for c in frame if c.startswith('known_')]
    return cols

def fit_predict(train,test,model,cols):
    if model=='Random Walk':return np.full(len(test),float(train.spread.iloc[-1]))
    if model=='Seasonal Naive':
        return np.full(len(test),float(train.spread.iloc[-min(5,len(train))]))
    if model in ('ARIMA','ARIMAX'):
        from statsmodels.tsa.arima.model import ARIMA
        ex=[c for c in cols if c.startswith('known_')] if model=='ARIMAX' else []
        if ex:
            a=train[ex].ffill().fillna(0);b=test[ex].ffill().fillna(0)
            fitted=ARIMA(train.spread,exog=a,order=(2,1,1)).fit()
            return np.asarray(fitted.forecast(steps=len(test),exog=b))
        return np.asarray(ARIMA(train.spread,order=(2,1,1)).fit().forecast(steps=len(test)))
    if model=='XGBoost':
        from xgboost import XGBRegressor
        est=XGBRegressor(n_estimators=180,max_depth=3,learning_rate=.04,objective='reg:squarederror',n_jobs=2,random_state=42)
    elif model=='LSTM':
        try:
            import tensorflow as tf
        except ImportError:raise ValueError('Для LSTM встановіть tensorflow у сумісному середовищі')
        tf.keras.utils.set_random_seed(42)
        from sklearn.preprocessing import StandardScaler
        scaler=StandardScaler()
        x=scaler.fit_transform(train[cols].fillna(0)); y=train.spread.to_numpy()
        net=tf.keras.Sequential([tf.keras.layers.Input(shape=(1,len(cols))),tf.keras.layers.LSTM(24),tf.keras.layers.Dense(1)])
        net.compile(optimizer='adam',loss='mae')
        net.fit(x.reshape(-1,1,len(cols)),y,epochs=25,batch_size=16,verbose=0,shuffle=False)
        return net.predict(scaler.transform(test[cols].fillna(0)).reshape(-1,1,len(cols)),verbose=0).ravel()
    else:
        est=HistGradientBoostingRegressor(max_iter=150,max_leaf_nodes=15,random_state=42)
    est.fit(train[cols].fillna(0),train.spread)
    return est.predict(test[cols].fillna(0))

def evaluate(currency,model,horizon,mode='all',use_external=True,min_train=90,step=5,max_folds=35):
    data=snapshot(currency)
    if len(data)<min_train+horizon+25:raise ValueError('Недостатньо даних для валідації. Завантажте довший історичний ряд.')
    d=features(data)
    cols=model_columns(d,mode,use_external)
    d=d.dropna(subset=['spread_lag_20'])
    if mode=='current':d=d[d.index>=pd.Timestamp('2023-10-03')]
    if len(d)<min_train+horizon+5:raise ValueError('Недостатньо даних у вибраному режимі')
    # Direct h-step-ahead supervised training; train labels only available by forecast origin.
    d['target']=d.spread.shift(-horizon)
    origins=list(range(min_train+horizon,len(d)-horizon,step))[-max_folds:]
    results=[]
    for i in origins:
        origin=d.index[i]
        train=d.iloc[:i-horizon+1].dropna(subset=['target']).copy()
        if len(train)<min_train:continue
        test=d.iloc[[i]].copy()
        if model in ('Random Walk','Seasonal Naive'):
            pred=float(d.spread.iloc[i]) if model=='Random Walk' else float(d.spread.iloc[max(0,i-5)])
        elif model in ('ARIMA','ARIMAX'):
            history=d.iloc[:i+1].copy()
            ex=[c for c in cols if c.startswith('known_')] if model=='ARIMAX' else []
            from statsmodels.tsa.arima.model import ARIMA
            # No future exogenous data: hold last observed values fixed.
            if ex:
                a=history[ex].ffill().fillna(0)
                future=pd.DataFrame(np.tile(a.iloc[-1].to_numpy(),(horizon,1)),columns=ex)
                pred=float(ARIMA(history.spread,exog=a,order=(2,1,1)).fit().forecast(horizon,exog=future).iloc[-1])
            else:pred=float(ARIMA(history.spread,order=(2,1,1)).fit().forecast(horizon).iloc[-1])
        else:
            train=train.rename(columns={'spread':'original_spread','target':'spread'})
            pred=float(fit_predict(train,test,model,cols)[0])
        actual=float(d.spread.iloc[i+horizon]); base=float(d.spread.iloc[i])
        results.append({'origin':origin,'target_date':d.index[i+horizon],'actual':actual,'prediction':pred,'origin_spread':base})
    if not results:raise ValueError('Недостатньо точок для оцінювання')
    r=pd.DataFrame(results)
    mae=float(mean_absolute_error(r.actual,r.prediction));rmse=float(np.sqrt(mean_squared_error(r.actual,r.prediction)))
    da=float(np.mean(np.sign(r.actual-r.origin_spread)==np.sign(r.prediction-r.origin_spread)))
    with connect() as c:
        c.execute('INSERT INTO experiments(currency,model,horizon,train_start,train_end,mae,rmse,direction_accuracy,details) VALUES(?,?,?,?,?,?,?,?,?)',(currency,model,horizon,str(d.index.min().date()),str(d.index.max().date()),mae,rmse,da,json.dumps({'mode':mode,'external':use_external,'folds':len(r)})))
    return r,{'MAE':mae,'RMSE':rmse,'Direction accuracy':da,'Folds':len(r)}

def dm_test(a,b,horizon=1):
    from scipy.stats import norm
    merged=a[['target_date','actual','prediction']].merge(b[['target_date','prediction']],on='target_date',suffixes=('_a','_b'))
    if len(merged)<8:return None
    diff=(merged.actual-merged.prediction_a)**2-(merged.actual-merged.prediction_b)**2
    x=np.asarray(diff,dtype=float); n=len(x); centered=x-x.mean(); lag=min(horizon-1,n-2)
    variance=float(np.mean(centered**2))
    for k in range(1,lag+1):variance+=2*(1-k/(lag+1))*float(np.mean(centered[k:]*centered[:-k]))
    if variance<=0:return None
    stat=float(x.mean()/np.sqrt(variance/n));return {'DM':stat,'p_value':float(2*norm.sf(abs(stat))),'n':n}
