"""Diebold-Mariano comparison of aligned forecast errors (exploratory)."""
import numpy as np
import pandas as pd
from scipy.stats import t as student_t


def compare_forecasts(detail, horizon, loss='squared', baseline='ARIMAX (календар)'):
    """Two-sided DM with Bartlett HAC lag h-1 and Harvey et al. small-sample adjustment.

    One row per forecast origin, aligned on target date. Positive DM means
    the comparison model has *larger* loss than the baseline.
    """
    if loss not in ('squared', 'absolute'):
        raise ValueError('loss must be squared or absolute')
    columns=[c for c in detail if c.startswith('pred_')]
    reference='pred_'+baseline
    if reference not in columns:
        raise ValueError('Базова модель відсутня у прогнозах')
    rows=[]
    for c in columns:
        if c==reference: continue
        x=detail[['actual_spread',reference,c]].apply(pd.to_numeric,errors='coerce').dropna()
        n=len(x)
        if n < max(30, 2*horizon+5):
            rows.append({'model':c[5:],'baseline':baseline,'n':n,'DM':np.nan,'p_value':np.nan,'mean_loss_difference':np.nan,'note':'Замало парних прогнозів'})
            continue
        e0=x['actual_spread'].to_numpy()-x[reference].to_numpy()
        e1=x['actual_spread'].to_numpy()-x[c].to_numpy()
        d=(e1**2-e0**2) if loss=='squared' else (np.abs(e1)-np.abs(e0))
        centered=d-d.mean()
        lag=min(horizon-1,n-1)
        # Bartlett-weighted HAC estimate for overlapping forecast horizons.
        variance=float(np.dot(centered,centered)/n)
        for k in range(1,lag+1):
            gamma=float(np.dot(centered[k:],centered[:-k])/n)
            variance+=2*(1-k/(lag+1))*gamma
        correction=(n+1-2*horizon+horizon*(horizon-1)/n)/n
        if variance<=1e-14 or correction<=0:
            dm=p=np.nan
            note='Нульова/неприпустима HAC-дисперсія'
        else:
            dm=float(d.mean()/np.sqrt(variance/n)*np.sqrt(correction))
            p=float(2*student_t.sf(abs(dm),df=n-1))
            note='Попередній результат; перевірити point-in-time'
        rows.append({'model':c[5:],'baseline':baseline,'n':n,'DM':dm,'p_value':p,'mean_loss_difference':float(d.mean()),'note':note})
    return pd.DataFrame(rows)
