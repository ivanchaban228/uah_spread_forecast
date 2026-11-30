# -*- coding: utf-8 -*-
"""Download observed USD/UAH interbank bid/ask from Minfin daily archives.
No guessed rates; keeps a per-day cache and never overwrites a valid CSV on failure.
"""
import csv, re, time, os
from datetime import date
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

BASE='https://index.minfin.com.ua/ua/exchange/archive/mb/rate/'
HEADERS={'User-Agent':'Mozilla/5.0 (compatible; AcademicDataDownloader/1.0)'}
DAY_RE=re.compile(r'/ua/exchange/archive/mb/rate/(20\d{2}-\d{2}-\d{2})/?(?:\?.*)?$')
NUM_RE=re.compile(r'^\s*\d{1,3}(?:[\s\u00a0]\d{3})*(?:[.,]\d{1,6})?\s*$')

def _get(session,url):
    for attempt in range(3):
        try:
            r=session.get(url,timeout=25,headers=HEADERS)
            if r.status_code==404: return None
            r.raise_for_status()
            return BeautifulSoup(r.content,'html.parser')
        except requests.RequestException:
            if attempt==2: return None
            time.sleep(1+attempt)

def _parse_day(soup):
    # Daily page has a quote table with USD row: currency, buy, delta, %, sell, delta, %.
    for tr in soup.select('tr'):
        cells=[c.get_text(' ',strip=True).replace('\xa0',' ') for c in tr.find_all(['td','th'],recursive=False)]
        if not cells: continue
        if not any(re.search(r'\bUSD\b',c,re.I) for c in cells[:2]): continue
        numbers=[]
        for c in cells:
            if NUM_RE.fullmatch(c):
                try:numbers.append(float(c.replace(' ','').replace(',','.')))
                except ValueError:pass
        # Ignore change values (signed), percentages; quotes are > 10 and < 100.
        quotes=[v for v in numbers if 10<v<100]
        if len(quotes)>=2 and quotes[0]<=quotes[1] and quotes[1]-quotes[0]<3:
            return quotes[0],quotes[1]
    return None

def download_minfin(start,end,target,progress=None):
    start,end=date.fromisoformat(start),date.fromisoformat(end)
    if start>end:raise ValueError('Неправильний діапазон дат')
    target=Path(target);target.parent.mkdir(parents=True,exist_ok=True)
    cache=target.parent/'interbank_minfin_cache.csv'
    rows={}
    for f in (cache,target):
        if not f.exists():continue
        try:
            with f.open(encoding='utf-8-sig',newline='') as stream:
                for r in csv.DictReader(stream):
                    d=r.get('date','');buy=float(r['buy']);sell=float(r['sell'])
                    if buy>0 and sell>=buy and sell-buy<3:rows[d]=(buy,sell)
        except (KeyError,ValueError,UnicodeError):pass
    session=requests.Session();urls={}
    for year in range(start.year,end.year+1):
        soup=_get(session,f'{BASE}{year}/')
        if soup is None:
            if progress:progress(f'Архів {year} недоступний')
            continue
        for a in soup.select('a[href]'):
            href=urljoin(BASE,a['href']);m=DAY_RE.search(href)
            if m and start<=date.fromisoformat(m.group(1))<=end:
                urls[m.group(1)]=href
        if progress:progress(f'{year}: знайдено {sum(d.startswith(str(year)) for d in urls)} дат')
    if not urls:raise RuntimeError('Мінфін не повернув посилань на дні архіву. CSV не змінено.')
    missing=[(d,url) for d,url in sorted(urls.items()) if d not in rows]
    for i,(d,url) in enumerate(missing,1):
        soup=_get(session,url)
        quote=_parse_day(soup) if soup else None
        if quote:rows[d]=quote
        if progress and (i%20==0 or i==len(missing)):
            progress(f'Оброблено {i}/{len(missing)} сторінок; збережено {len(rows)} дат')
        if i%20==0:
            _write(cache,rows)
        time.sleep(.12)
    _write(cache,rows)
    selected={d:v for d,v in rows.items() if start<=date.fromisoformat(d)<=end}
    if not selected:raise RuntimeError('Не вдалося прочитати жодного котирування USD/UAH. CSV не змінено.')
    # Protect against silently replacing a large dataset with a small one.
    existing=0
    if target.exists():
        try:
            with target.open(encoding='utf-8-sig') as f:existing=max(0,sum(1 for _ in f)-1)
        except OSError:pass
    if len(selected)<existing:raise RuntimeError(f'Отримано лише {len(selected)} дат; наявний файл має {existing}. Не перезаписано.')
    _write(target,selected)
    return len(selected)

def _write(path,rows):
    tmp=Path(str(path)+'.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['date','buy','sell','mid'])
        for d,(buy,sell) in sorted(rows.items()):w.writerow([d,f'{buy:.6f}',f'{sell:.6f}',f'{(buy+sell)/2:.6f}'])
    os.replace(tmp,path)
