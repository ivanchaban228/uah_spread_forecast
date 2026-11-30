"""Conservative, explicitly ESTIMATED availability dates, never represented as verified releases.

Dates are heuristics for sensitivity analysis, NOT archival evidence. Running twice is idempotent.
"""
from datetime import date, timedelta
import calendar
import sqlite3
import pandas as pd
from storage import connect
from macro_integration import MACRO_SOURCES

RULES = {
 'interbank': ('next_calendar_day', 'Котирування закриття Мінфіну: наступний календарний день (припущення)'),
 'interventions': ('month_end_plus_10', 'Місячні інтервенції: 10 календарних днів після кінця місяця (припущення)'),
 'reserves': ('month_end_plus_12', 'Міжнародні резерви: 12 календарних днів після кінця місяця (припущення)'),
 'cpi': ('month_end_plus_15', 'ІСЦ: 15 календарних днів після кінця місяця (припущення)'),
 'policy_rate': ('next_calendar_day', 'Облікова ставка: наступний день після дати чинності (припущення)'),
 'eurusd': ('next_calendar_day', 'Курс ЄЦБ: наступний календарний день (припущення)'),
}

def estimated_date(source, observation_date):
    d=date.fromisoformat(str(observation_date)[:10])
    rule=RULES[source][0]
    if rule=='next_calendar_day': return d+timedelta(days=1)
    end=date(d.year,d.month,calendar.monthrange(d.year,d.month)[1])
    return end+timedelta(days=int(rule.rsplit('_',1)[-1]))

def ensure_schema(c):
    c.execute('''CREATE TABLE IF NOT EXISTS publication_evidence (
      source TEXT NOT NULL, currency TEXT NOT NULL, date TEXT NOT NULL,
      published_at TEXT NOT NULL, evidence_type TEXT NOT NULL,
      evidence_note TEXT NOT NULL, evidence_url TEXT,
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(source,currency,date))''')

def populate_estimates():
    """Populate missing publication dates only. Never overwrite existing dates or evidence.

    Returns counts by source; uses one SQLite transaction.
    """
    counts={}
    with connect() as c:
        ensure_schema(c)
        for source in RULES:
            rows=c.execute('''SELECT o.currency,o.date FROM observations o
              LEFT JOIN publication_evidence e ON e.source=o.source AND e.currency=o.currency AND e.date=o.date
              WHERE o.source=? AND o.published_at IS NULL AND e.date IS NULL''',(source,)).fetchall()
            updates=[]
            for currency,d in rows:
                estimated=estimated_date(source,d).isoformat()
                updates.append((source,currency,d,estimated,'estimated',RULES[source][1],None))
            c.executemany('''INSERT OR IGNORE INTO publication_evidence
              (source,currency,date,published_at,evidence_type,evidence_note,evidence_url)
              VALUES (?,?,?,?,?,?,?)''',updates)
            c.executemany('''UPDATE observations SET published_at=? WHERE source=? AND currency=? AND date=? AND published_at IS NULL''',
                          [(x[3],x[0],x[1],x[2]) for x in updates])
            counts[source]=len(updates)
    return counts

def evidence_coverage():
    with connect() as c:
        ensure_schema(c)
        return pd.read_sql_query('''SELECT o.source, o.currency, COUNT(*) AS observations,
          SUM(CASE WHEN o.published_at IS NOT NULL THEN 1 ELSE 0 END) AS with_date,
          SUM(CASE WHEN e.evidence_type='estimated' THEN 1 ELSE 0 END) AS estimated,
          SUM(CASE WHEN e.evidence_type='verified' THEN 1 ELSE 0 END) AS verified_evidence,
          SUM(CASE WHEN o.published_at IS NOT NULL AND e.evidence_type IS NULL THEN 1 ELSE 0 END) AS legacy_unclassified
          FROM observations o LEFT JOIN publication_evidence e
          ON e.source=o.source AND e.currency=o.currency AND e.date=o.date
          GROUP BY o.source,o.currency ORDER BY o.source,o.currency''',c)

def export_evidence():
    with connect() as c:
        ensure_schema(c)
        return pd.read_sql_query('SELECT * FROM publication_evidence ORDER BY source,currency,date',c)
