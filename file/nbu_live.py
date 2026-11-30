"""Free official NBU statistics adapters. No synthetic observations.

A response must explicitly identify the series; unverified dimensions are rejected.
Historical release timestamps are deliberately not invented.
"""
from datetime import date, timedelta
import math
import requests
import pandas as pd

BASE = 'https://bank.gov.ua/NBUStatService/v1/statdirectory/'
SERIES = {
    'interventions': ('kursf', 'VolumNbuICM_BalPerM', 'M', 'млн дол. США (перевірити за метаданими НБУ)'),
    'reserves': ('res', 'RES_OffReserveAssets', 'M', 'одиниці з метаданих НБУ'),
    'cpi': ('inflation', 'prices_price_cpi_', 'M', '% (база порівняння потребує підтвердження)'),
}

def _records(obj):
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for key in ('data','items','results','records','observations'):
            if isinstance(obj.get(key), list):
                return obj[key]
    raise ValueError('Невідомий формат відповіді API НБУ')

def _date(raw):
    s = str(raw).strip()
    if len(s) == 6 and s.isdigit():
        return pd.Timestamp(year=int(s[:4]), month=int(s[4:]), day=1)
    if len(s) == 7 and s[4] == '-':
        return pd.Timestamp(s + '-01')
    if len(s) == 8 and s.isdigit():
        return pd.to_datetime(s,format='%Y%m%d')
    if len(s) == 10 and s[2] == '.':
        return pd.to_datetime(s,format='%d.%m.%Y')
    return pd.to_datetime(s,errors='raise')

def _download(block,start,end,session):
    client = session or requests
    # Official statistics endpoints accept differing query conventions.
    # A failed HTTP request can be retried, but never relax series identity.
    variants = [
        {'start':start.strftime('%Y%m%d'),'end':end.strftime('%Y%m%d'),'json':''},
        {'start':start.strftime('%Y%m%d'),'end':end.strftime('%Y%m%d'),'period':'m','json':''},
    ]
    errors=[]
    for params in variants:
        try:
            response=client.get(BASE+block,params=params,timeout=60,
                headers={'Accept':'application/json','User-Agent':'UAH-Spread-Forecast/1.0'})
            response.raise_for_status()
            records=_records(response.json())
            if not all(isinstance(r,dict) for r in records):
                raise ValueError('Некоректні записи API')
            if records:
                return records
            errors.append('порожня відповідь')
        except (requests.RequestException,ValueError) as exc:
            errors.append(str(exc))
    raise ValueError('API НБУ не повернув статистичні дані: '+'; '.join(errors)[:450])

