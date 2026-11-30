"""Reproducible experiment audit and reporting utilities; no network calls."""
from datetime import datetime, timezone
import hashlib, json
import numpy as np
import pandas as pd


def fingerprint(frame):
    if frame is None or frame.empty: return None
    return hashlib.sha256(pd.util.hash_pandas_object(frame.reset_index(drop=True),index=True).values.tobytes()).hexdigest()


def leakage_audit(detail, horizon=None):
    """Audit observable date and train-label chronology; not a proof of source PIT validity."""
    issues=[]
    if detail is None or detail.empty: return pd.DataFrame([{'перевірка':'Дані','статус':'НЕ ПРОЙДЕНО','деталі':'Немає прогнозів'}])
    d=detail.copy()
    for c in ('origin_date','target_date','last_train_target'):
        if c in d: d[c]=pd.to_datetime(d[c],errors='coerce')
    tests=[]
    def add(name,ok,note): tests.append({'перевірка':name,'статус':'ПРОЙДЕНО' if ok else 'НЕ ПРОЙДЕНО','деталі':note})
    if {'origin_date','target_date'}.issubset(d):
        add('Ціль пізніше дати прогнозу',bool((d.target_date>d.origin_date).all()),'Усі тестові дати повинні бути пізніше origin_date')
        add('Без повторних дат прогнозу',not d.origin_date.duplicated().any(),'Один прогноз на кожну дату та модель у широкому форматі')
    else: add('Часова структура',False,'Відсутні origin_date / target_date')
    if {'origin_date','last_train_target'}.issubset(d):
        add('Навчальні цілі перед прогнозом',bool((d.last_train_target<d.origin_date).all()),'Усі відомі навчальні target_date повинні передувати origin_date')
    else: add('Навчальні цілі перед прогнозом',False,'Немає last_train_target — перевірка недоступна')
    pred=[c for c in d if c.startswith('pred_')]
    add('Наявність прогнозів',bool(pred),'Колонки pred_*: '+str(len(pred)))
    if 'actual_spread' in d: add('Наявність фактичних значень',bool(pd.to_numeric(d.actual_spread,errors='coerce').notna().any()),'actual_spread')
    add('Історична доступність джерел',False,'Дати публікації макроданих незалежно не підтверджені; автоматично не сертифікується')
    return pd.DataFrame(tests)


def common_model_metrics(detail):
    """Evaluate models on exact intersection of finite predictions, without filling gaps."""
    if detail is None or detail.empty or 'actual_spread' not in detail: return pd.DataFrame(),pd.DataFrame()
    preds=[c for c in detail if c.startswith('pred_')]
    if not preds:return pd.DataFrame(),pd.DataFrame()
    d=detail.copy()
    for c in preds+['actual_spread']: d[c]=pd.to_numeric(d[c],errors='coerce')
    d=d.replace([np.inf,-np.inf],np.nan).dropna(subset=preds+['actual_spread'])
    if d.empty:return pd.DataFrame(),d
    rows=[]
    for c in preds:
        err=d[c]-d.actual_spread
        direction=np.nan
        if 'origin_spread' in d:
            direction=float(np.mean(np.sign(d[c]-d.origin_spread)==np.sign(d.actual_spread-d.origin_spread)))
        rows.append({'модель':c[5:],'тестових':len(d),'MAE':float(err.abs().mean()),'RMSE':float(np.sqrt(np.mean(err**2))),'точність_напряму':direction})
    return pd.DataFrame(rows).sort_values('MAE'),d


def stability(detail, prediction_col):
    if detail is None or detail.empty or prediction_col not in detail:return pd.DataFrame()
    d=detail.copy()
    date_col='target_date' if 'target_date' in d else 'origin_date'
    d[date_col]=pd.to_datetime(d[date_col],errors='coerce')
    d['error']=(pd.to_numeric(d[prediction_col],errors='coerce')-pd.to_numeric(d.actual_spread,errors='coerce')).abs()
    d=d.dropna(subset=[date_col,'error'])
    if d.empty:return pd.DataFrame()
    d['місяць']=d[date_col].dt.to_period('M').astype(str)
    return d.groupby('місяць',as_index=False).agg(MAE=('error','mean'),тестових=('error','size'))


def interval_coverage(detail, prediction_col, alpha=.1):
    """Historical chronological split conformal calibration; exploratory, not future guarantee."""
    d=detail.copy()
    d['target_date']=pd.to_datetime(d['target_date'],errors='coerce')
    d=d.sort_values('target_date')
    d['abs_error']=(pd.to_numeric(d[prediction_col],errors='coerce')-pd.to_numeric(d.actual_spread,errors='coerce')).abs()
    d=d.dropna(subset=['abs_error','target_date'])
    cut=int(len(d)*.6)
    if cut<30 or len(d)-cut<15:return None
    calibration=d.iloc[:cut]
    validation=d.iloc[cut:].copy()
    n=len(calibration)
    q=float(np.quantile(calibration.abs_error,min(1.,np.ceil((n+1)*(1-alpha))/n),method='higher'))
    validation['нижня']=validation[prediction_col]-q
    validation['верхня']=validation[prediction_col]+q
    cover=float(((validation.actual_spread>=validation['нижня'])&(validation.actual_spread<=validation['верхня'])).mean())
    return {'півширина':q,'покриття_валідації':cover,'калібрувальних':n,'валідаційних':len(validation),'інтервали':validation}


def passport(meta,detail=None):
    return {'created_utc':datetime.now(timezone.utc).isoformat(),'project':'UAH Spread Forecast','experimental':True,'historical_publication_dates_verified':False,'data_sha256':fingerprint(detail),**meta}


def json_bytes(data):return json.dumps(data,ensure_ascii=False,indent=2,default=str).encode('utf-8')
