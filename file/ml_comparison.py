# -*- coding: utf-8 -*-
"""Exploratory multi-model walk-forward comparison; monthly release dates remain provisional."""
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.ensemble import HistGradientBoostingRegressor
from statsmodels.tsa.arima.model import ARIMA
from ml_forecasting import load_features, DATA

MODELS=['Випадкове блукання','Сезонна наївна','ARIMA','ARIMAX','Gradient Boosting','LSTM','GRU']

def _nn_predict(kind, xtrain, ytrain, xtest, seed=42):
    import torch
    from torch import nn
    torch.manual_seed(seed)
    torch.set_num_threads(1)
    mu=xtrain.mean(axis=(0,1)); sd=xtrain.std(axis=(0,1));sd[sd<1e-8]=1
    ym=ytrain.mean();ys=ytrain.std() or 1.
    x=torch.tensor(np.clip((xtrain-mu)/sd,-8,8),dtype=torch.float32)
    y=torch.tensor((ytrain-ym)/ys,dtype=torch.float32).view(-1,1)
    xt=torch.tensor(np.clip((xtest-mu)/sd,-8,8),dtype=torch.float32)
    class Net(nn.Module):
        def __init__(self):
            super().__init__(); self.rnn=(nn.LSTM if kind=='LSTM' else nn.GRU)(x.shape[-1],12,batch_first=True);self.head=nn.Linear(12,1)
        def forward(self,z):return self.head(self.rnn(z)[0][:,-1,:])
    if xtrain.ndim!=3 or xtest.ndim!=3 or xtrain.shape[1:]!=xtest.shape[1:] or len(xtrain)!=len(ytrain):
        raise ValueError('LSTM/GRU: некоректна форма часових послідовностей')
    if not np.isfinite(xtrain).all() or not np.isfinite(ytrain).all() or not np.isfinite(xtest).all():
        raise ValueError('LSTM/GRU: послідовність містить NaN або Inf')
    net=Net();opt=torch.optim.Adam(net.parameters(),lr=.015)
    for _ in range(35):
        opt.zero_grad();loss=((net(x)-y)**2).mean();loss.backward();opt.step()
    net.eval()
    with torch.no_grad():return float(net(xt).item()*ys+ym)

def _dm(a,b,h):
    # Two-sided Diebold-Mariano, squared error loss, HAC variance with overlap lag h-1.
    d=np.asarray(a,dtype=float)**2-np.asarray(b,dtype=float)**2
    n=len(d)
    if n<12:return np.nan,np.nan
    z=d-d.mean();lag=min(h-1,n-2)
    v=float(z@z/n)
    for k in range(1,lag+1):v+=2*(1-k/(lag+1))*float(z[k:]@z[:-k]/n)
    if v<=1e-14:return np.nan,np.nan
    stat=float(d.mean()/np.sqrt(v/n));return stat,float(2*norm.sf(abs(stat)))

