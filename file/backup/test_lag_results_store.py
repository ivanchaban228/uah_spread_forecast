"""Storage roundtrip with temporary SQLite database, no user database modifications."""
import sqlite3
import tempfile
from pathlib import Path
import pandas as pd
import lag_results_store as store


def test_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/'test.sqlite3'
        original=store.connect
        store.connect=lambda: sqlite3.connect(db)
        try:
            scores=pd.DataFrame([{'horizon':1,'lag_days':0,'MAE':.12,'RMSE':.15,'n_test':10}])
            details=pd.DataFrame([{'origin_date':'2026-01-01','target_date':'2026-01-02','actual_spread':.5}])
            ident=store.save_lag_experiment('USD','2023-01-01','2026-09-30',1,False,scores,details)
            assert store.list_lag_experiments('USD')[0]['id']==ident
            s,d=store.load_lag_experiment(ident)
            assert s.iloc[0]['MAE']==.12 and len(d)==1
        finally:
            store.connect=original

if __name__=='__main__':
    test_roundtrip()
    print('OK: SQLite lag experiment roundtrip')
