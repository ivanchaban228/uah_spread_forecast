"""SQLite store of genuine observations and fetch status."""
import sqlite3
from pathlib import Path
import pandas as pd
DB = Path(__file__).resolve().parent / 'data' / 'research.sqlite3'

def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c=sqlite3.connect(DB)
    c.execute('''CREATE TABLE IF NOT EXISTS observations (
      source TEXT NOT NULL, currency TEXT NOT NULL, date TEXT NOT NULL,
      value REAL NOT NULL, published_at TEXT, retrieved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(source,currency,date))''')
    c.execute('''CREATE TABLE IF NOT EXISTS checked_dates (
      source TEXT NOT NULL,currency TEXT NOT NULL,date TEXT NOT NULL,
      status TEXT NOT NULL,checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(source,currency,date))''')
    return c

def save(source,currency,frame,date_col='date',value_col='value',publication_col=None):
    if frame.empty: return 0
    rows=[]
    for _,r in frame.iterrows():
        d=pd.to_datetime(r[date_col],errors='coerce')
        v=pd.to_numeric(r[value_col],errors='coerce')
        if pd.isna(d) or pd.isna(v): continue
        pub=None
        if publication_col and publication_col in frame and pd.notna(r[publication_col]):
            pub=str(pd.to_datetime(r[publication_col]).date())
        rows.append((source,currency,str(d.date()),float(v),pub))
    with connect() as c:
        c.executemany('''INSERT INTO observations(source,currency,date,value,published_at)
          VALUES(?,?,?,?,?) ON CONFLICT(source,currency,date) DO UPDATE SET
          value=excluded.value,published_at=COALESCE(excluded.published_at,observations.published_at),retrieved_at=CURRENT_TIMESTAMP''',rows)
    return len(rows)

def mark_checked(source,currency,dates,status='unavailable'):
    with connect() as c:
        c.executemany('''INSERT INTO checked_dates(source,currency,date,status) VALUES(?,?,?,?)
          ON CONFLICT(source,currency,date) DO UPDATE SET status=excluded.status,checked_at=CURRENT_TIMESTAMP''',
          [(source,currency,str(d),status) for d in dates])

def checked(source,currency,start,end):
    with connect() as c:
        return {x[0] for x in c.execute('SELECT date FROM checked_dates WHERE source=? AND currency=? AND date BETWEEN ? AND ?', (source,currency,str(start),str(end)))}

def load(source,currency,start,end):
    with connect() as c:
        return pd.read_sql_query('''SELECT date,value,published_at,retrieved_at FROM observations
          WHERE source=? AND currency=? AND date BETWEEN ? AND ? ORDER BY date''',
          c,params=(source,currency,str(start),str(end)),parse_dates=['date'])

def all_sources():
    with connect() as c:
        return pd.read_sql_query('''SELECT source,currency,COUNT(*) observations,MIN(date) first_date,
          MAX(date) last_date FROM observations GROUP BY source,currency ORDER BY source,currency''',c)


def load_history(source,currency,end):
    """Load all available historical releases up to end, including pre-window events."""
    with connect() as c:
        return pd.read_sql_query('''SELECT date,value,published_at,retrieved_at FROM observations WHERE source=? AND currency=? AND date<=? ORDER BY date''',c,params=(source,currency,str(end)),parse_dates=['date'])

def publication_coverage():
    """Distinguish documented evidence, estimated availability and missing metadata."""
    with connect() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS publication_evidence (
          source TEXT NOT NULL, currency TEXT NOT NULL, date TEXT NOT NULL,
          published_at TEXT NOT NULL, evidence_type TEXT NOT NULL,
          evidence_note TEXT NOT NULL, evidence_url TEXT,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY(source,currency,date))""")
        return pd.read_sql_query("""SELECT o.source,o.currency,COUNT(*) AS total,
          SUM(CASE WHEN e.evidence_type='verified' AND o.published_at IS NOT NULL THEN 1 ELSE 0 END) AS verified_publications,
          SUM(CASE WHEN e.evidence_type='estimated' AND o.published_at IS NOT NULL THEN 1 ELSE 0 END) AS estimated_publications,
          SUM(CASE WHEN o.published_at IS NOT NULL AND e.evidence_type IS NULL THEN 1 ELSE 0 END) AS legacy_unclassified,
          SUM(CASE WHEN o.published_at IS NULL THEN 1 ELSE 0 END) AS missing_dates
          FROM observations o LEFT JOIN publication_evidence e
          ON e.source=o.source AND e.currency=o.currency AND e.date=o.date
          GROUP BY o.source,o.currency ORDER BY o.source,o.currency""",c)
