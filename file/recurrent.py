"""Optional CPU-friendly LSTM/GRU walk-forward forecasts; PyTorch required.

At each refit, training labels must be known before the forecast origin.
Sequences are built from *past and current* feature rows only.
"""
import numpy as np
import pandas as pd


def recurrent_predictions(frame, detail, horizon, kind='LSTM', sequence_length=15,
                          refit_every=20, epochs=12, max_train=500):
    try:
        import torch
        from torch import nn
    except ImportError as exc:
        raise ImportError('Для LSTM/GRU встанови PyTorch: python -m pip install torch') from exc
    from forecasting import EXCLUDED, prepare
    if kind not in ('LSTM','GRU'): raise ValueError('kind must be LSTM or GRU')
    torch.set_num_threads(min(2,torch.get_num_threads()))
    torch.manual_seed(42)
    np.random.seed(42)
    try:
        torch.use_deterministic_algorithms(True)
    except Exception:
        pass
    raw=frame.sort_values('date').drop_duplicates('date').reset_index(drop=True).copy()
    raw['date']=pd.to_datetime(raw['date'])
    predictors=[c for c in raw if c not in EXCLUDED and pd.api.types.is_numeric_dtype(raw[c]) and raw[c].notna().any()]
    # Build sequences on the original feature timeline; do not jump over missing observations.
    numeric=raw[predictors].replace([np.inf,-np.inf],np.nan)
    valid=prepare(frame,horizon).set_index('date')
    date_to_index={date:i for i,date in enumerate(raw['date'])}
    seqs={}
    # Include ALL historical valid training origins, not only held-out origins.
    # Restrict eligibility below to labels published before each test origin.
    for origin in pd.to_datetime(valid.index):
        idx=date_to_index.get(origin)
        if idx is None or idx<sequence_length-1: continue
        window=numeric.iloc[idx-sequence_length+1:idx+1]
        if window.isna().any().any(): continue
        seqs[origin]=window.to_numpy(dtype=np.float32)
    class Net(nn.Module):
        def __init__(self, features):
            super().__init__()
            layer=nn.LSTM if kind=='LSTM' else nn.GRU
            self.rnn=layer(features,24,batch_first=True)
            self.head=nn.Linear(24,1)
        def forward(self,x):
            output=self.rnn(x)[0]
            return self.head(output[:,-1,:]).squeeze(-1)
    predictions=[]; model=None; last_fit=-refit_every
    for j, row in detail.reset_index(drop=True).iterrows():
        origin=pd.Timestamp(row['origin_date'])
        if origin not in seqs:
            predictions.append(np.nan);continue
        if model is None or j-last_fit>=refit_every:
            eligible=valid.loc[valid['target_date']<origin]
            dates=[d for d in eligible.index if d in seqs]
            dates=dates[-max_train:]
            if len(dates)<100:
                predictions.append(np.nan);continue
            X=np.stack([seqs[d] for d in dates])
            y=valid.loc[dates,'target'].to_numpy(dtype=np.float32)
            mu=X.mean(axis=(0,1),keepdims=True)
            sd=X.std(axis=(0,1),keepdims=True).clip(min=1e-5)
            ymu=float(y.mean());ysd=max(float(y.std()),1e-5)
            train_x=torch.from_numpy((X-mu)/sd)
            train_y=torch.from_numpy((y-ymu)/ysd)
            model=Net(len(predictors))
            optim=torch.optim.Adam(model.parameters(),lr=.004,weight_decay=.0001)
            model.train()
            for _ in range(epochs):
                # Chronological batches; no validation/test labels used.
                for start in range(0,len(train_x),64):
                    optim.zero_grad()
                    loss=((model(train_x[start:start+64])-train_y[start:start+64])**2).mean()
                    loss.backward()
                    nn.utils.clip_grad_norm_(model.parameters(),1.0)
                    optim.step()
            model.eval();last_fit=j
        with torch.no_grad():
            x=torch.from_numpy((seqs[origin][None,:,:]-mu)/sd)
            predictions.append(float(model(x).item()*ysd+ymu))
    return np.asarray(predictions,dtype=float)