def fetch_indicator(code,start,end,session=None):
    if start > end:
        raise ValueError('Некоректний період')
    if code == 'interbank':
        raise ValueError('Безкоштовний підтверджений історичний ряд саме міжбанківського курсу USD/UAH поки не знайдено; офіційний курс і обсяг торгів не підміняють його.')
    if code not in SERIES:
        raise ValueError('Невідомий показник')
    block,identifier,frequency,unit=SERIES[code]
    # NBU endpoints may ignore a broad range and return only a recent slice.
    # For CPI, request individual calendar months and combine the actual records.
    if code == 'cpi':
        records = []
        month = date(start.year, start.month, 1)
        last_month = date(end.year, end.month, 1)
        failed = []
        while month <= last_month:
            next_month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
            month_end = min(end, next_month - timedelta(days=1))
            try:
                batch = _download(block, max(start, month), month_end, session)
                # A server that ignores date parameters must not make a single
                # recent observation look like coverage of historical months.
                for record in batch:
                    raw = next((record.get(k) for k in ('dt', 'date', 'period') if record.get(k) is not None), None)
                    if raw is None:
                        continue
                    try:
                        observation_month = _date(raw).to_period('M')
                    except (ValueError, TypeError):
                        continue
                    if observation_month == pd.Period(month, freq='M'):
                        records.append(record)
            except ValueError as exc:
                failed.append(f'{month:%Y-%m}: {exc}')
            month = next_month
        if not records:
            raise ValueError('ІСЦ: не отримано жодного місячного запису. ' + '; '.join(failed[:2]))
    else:
        records = _download(block,start,end,session)
    matched=[r for r in records if str(r.get('id_api','')).strip()==identifier]
    if not matched:
        raise ValueError(f'У відповіді НБУ немає ряду {identifier}. Дані не змінено')
    if code=='cpi':
        matched=[r for r in matched if r.get('ku') is None or str(r.get('ku')).strip().lower() in ('','null','none')]
        if not matched:
            raise ValueError('ІСЦ: немає загальноукраїнського показника (ku=null)')
    # Do not compare arbitrary descriptive fields across different months:
    # NBU may change metadata over time without changing the indicator.
    # Identity is enforced by id_api and, for CPI, by the national scope.
    # Competing values within a month are still rejected below.
    if code == 'cpi':
        # NBU's CPI id_api is a FAMILY, not a unique series. Its tzep
        # dimension specifies the comparison basis. PCPM_ denotes the
        # percentage change relative to the previous month (not the index).
        # Other bases, e.g. DTPY_, must NEVER be mixed with it.
        matched = [r for r in matched
                   if str(r.get('mcrd081', 'Total')).strip().casefold() in ('total', '', 'null')
                   and str(r.get('tzep', '')).strip().upper() == 'PCPM_']
        if not matched:
            raise ValueError('ІСЦ: у відповіді немає загальноукраїнського '
                             'місячного приросту (tzep=PCPM_); дані не змінено')
    reported_units={str(r.get(k)).strip() for r in matched for k in ('unit','unit_en','unit_uk') if r.get(k)}
    if len(reported_units)>1:
        raise ValueError('Суперечливі одиниці вимірювання API')
    if reported_units:
        unit=next(iter(reported_units))
    rows=[]
    for r in matched:
        raw_date=next((r[k] for k in ('dt','date','period') if r.get(k) is not None),None)
        if raw_date is None or r.get('value') is None:
            raise ValueError('У статистичному записі відсутня дата або value')
        d=_date(raw_date)
        val=float(str(r['value']).replace(' ','').replace(',','.'))
        if code == 'cpi':
            # PCPM_ is a percentage *change*: convert to CPI index,
            # previous month = 100. Never reinterpret arbitrary CPI bases.
            if not -50 < val < 50:
                raise ValueError('ІСЦ: значення PCPM_ поза діапазоном приросту; дані не змінено')
            val = 100.0 + val
        if not math.isfinite(val):
            raise ValueError('Некоректне числове значення')
        if start<=d.date()<=end:
            rows.append({'date':d,'value':val,'published_at':pd.NaT})
    frame=pd.DataFrame(rows,columns=['date','value','published_at'])
    if frame.empty:
        raise ValueError('За обраний період немає значень')
    # Identical duplicate observations can occur in API responses. Distinct
    # values must never be silently selected or averaged.
    frame = frame.drop_duplicates(subset=['date', 'value'])
    if frame.date.dt.to_period('M').duplicated().any():
        raise ValueError('ІСЦ: API повернув різні значення за один місяць. '
                         'Неможливо безпечно визначити базу порівняння; дані не змінено.')
    frame=frame.sort_values('date').reset_index(drop=True)
    frame.attrs['unit']=('індекс, попередній місяць = 100' if code == 'cpi' else unit)
    if code == 'cpi':
        months_requested = (end.year - start.year) * 12 + end.month - start.month + 1
        months_found = frame.date.dt.to_period('M').nunique()
        frame.attrs['coverage'] = f'{months_found}/{months_requested} місяців у вибраному періоді'
        frame.attrs['missing_months'] = months_requested - months_found
        frame.attrs['failed_month_queries'] = len(failed)
    return frame
