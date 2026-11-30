# -*- coding: utf-8 -*-
"""Conservative Finance.ua interbank history importer.

Never fabricates values or replaces an existing dataset on an unsuccessful fetch.
Finance.ua may deliver its archive via browser-only APIs; in that case a
clear error is raised and manual CSV import remains available.
"""
import csv
import io
import re
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from html.parser import HTMLParser

SOURCE_URL = 'https://charts.finance.ua/ua/currency/interbank/-/1/usd'

class TableParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.tables=[];self.table=None;self.row=None;self.cell=None
    def handle_starttag(self,tag,attrs):
        if tag=='table': self.table=[]
        elif tag=='tr' and self.table is not None:self.row=[]
        elif tag in ('td','th') and self.row is not None:self.cell=[]
    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)
    def handle_endtag(self,tag):
        if tag in ('td','th') and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()));self.cell=None
        elif tag=='tr' and self.row is not None:
            if self.row:self.table.append(self.row)
            self.row=None
        elif tag=='table' and self.table is not None:
            self.tables.append(self.table);self.table=None

def _number(s):
    s=s.replace('\xa0','').replace(' ','').replace(',','.')
    m=re.search(r'(?<!\d)(\d{2,3}\.\d{1,6})(?!\d)',s)
    return float(m.group(1)) if m else None

def _date(s):
    s=s.strip()
    for pattern in ('%Y-%m-%d','%d.%m.%Y','%d/%m/%Y'):
        try:return datetime.strptime(s,pattern).date()
        except ValueError:pass
    return None

def extract_html(html,start,end):
    parser=TableParser();parser.feed(html)
    found={}
    for table in parser.tables:
        for cells in table:
            if len(cells)<3:continue
            d=next((_date(c) for c in cells if _date(c)),None)
            if not d or not(start<=d<=end):continue
            nums=[_number(c) for c in cells if not _date(c)]
            nums=[n for n in nums if n is not None and 15<=n<=100]
            if len(nums)<2:continue
            buy,sell=nums[0],nums[1]
            if buy>sell or sell-buy>3:continue
            found[d.isoformat()]=(buy,sell)
    return found

def download_finance_ua(start,end,destination):
    """Fetch only explicitly dated, validated daily buy/sell data.

    Returns count on success. A JS-only archive is intentionally rejected.
    """
    a,b=date.fromisoformat(start),date.fromisoformat(end)
    if a>b:raise ValueError('Некоректний період')
    req=Request(SOURCE_URL,headers={'User-Agent':'Mozilla/5.0 (compatible; ResearchDataImporter/1.0)','Accept':'text/html'})
    try:
        with urlopen(req,timeout=25) as resp:
            raw=resp.read(8_000_000)
            html=raw.decode('utf-8','replace')
    except Exception as exc:
        raise RuntimeError(f'Finance.ua недоступний: {exc}') from exc
    found=extract_html(html,a,b)
    if not found:
        raise RuntimeError('Finance.ua не повернув перевірених щоденних котирувань у HTML. Архів, імовірно, завантажується через JavaScript. Наявний CSV не змінено. Можна імпортувати перевірений CSV вручну.')
    # Reject implausibly small extracts from a multi-year request.
    if (b-a).days>90 and len(found)<20:
        raise RuntimeError(f'Отримано лише {len(found)} дат за великий період. Файл не перезаписано, щоб не втратити історію.')
    target=Path(destination);target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8-sig',newline='',suffix='.csv',dir=target.parent,delete=False) as f:
        tmp=Path(f.name);w=csv.writer(f);w.writerow(['date','buy','sell','mid'])
        for d,(buy,sell) in sorted(found.items()):w.writerow([d,f'{buy:.6f}',f'{sell:.6f}',f'{(buy+sell)/2:.6f}'])
    tmp.replace(target)
    return len(found)