def compare(start='2022-01-01',end='2026-10-30',horizons=(1,5,20),tests=60,progress=None):
    frame=load_features().sort_values('date').reset_index(drop=True)
    frame=frame[(frame.date>=pd.Timestamp(start)) & (frame.date<=pd.Timestamp(end))].reset_index(drop=True)
    predictors=[c for c in frame.columns if c not in ('date','target')]
    # A complete predictor row may start later because of publication-lag assumptions.
    summaries=[]; predictions=[]; dm_rows=[]; warnings=[]
    for h in horizons:
        if progress:progress(f'Горизонт {h}: підготовка...')
        f=frame.copy();f['future']=f.target.shift(-h);f['future_date']=f.date.shift(-h)
        f=f.dropna(subset=predictors+['future','future_date']).reset_index(drop=True)
        if len(f)<160:raise ValueError(f'Горизонт {h}: лише {len(f)} повних рядків; потрібно щонайменше 160')
        n=min(int(tests), max(12, len(f)//4)); origins=range(len(f)-n,len(f))
        X=f[predictors].to_numpy(float);y=f.future.to_numpy(float)
        dates=f.date.to_numpy(dtype='datetime64[ns]');future_dates=f.future_date.to_numpy(dtype='datetime64[ns]')
        result={m:[] for m in MODELS};actual=[];known=[];target_dates=[];origin_dates=[];training_ends=[]
        cache={}
        for k,i in enumerate(origins):
            # Embargo: training target must be known by the origin (prior business observation).
            valid=np.flatnonzero(future_dates[:i]<dates[i]);valid=valid[-420:]
            if len(valid)<100:continue
            if progress and k%6==0:progress(f'Горизонт {h}: {k+1}/{n} точок walk-forward...')
            current=float(f.target.iloc[i-1]);season=float(f.target.iloc[max(0,i-5)])
            pred={'Випадкове блукання':current,'Сезонна наївна':season}
            # ARIMA/ARIMAX fitted to direct-horizon target, with predictors available at origin.
            # Refit at every origin for strictly expanding walk-forward.
            yy=y[valid]
            xx=X[valid]; xt=X[i:i+1]
            for name,exog in [('ARIMA',False),('ARIMAX',True)]:
                try:
                    if exog:
                        # Few well-scaled economic features, no contemporaneous unknown observations.
                        cols=[predictors.index(c) for c in ('spread_lag_1','eur_usd','mid','key_rate_percent') if c in predictors]
                        mu=xx[:,cols].mean(0);sd=xx[:,cols].std(0);sd[sd<1e-8]=1
                        xex=np.clip((xx[:,cols]-mu)/sd,-8,8);xnext=np.clip((xt[:,cols]-mu)/sd,-8,8)
                        fitted=ARIMA(yy,order=(1,0,0),exog=xex).fit(method_kwargs={'maxiter':40})
                        pred[name]=float(fitted.forecast(1,exog=xnext)[0])
                    else:
                        fitted=ARIMA(yy,order=(1,1,0)).fit(method_kwargs={'maxiter':40})
                        pred[name]=float(fitted.forecast(1)[0])
                except Exception as e:raise RuntimeError(f'{name} не вдалося навчити: {e}') from e
            boost=HistGradientBoostingRegressor(max_iter=65,max_leaf_nodes=12,l2_regularization=3,random_state=42)
            boost.fit(xx,yy);pred['Gradient Boosting']=float(boost.predict(xt)[0])
            # Real temporal sequences: each sample has 10 preceding observed sessions.
            sequence_len=10
            seq_train=np.stack([X[j-sequence_len+1:j+1] for j in valid if j>=sequence_len-1])
            seq_y=np.asarray([y[j] for j in valid if j>=sequence_len-1])
            seq_test=X[i-sequence_len+1:i+1][None,:,:]
            for name in ('LSTM','GRU'):
                pred[name]=_nn_predict(name,seq_train,seq_y,seq_test)
            actual.append(float(y[i]));known.append(current);target_dates.append(str(pd.Timestamp(future_dates[i]).date()));origin_dates.append(str(pd.Timestamp(dates[i]).date()));training_ends.append(str(pd.Timestamp(future_dates[valid[-1]]).date()))
            for name in MODELS:result[name].append(pred[name])
        actual=np.asarray(actual);known=np.asarray(known)
        if len(actual)<12:raise ValueError(f'Горизонт {h}: недостатньо тестових прогнозів')
        for name in MODELS:
            p=np.asarray(result[name]);err=actual-p
            summaries.append({'horizon':h,'model':name,'MAE':float(np.abs(err).mean()),'RMSE':float(np.sqrt(np.mean(err**2))),
                              'direction_accuracy':float(np.mean(np.sign(actual-known)==np.sign(p-known))), 'n_test':len(actual),'first_test_date':target_dates[0],'last_test_date':target_dates[-1]})
            for j,day in enumerate(target_dates):predictions.append({'horizon':h,'model':name,'date':day,'actual':actual[j],'predicted':p[j],'last_known':known[j],'origin_date':origin_dates[j],'training_last_target_date':training_ends[j],
                               'error':float(actual[j]-p[j]),'absolute_error':float(abs(actual[j]-p[j]))})
        for name in MODELS[1:]:
            stat,pvalue=_dm(actual-np.asarray(result[name]),actual-np.asarray(result[MODELS[0]]),h)
            dm_rows.append({'horizon':h,'model':name,'baseline':MODELS[0],'DM_stat':stat,'p_value':pvalue,'n_test':len(actual),'first_test_date':target_dates[0],'last_test_date':target_dates[-1]})
    from ml_forecasting import publication_audit
    audit=publication_audit()
    missing=audit[(audit.source.isin(('balance_billion_usd','gross_reserves_usd_bn','cpi_index_prev_month')))&(audit.missing_dates>0)]
    if len(missing):warnings.append('Для місячних джерел відсутні фактичні дати публікації (частково/повністю); застосовано умовну затримку 45 днів. Перевірте ml_publication_audit.csv.')
    warnings.append('Горизонти рахуються в наступних спостережених будніх датах, не за офіційним календарем торгів.')
    warnings.append('LSTM/GRU використовують послідовності з 10 попередніх спостережень; архітектура й гіперпараметри базові, без nested tuning.')
    warnings.append('DM використовує асимптотичну нормальну апроксимацію та порівнює кожну модель із випадковим блуканням; інтерпретувати разом із p-value та розміром вибірки.')
    warnings.append('Тест DM для перекривних горизонтів використовує HAC оцінку; мала кількість прогнозів обмежує достовірність.')
    return pd.DataFrame(summaries),pd.DataFrame(predictions),pd.DataFrame(dm_rows),warnings

# Exploratory controlled ablation and regime comparisons; never reuse in-sample metrics.
def additional_studies(start='2022-01-01',end='2026-08-26',horizon=5,tests=60,progress=None):
    """Same out-of-sample target dates across scenarios; refit on past-only data."""
    frame=load_features().sort_values('date').reset_index(drop=True)
    frame=frame[(frame.date>=pd.Timestamp(start))&(frame.date<=pd.Timestamp(end))].copy().reset_index(drop=True)
    frame['future']=frame.target.shift(-horizon)
    frame['future_date']=frame.date.shift(-horizon)
    predictors=[c for c in frame if c not in ('date','target','future','future_date')]
    frame=frame.dropna(subset=predictors+['future','future_date']).reset_index(drop=True)
    if len(frame)<200:raise ValueError('Недостатньо спостережень для додаткового дослідження')
    n=min(int(tests),max(12,len(frame)//5))
    origin_indices=list(range(len(frame)-n,len(frame)))
    source_cols=['usd_nbu','cash_usd_privat_sale','eur_usd','key_rate_percent','mid','balance_billion_usd','gross_reserves_usd_bn','cpi_index_prev_month']
    # Cash and official rates are already embedded in the target and its lags;
    # removing these exogenous columns does not remove their contribution to the target.
    scenarios=[('Абляція','Усі доступні ознаки',predictors,'rolling')]
    for source in source_cols:
        if source in predictors:
            scenarios.append(('Абляція','Без ознаки '+source,[c for c in predictors if c!=source],'rolling'))
    scenarios.extend([('Режими','Уся доступна історія',predictors,'all'),
                      ('Режими','Лише керована гнучкість (з 03.10.2023)',predictors,'recent'),
                      ('Режими','Без індикаторів режиму',[c for c in predictors if not c.startswith('regime_')],'all')])
    result=[]
    for scenario_number,(study,name,cols,train_mode) in enumerate(scenarios,1):
        if progress is not None: progress(scenario_number,len(scenarios),name)
        X=frame[cols].to_numpy(float);y=frame.future.to_numpy(float)
        errs=[]
        for i in origin_indices:
            known=(frame.future_date.iloc[:i]<frame.date.iloc[i]).to_numpy()
            valid=np.flatnonzero(known)
            if train_mode=='rolling':valid=valid[-420:]
            elif train_mode=='recent':valid=valid[(frame.date.iloc[valid]>=pd.Timestamp('2023-10-03')).to_numpy()]
            if len(valid)<100:continue
            model=HistGradientBoostingRegressor(max_iter=65,max_leaf_nodes=12,l2_regularization=3,random_state=42)
            model.fit(X[valid],y[valid]);errs.append(abs(float(y[i])-float(model.predict(X[i:i+1])[0])))
        if len(errs)<12:continue
        result.append({'study':study,'scenario':name,'horizon':horizon,'MAE':float(np.mean(errs)),'n_test':len(errs)})
    output=pd.DataFrame(result)
    if output.empty:raise ValueError('Не вдалося отримати порівнювані сценарії')
    if output.n_test.nunique()!=1:
        raise ValueError('Сценарії мають різну кількість тестових дат — порівняння невалідне')
    return output


def stability_report(predictions):
    """Chronological thirds of the SAME out-of-sample predictions (not independent backtests)."""
    rows=[]
    for (h,m),group in predictions.groupby(['horizon','model']):
        g=group.sort_values('date').reset_index(drop=True)
        for idx,part in enumerate(np.array_split(g,3),1):
            if part.empty:continue
            error=part.actual.to_numpy()-part.predicted.to_numpy()
            rows.append({'horizon':h,'model':m,'period':idx,'start_date':part.date.iloc[0],
                         'end_date':part.date.iloc[-1],'n_test':len(part),
                         'MAE':float(np.abs(error).mean()),'RMSE':float(np.sqrt(np.mean(error**2)))})
    return pd.DataFrame(rows)
