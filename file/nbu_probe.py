"""One-click, read-only verification of NBU statistical block availability.

Never writes raw or guessed economic values into research.sqlite3.
"""
from datetime import date
import requests

BASE = 'https://bank.gov.ua/NBUStatService/v1/statdirectory/'
BLOCKS = {'interbank':'kursf', 'interventions':'kursf', 'reserves':'res', 'cpi':'inflation'}

def probe_sources(start: date, end: date, session=None):
    client = session or requests
    output=[]
    for name, code in BLOCKS.items():
        try:
            # The NBU statistical API accepts ?json as a format flag.
            response=client.get(BASE+code, params={'json':''}, timeout=18,
                                headers={'Accept':'application/json'})
            response.raise_for_status()
            payload=response.json()
            if isinstance(payload, list):
                fields=sorted(set().union(*(set(row) for row in payload[:25] if isinstance(row,dict))))
                output.append({'source':name,'endpoint':code,'status':'HTTP 200',
                               'records':len(payload),'fields':', '.join(fields[:24]),
                               'note':'Доступ підтверджено; точний ряд і дата публікації ще не ідентифіковані'})
            else:
                output.append({'source':name,'endpoint':code,'status':'Неочікуваний JSON',
                               'records':0,'fields':'','note':str(type(payload).__name__)})
        except (requests.RequestException,ValueError) as exc:
            output.append({'source':name,'endpoint':code,'status':'Недоступно',
                           'records':0,'fields':'','note':str(exc)[:180]})
    return output
