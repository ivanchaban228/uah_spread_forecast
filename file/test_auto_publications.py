import tempfile
from pathlib import Path
import storage
from auto_publications import estimated_date,populate_estimates,evidence_coverage

def test_estimated_rules():
    assert str(estimated_date('cpi','2024-02-01'))=='2024-03-15'
    assert str(estimated_date('reserves','2024-02-29'))=='2024-03-12'
    assert str(estimated_date('interbank','2024-02-29'))=='2024-03-01'

def test_sqlite_update_is_idempotent_and_preserves_existing():
    with tempfile.TemporaryDirectory() as t:
        old=storage.DB
        storage.DB=Path(t)/'research.sqlite3'
        try:
            with storage.connect() as c:
                c.execute("INSERT INTO observations(source,currency,date,value) VALUES ('cpi','UAH','2024-02-01',101.2)")
                c.execute("INSERT INTO observations(source,currency,date,value,published_at) VALUES ('reserves','USD','2024-02-01',100,'2024-03-09')")
            assert populate_estimates()['cpi']==1
            assert populate_estimates()['cpi']==0
            with storage.connect() as c:
                assert c.execute("SELECT published_at FROM observations WHERE source='cpi'").fetchone()[0]=='2024-03-15'
                assert c.execute("SELECT published_at FROM observations WHERE source='reserves'").fetchone()[0]=='2024-03-09'
                assert c.execute("SELECT evidence_type FROM publication_evidence").fetchone()[0]=='estimated'
        finally:
            storage.DB=old
