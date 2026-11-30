"""Live data adapters. Reject ambiguous series rather than fabricating values."""
import csv, io, re, json, calendar
from datetime import date
from pathlib import Path
from download import get, save
ROOT=Path(__file__).resolve().parent

def _month_dates(start,end):
    y,m=map(int,start[:7].split('-')); ey,em=map(int,end[:7].split('-'))
    while (y,m)<=(ey,em):
        yield f'{y:04d}-{m:02d}'
        m+=1
        if m==13:y,m=y+1,1

def _flatten(x):
    if isinstance(x,dict):
        yield x
        for v in x.values():yield from _flatten(v)
    elif isinstance(x,list):
        for v in x:yield from _flatten(v)

def interventions(start,end):
    """NBU FX-market API; only monthly NBU buy/sell interventions, not interbank volume."""
    output=[]; errors=[]
    months=list(_month_dates(start,end))
    print(f'Інтервенції: потрібно перевірити {len(months)} місяців',flush=True)
    for ix,month in enumerate(months,1):
        print(f'Інтервенції: запит {ix}/{len(months)} — {month}',flush=True)
        y,m=map(int,month.split('-')); day=f'{y:04d}{m:02d}{calendar.monthrange(y,m)[1]:02d}'
        try:
            response=get('https://bank.gov.ua/NBUStatService/v1/statdirectory/kursf',{'date':day,'period':'m','json':''}).json()
            found={}
            for obj in _flatten(response):
                code=str(obj.get('id_api') or obj.get('idApi') or obj.get('id') or obj.get('code') or '').lower()
                for side,needle in [('buy','volumnbuicm_buyperm'),('sell','volumnbuicm_selper')]:
                    if needle in code:
                        value=next((obj[k] for k in ('value','val','Value','rate','Rate') if k in obj),None)
                        if value is not None:found[side]=value
            if found:
                output.append({'month':month,'nbu_buy':found.get('buy',''),'nbu_sell':found.get('sell',''),'source':'NBU kursf monthly'})
            else:errors.append(month+': missing NBU buy/sell fields')
        except Exception as ex:errors.append(month+': '+str(ex)[:160])
    (ROOT/'interventions_diagnostics.txt').write_text('\n'.join(errors),encoding='utf-8')
    if not output:raise RuntimeError('NBU kursf не повернув розпізнаних полів VolumNbuICM_BuyPerM / VolumNbuICM_SelPerM. Див. interventions_diagnostics.txt')
    return save('interventions_nbu.csv',output,['month','nbu_buy','nbu_sell','source'])

def _ckan_resources(dataset_id):
    url='https://data.gov.ua/api/3/action/package_show'
    data=get(url,{'id':dataset_id}).json()
    if not data.get('success'):raise ValueError('CKAN package_show returned success=false')
    return data['result'].get('resources',[])

def reserves(start,end):
    """Find a machine-readable NBU reserves series; fail with actionable diagnostics if ambiguous."""
    import openpyxl
    print('Резерви: пошук офіційних XLSX на data.gov.ua',flush=True)
    resources=_ckan_resources('c9c0abac-d10a-4710-b7a1-738c38ccc615')
    links=[r.get('url','') for r in resources if 'xlsx' in (r.get('url','')+' '+r.get('format','')).lower()]
    if not links:raise RuntimeError('Портал не надав XLSX для цього набору. Перевірте ID набору на data.gov.ua')
    errors=[]
    for ix,url in enumerate(reversed(links),1):
        print(f'Резерви: файл {ix}/{len(links)} — {url[:120]}',flush=True)
        try:
            raw=get(url).content
            if not raw.startswith(b'PK'):
                errors.append(f'{url}: отримано не XLSX ({len(raw)} байт)')
                continue
            wb=openpyxl.load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
            # Do not infer a monetary series from arbitrary numeric cells in an XLSX.
            for ws in wb.worksheets:
                head=list(ws.iter_rows(min_row=1,max_row=15,values_only=True))
                preview=' | '.join(str(v)[:45] for row in head for v in row if v is not None)[:350]
                errors.append(f'{url} / {ws.title}: заголовки {preview}')
            wb.close()
        except Exception as e:errors.append(f'{url}: {type(e).__name__}: {e}')
    (ROOT/'reserves_diagnostics.txt').write_text('\n'.join(errors),encoding='utf-8')
    raise RuntimeError('Автоматичне визначення саме місячних міжнародних резервів із XLSX не підтверджене. Перевірте reserves_diagnostics.txt (назви аркушів і заголовки).')

