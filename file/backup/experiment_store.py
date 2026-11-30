"""Local durable storage for actual completed model evaluations (no synthetic results)."""
from pathlib import Path
from datetime import datetime, timezone
import json, uuid
import pandas as pd

ROOT = Path(__file__).resolve().parent / 'data' / 'experiment_results'

def save_forecast(scores, predictions, metadata, currency, start, end, horizon, mode, refit_every):
    ROOT.mkdir(parents=True, exist_ok=True)
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'_'+uuid.uuid4().hex[:8]
    entry={'id':run_id,'created_utc':datetime.now(timezone.utc).isoformat(),
           'currency':str(currency),'start':str(start),'end':str(end),'horizon':int(horizon),
           'evaluation_mode':str(mode),'refit_every':int(refit_every),
           'metadata':metadata,'experimental':True,'historical_publication_dates_verified':False}
    predictions.to_csv(ROOT/(run_id+'_predictions.csv'),index=False,encoding='utf-8-sig')
    scores.to_csv(ROOT/(run_id+'_scores.csv'),index=False,encoding='utf-8-sig')
    (ROOT/(run_id+'.json')).write_text(json.dumps(entry,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    return entry

def list_forecasts(currency=None):
    if not ROOT.exists():return []
    runs=[]
    for path in ROOT.glob('*.json'):
        try:
            entry=json.loads(path.read_text(encoding='utf-8'))
            if currency is not None and entry.get('currency')!=currency:continue
            ident=entry.get('id','')
            if ident!=path.stem:continue
            if not (ROOT/(ident+'_predictions.csv')).is_file():continue
            runs.append(entry)
        except (OSError,ValueError,TypeError):continue
    return sorted(runs,key=lambda x:x.get('created_utc',''),reverse=True)

def load_forecast(entry):
    ident=entry['id']
    if not ident or '/' in ident or '\\' in ident or '..' in ident:raise ValueError('Некоректний ID експерименту')
    return pd.read_csv(ROOT/(ident+'_predictions.csv'),encoding='utf-8-sig')
