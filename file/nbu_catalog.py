"""Official NBU OpenData catalog discovery; no invented series or release dates."""
import requests
import pandas as pd

CATALOG_URL = 'https://bank.gov.ua/NBUStatService/v1/statdirectory'
KEYWORDS = {
    'Міжбанк': ('міжбанк', 'міжбанків', 'interbank', 'foreign exchange market', 'валютн'),
    'Інтервенції': ('інтервенц', 'intervention'),
    'Резерви': ('резерв', 'reserve'),
    'ІСЦ': ('споживчих цін', 'consumer price', 'inflation'),
}

def get_catalog(session=None):
    """Return real NBU catalog metadata, not time series."""
    http = session or requests
    response = http.get(CATALOG_URL, params={'json': ''}, timeout=35,
                        headers={'Accept': 'application/json', 'User-Agent': 'UAH-Spread-Forecast/0.9.11'})
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        raise ValueError('НБУ повернув неочікуваний формат каталогу')
    records=[]
    for item in data:
        if not isinstance(item, dict):
            continue
        code = str(item.get('apikod', '')).strip()
        if not code:
            continue
        records.append({'Назва': str(item.get('txt','')),
                        'Код API': code, 'Періодичність': str(item.get('periods','')),
                        'Виміри': str(item.get('dimensions','')),
                        'Початок': str(item.get('entrydate',''))})
    return pd.DataFrame(records, columns=['Назва','Код API','Періодичність','Виміри','Початок'])

def find_relevant(catalog):
    if catalog.empty:
        return catalog.assign(Категорія=pd.Series(dtype='str'))
    rows=[]
    for _, item in catalog.iterrows():
        haystack=(str(item['Назва'])+' '+str(item['Код API'])).casefold()
        for category, keywords in KEYWORDS.items():
            if any(k in haystack for k in keywords):
                rows.append({**item.to_dict(), 'Категорія':category})
    return pd.DataFrame(rows, columns=['Категорія', *catalog.columns])


def preview_series(api_code, session=None, max_bytes=2_000_000):
    """Fetch a bounded raw official dataset for schema inspection; never import it as a verified series."""
    import re
    if not re.fullmatch(r'[A-Za-z0-9_]{1,40}', str(api_code)):
        raise ValueError('Некоректний код набору НБУ')
    http = session or requests
    url = f'{CATALOG_URL}/{api_code}'
    response = http.get(url, params={'json': ''}, timeout=(10, 40),
                        headers={'Accept':'application/json','User-Agent':'UAH-Spread-Forecast/0.9.12'},
                        allow_redirects=False)
    if getattr(response, 'is_redirect', False):
        raise ValueError('Перенаправлення API не дозволено')
    response.raise_for_status()
    if len(response.content) > max_bytes:
        raise ValueError('Відповідь перевищує 2 МБ; перегляд зупинено')
    data = response.json()
    if not isinstance(data, (list, dict)):
        raise ValueError('Неочікувана структура відповіді НБУ')
    return data