def _extract_cpi_wide(content,start,end):
    """Parse the official Ukrainian SSSU wide CSV export, selecting only an unambiguous nationwide CPI."""
    text=content.decode('utf-8-sig')
    reader=csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or 'Показник' not in reader.fieldnames:return None
    period_cols=[c for c in reader.fieldnames if re.fullmatch(r'\d{4}-M\d{2}',c)]
    candidates=[]
    for row in reader:
        label=(row.get('Показник') or '').lower()
        region=(row.get('Територіальний розріз') or '').strip().lower()
        product=(row.get('Тип товарів і послуг') or '').strip().lower()
        if region not in ('україна','ukraine'):continue
        if not ('індекс споживчих цін' in label or 'споживчих цін' in label and 'індекс' in label):continue
        if product not in ('','усі товари та послуги','всі товари та послуги','усього','всього','total'):
            continue
        obs=[]
        for col in period_cols:
            dt=col.replace('-M','-')
            v=(row.get(col) or '').strip().replace(',','.')
            if start[:7]<=dt<=end[:7] and v and v not in ('-','...','x'):
                try:float(v)
                except ValueError:continue
                obs.append({'month':dt,'cpi_value':v})
        if obs:candidates.append((row,obs))
    if len(candidates)!=1:
        raise RuntimeError(f'Широкий CSV Держстату: знайдено {len(candidates)} можливих загальноукраїнських рядів ІСЦ, потрібен однозначний вибір базисного періоду')
    return candidates[0][1]

def cpi(start,end):
    """Read SSSU SDMX export; support both long SDMX-CSV and wide official CSV."""
    base='https://stat.gov.ua/sdmx/workspaces/default:integration/registry/sdmx/3.0/data/dataflow/SSSU/DF_PRICE_CHANGE_CONSUMER_GOODS_SERVICE/+/+'
    import requests
    print('ІСЦ: підключення до SDMX Держстату',flush=True)
    r=requests.get(base,params={'startPeriod':start[:7],'endPeriod':end[:7]},headers={'Accept':'application/vnd.sdmx.data+csv;version=2.0.0'},timeout=(15,55))
    print(f'ІСЦ: HTTP {r.status_code}, {len(r.content)} байт, Content-Type: {r.headers.get("Content-Type")}',flush=True)
    (ROOT/'cpi_sdmx_raw.csv').write_bytes(r.content)
    r.raise_for_status()
    if len(r.content)<1000:
        preview=r.content.decode('utf-8-sig',errors='replace')[:450]
        raise RuntimeError('Держстат повернув коротку відповідь замість набору ІСЦ: '+preview)
    wide=_extract_cpi_wide(r.content,start,end)
    if wide is not None:
        print(f'ІСЦ: розпізнано широкий CSV, {len(wide)} місяців',flush=True)
        return save('cpi_sssu.csv',wide,['month','cpi_value'])
    rows=list(csv.DictReader(io.StringIO(r.content.decode('utf-8-sig'))))
    if not rows:raise RuntimeError('SDMX не повернув рядків; сирий файл cpi_sdmx_raw.csv')
    cols=set(rows[0]);period=next((x for x in ('TIME_PERIOD','TIME_PERIOD_ID','TIME') if x in cols),None)
    value=next((x for x in ('OBS_VALUE','VALUE') if x in cols),None)
    if not period or not value:raise RuntimeError('Невідомі колонки SDMX: '+', '.join(sorted(cols)[:25]))
    groups={}
    for row in rows:
        d=row.get(period,'');v=row.get(value,'')
        m=re.fullmatch(r'(\d{4})-M?(\d{2})',d or '')
        if m and v and start[:7]<=f'{m[1]}-{m[2]}'<=end[:7]:
            groups.setdefault(f'{m[1]}-{m[2]}',[]).append(row)
    if not groups:raise RuntimeError('Не знайдено місячних ІСЦ; перевірте cpi_sdmx_raw.csv')
    if any(len(items)!=1 for items in groups.values()):
        raise RuntimeError('SDMX повернув кілька різних індексів за місяць; потрібно вибрати правильний ряд за вимірами. Сирі дані: cpi_sdmx_raw.csv')
    result=[{'month':d,'cpi_value':items[0][value]} for d,items in sorted(groups.items())]
    return save('cpi_sssu.csv',result,['month','cpi_value'])

def key_rate(start,end):
    import re
    from html import unescape
    from datetime import datetime
    html=get('https://bank.gov.ua/en/monetary/archive-rish').text
    html=re.sub(r'<script\b[^>]*>.*?</script>',' ',html,flags=re.I|re.S)
    html=re.sub(r'<style\b[^>]*>.*?</style>',' ',html,flags=re.I|re.S)
    txt=re.sub(r'\s+',' ',unescape(re.sub(r'<[^>]+>',' ',html)))
    years=list(re.finditer(r'\b(20(?:2[0-6]|1\d))\b',txt));rows=[]
    for i,m in enumerate(years):
        year=int(m.group(1));section=txt[m.end():years[i+1].start() if i+1<len(years) else len(txt)]
        if not 2021<=year<=2026:continue
        for item in re.finditer(r'from\s+(\d{1,2})\.(\d{1,2})\s+(\d{1,2}[,.]\d+)\s*(?:Decisions|$)',section,re.I):
            d,mo,rate=item.groups()
            try:dt=datetime(year,int(mo),int(d)).date().isoformat()
            except ValueError:continue
            rows.append({'date':dt,'key_rate_percent':rate.replace(',','.')})
    rows=sorted({r['date']:r for r in rows}.values(),key=lambda r:r['date'])
    if len(rows)<15:raise RuntimeError('Не вдалося розібрати онлайн-таблицю НБУ')
    return save('key_rate_nbu.csv',[r for r in rows if start<=r['date']<=end],['date','key_rate_percent'])
