"""Historical closing USD/UAH interbank bid/ask quotations from public Minfin archive.

These are *quoted* bid and ask prices, not the NBU official exchange rate and
not a transaction-weighted interbank exchange rate. No publication timestamp
is inferred from the observation date.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
import re
import time
import pandas as pd
import requests
from bs4 import BeautifulSoup

BASE = 'https://index.minfin.com.ua/ua/exchange/archive/mb/{}/'


def _number(text):
    match = re.search(r'(?<!\d)(\d{1,3}(?:[\s\u00a0]\d{3})*(?:[.,]\d{1,6})|\d{1,3}[.,]\d{1,6})(?!\d)', text.strip())
    if not match:
        raise ValueError('Не знайдено числового котирування')
    return float(match.group(1).replace('\u00a0','').replace(' ','').replace(',','.'))


def parse_quotes(html):
    soup = BeautifulSoup(html, 'html.parser')
    # Find only the table headed "Котирування міжбанківського валютного ринку України".
    # The page also contains an NBU reference rate and unrelated conversion tables.
    tables = soup.find_all('table')
    for table in tables:
        context = ' '.join(table.stripped_strings)
        headings = ' '.join(table.find_previous(['h1','h2','h3','h4','caption']).stripped_strings) if table.find_previous(['h1','h2','h3','h4','caption']) else ''
        if 'USD' not in context or not any(x in (context+' '+headings).lower() for x in ('купівл','продаж','котируван')):
            continue
        for tr in table.find_all('tr'):
            cells = tr.find_all(['td','th'], recursive=False)
            if not cells or not re.search(r'\bUSD\b', ' '.join(c.get_text(' ',strip=True) for c in cells)):
                continue
            # Common layout: USD | долар США | 44,8900 | change | 44,9200 | change
            values=[]
            for c in cells:
                s=c.get_text(' ',strip=True)
                if re.fullmatch(r'\s*\d{1,3}[.,]\d{3,6}\s*',s):
                    n=_number(s)
                    if 10 <= n <= 200:
                        values.append(n)
            if len(values)>=2 and values[0] <= values[1] and values[1]-values[0] < 3:
                return values[0], values[1]
    raise ValueError('Таблицю котирувань USD не знайдено або формат змінився')


def _fetch_day(d, session=None):
    client=session or requests
    response=client.get(BASE.format(d.isoformat()), timeout=22,
        headers={'User-Agent':'Mozilla/5.0 (compatible; UAHSpreadForecast/1.0; research)', 'Accept':'text/html'})
    response.raise_for_status()
    bid,ask=parse_quotes(response.text)
    return {'date':pd.Timestamp(d),'value':round((bid+ask)/2,6), 'published_at':pd.NaT}


def fetch_interbank(start,end,session=None,workers=4):
    if start>end:
        raise ValueError('Некоректний період')
    dates=[(start+timedelta(days=i)) for i in range((end-start).days+1) if (start+timedelta(days=i)).weekday()<5]
    if not dates:
        raise ValueError('За період немає робочих днів')
    rows=[]; errors=[]
    # Limit concurrency to avoid burdening a free public website.
    with ThreadPoolExecutor(max_workers=min(max(workers,1),4)) as pool:
        futures={pool.submit(_fetch_day,d,session):d for d in dates}
        for f in as_completed(futures):
            try: rows.append(f.result())
            except Exception as exc: errors.append((futures[f],str(exc)))
    if not rows:
        sample='; '.join(f'{d}: {err}' for d,err in errors[:2])
        raise ValueError('Не вдалося отримати жодного міжбанківського котирування: '+sample)
    result=pd.DataFrame(rows).sort_values('date').reset_index(drop=True)
    result.attrs['unit']='UAH за 1 USD; mid=(bid+ask)/2, котирування на закритті'
    result.attrs['missing_days']=len(errors)
    result.attrs['source']='Minfin: archive/mb (closing bid/ask)'
    return result
