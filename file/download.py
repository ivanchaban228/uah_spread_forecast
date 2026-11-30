import csv, json, time, argparse, calendar
from pathlib import Path
from datetime import datetime, timedelta
from urllib.parse import urlencode
import requests

ROOT=Path(__file__).resolve().parent
DATA=ROOT/'data'; DATA.mkdir(exist_ok=True)
S=requests.Session(); S.headers.update({'User-Agent':'Mozilla/5.0 (academic historical dataset downloader)'})

def get(url,params=None):
    for k in range(3):
        try:
            r=S.get(url,params=params,timeout=40); r.raise_for_status(); return r
        except requests.RequestException:
            if k==2: raise
            time.sleep(2*(k+1))

def save(name,rows,fields):
    with (DATA/name).open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader();w.writerows(rows)
    return len(rows)

def parse_date(s):
    for fmt in ('%d.%m.%Y','%Y-%m-%d','%Y%m%d'):
        try:return datetime.strptime(str(s),fmt).strftime('%Y-%m-%d')
        except ValueError:pass
    return None

def official(start,end):
    url='https://bank.gov.ua/NBU_Exchange/exchange_site'
    try:
        a=get(url,{'start':start.replace('-',''),'end':end.replace('-',''),'valcode':'USD','json':''}).json()
        if not isinstance(a,list) or not a: raise ValueError('Bulk response empty or invalid')
        rows=[]
        for x in a:
            d=parse_date(x.get('exchangedate') or x.get('date') or x.get('Date'))
            v=x.get('rate',x.get('Rate'))
            if d and v is not None: rows.append({'date':d,'usd_nbu':v})
        if not rows: raise ValueError('No dates/rates in bulk response')
        return save('usd_nbu.csv',sorted({r['date']:r for r in rows}.values(),key=lambda x:x['date']),['date','usd_nbu'])
    except Exception as e:
        print('NBU bulk unavailable; trying per-day:',str(e)[:180])
        rows=[]; day=datetime.fromisoformat(start); last=datetime.fromisoformat(end)
        while day<=last:
            try:
                js=get('https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange',{'valcode':'USD','date':day.strftime('%Y%m%d'),'json':''}).json()
                if isinstance(js,list) and js:
                    x=js[0]; d=parse_date(x.get('exchangedate')) or day.strftime('%Y-%m-%d')
                    if x.get('rate') is not None:rows.append({'date':d,'usd_nbu':x['rate']})
            except Exception as ex:
                print('NBU daily failed',day.date(),str(ex)[:120]);
                if not rows: raise RuntimeError('No working NBU endpoint: '+str(ex))
            day+=timedelta(days=1)
            if len(rows)%100==0 and rows and day.day==1: print('NBU rows:',len(rows))
            time.sleep(.04)
        return save('usd_nbu.csv',sorted({r['date']:r for r in rows}.values(),key=lambda x:x['date']),['date','usd_nbu'])

def eurusd(start,end):
    url='https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A'
    r=get(url,{'startPeriod':start,'endPeriod':end,'format':'csvdata'})
    raw=ROOT/'eurusd_ecb_original.csv';raw.write_bytes(r.content)
    import io
    reader=csv.DictReader(io.StringIO(r.content.decode('utf-8-sig')))
    rows=[]
    for x in reader:
        d=x.get('TIME_PERIOD'); v=x.get('OBS_VALUE')
        if d and v:rows.append({'date':d,'eur_usd':v})
    if not rows:raise ValueError('ECB response contained no observations')
    return save('eur_usd.csv',rows,['date','eur_usd'])

def privat(start,end):
    """Parallel bounded requests, incremental checkpoints, skips missing dates."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    days=[]; d=datetime.fromisoformat(start); last=datetime.fromisoformat(end)
    while d<=last:
        days.append(d);d+=timedelta(days=1)
    def one(day):
        stamp=day.strftime('%d.%m.%Y')
        try:
            r=requests.get('https://api.privatbank.ua/p24api/exchange_rates',params={'json':'','date':stamp},timeout=(5,10))
            r.raise_for_status(); obj=r.json()
            matches=[x for x in obj.get('exchangeRate',[]) if x.get('currency')=='USD' and x.get('baseCurrency')=='UAH']
            for x in matches:
                if x.get('saleRate') is not None:
                    return {'date':day.strftime('%Y-%m-%d'),'cash_usd_privat_sale':x['saleRate']},None
            return None,stamp+': немає роздрібного saleRate'
        except Exception as e:return None,stamp+': '+str(e)[:120]
    rows=[];errors=[]
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures=[pool.submit(one,d) for d in days]
        for i,f in enumerate(as_completed(futures),1):
            row,error=f.result()
            if row:rows.append(row)
            if error:errors.append(error)
            if i%100==0:
                if rows:save('cash_usd_privat.csv',sorted(rows,key=lambda r:r['date']),['date','cash_usd_privat_sale'])
                print(f'Privat: processed {i}/{len(days)}, valid {len(rows)}',flush=True)
    (ROOT/'privat_missing_dates.txt').write_text('\n'.join(errors),encoding='utf-8')
    if not rows:raise RuntimeError('ПриватБанк не повернув жодного saleRate. Деталі: privat_missing_dates.txt')
    return save('cash_usd_privat.csv',sorted(rows,key=lambda r:r['date']),['date','cash_usd_privat_sale'])

def report():
    out={}
    for f in DATA.glob('*.csv'):
        with f.open(encoding='utf-8-sig',newline='') as stream:
            rd=csv.DictReader(stream);records=list(rd)
        out[f.name]={'rows':len(records),'columns':rd.fieldnames}
        for k in ('date','month','reporting_date'):
            dates=[r.get(k) for r in records if r.get(k)]
            if dates:
                out[f.name]['date_field']=k;out[f.name]['first']=min(dates);out[f.name]['last']=max(dates);break
    (ROOT/'coverage_report.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
    return out

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--start',default='2022-01-01');p.add_argument('--end',default='2026-10-30');p.add_argument('--skip-privat',action='store_true');args=p.parse_args()
    results={}
    for name,func in [('official_usd_nbu',official),('eur_usd_ecb',eurusd)]+([] if args.skip_privat else [('privat_cash_sale',privat)]):
        print('\nDownloading',name,flush=True)
        try:results[name]={'status':'ok','rows':func(args.start,args.end)}
        except Exception as e:results[name]={'status':'error','message':str(e)};print('FAILED:',e)
    (ROOT/'download_report.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('\nCoverage:',json.dumps(report(),ensure_ascii=False,indent=2));print('\nDownload results:',json.dumps(results,ensure_ascii=False,indent=2))
