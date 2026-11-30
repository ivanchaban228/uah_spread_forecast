"""Durable SQLite storage of completed macro-publication-lag model experiments."""
import json
from datetime import datetime, timezone
import pandas as pd
from storage import connect


def _schema(c):
    c.execute('''CREATE TABLE IF NOT EXISTS lag_experiment_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_utc TEXT NOT NULL,
        currency TEXT NOT NULL,
        period_start TEXT NOT NULL,
        period_end TEXT NOT NULL,
        horizon INTEGER NOT NULL,
        verified_only INTEGER NOT NULL,
        scores_json TEXT NOT NULL,
        details_json TEXT NOT NULL
    )''')


def save_lag_experiment(currency, start, end, horizon, verified_only, scores, details):
    if scores.empty or details.empty:
        raise ValueError('Не можна зберегти порожній експеримент')
    with connect() as c:
        _schema(c)
        cur=c.execute('''INSERT INTO lag_experiment_runs
            (created_utc,currency,period_start,period_end,horizon,verified_only,scores_json,details_json)
            VALUES (?,?,?,?,?,?,?,?)''',
            (datetime.now(timezone.utc).isoformat(),str(currency),str(start),str(end),
             int(horizon),int(bool(verified_only)),
             scores.to_json(orient='records',date_format='iso'),
             details.to_json(orient='records',date_format='iso')))
        return cur.lastrowid


def list_lag_experiments(currency=None):
    with connect() as c:
        _schema(c)
        if currency:
            rows=c.execute('''SELECT id,created_utc,currency,period_start,period_end,horizon,verified_only
                              FROM lag_experiment_runs WHERE currency=? ORDER BY id DESC''',(currency,)).fetchall()
        else:
            rows=c.execute('''SELECT id,created_utc,currency,period_start,period_end,horizon,verified_only
                              FROM lag_experiment_runs ORDER BY id DESC''').fetchall()
    return [dict(zip(('id','created_utc','currency','start','end','horizon','verified_only'),r)) for r in rows]


def load_lag_experiment(run_id):
    with connect() as c:
        _schema(c)
        row=c.execute('SELECT scores_json,details_json FROM lag_experiment_runs WHERE id=?',(int(run_id),)).fetchone()
    if row is None:
        raise ValueError('Експеримент не знайдено')
    return pd.DataFrame(json.loads(row[0])),pd.DataFrame(json.loads(row[1]))
