"""Read-only provenance and publication readiness audit.

No synthetic release timestamps are created. A stored date is NOT evidence that
it is the historically correct first-publication date.
"""
import pandas as pd
from storage import load
from macro_integration import MACRO_SOURCES, macro_currency


def release_readiness(start, end, currency='USD', loader=load):
    rows = []
    for source in MACRO_SOURCES:
        cc = macro_currency(source, currency)
        df = loader(source, cc, start, end)
        if df.empty:
            rows.append({'Показник': source, 'Код': cc, 'Записів': 0,
                         'З датою в SQLite': 0, 'Без дати': 0,
                         'Перша дата': '—', 'Остання дата': '—',
                         'Статус для PIT': 'Немає даних'})
            continue
        dates = pd.to_datetime(df['date'], errors='coerce')
        pubs = pd.to_datetime(df['published_at'], errors='coerce')
        invalid = pubs.notna() & (pubs.dt.normalize() < dates.dt.normalize())
        count = int(pubs.notna().sum())
        status = ('Некоректні дати публікації' if invalid.any() else
                  'Дати в SQLite є; потрібна перевірка джерела' if count == len(df) else
                  'Частково: без дати публікації' if count else
                  'Не допускати до PIT: дати відсутні')
        rows.append({'Показник': source, 'Код': cc, 'Записів': len(df),
                     'З датою в SQLite': count, 'Без дати': len(df)-count,
                     'Перша дата': str(dates.min().date()) if dates.notna().any() else '—',
                     'Остання дата': str(dates.max().date()) if dates.notna().any() else '—',
                     'Статус для PIT': status})
    return pd.DataFrame(rows)
