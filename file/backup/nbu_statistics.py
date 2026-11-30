"""Conservative NBU statistical-block adapter.

Block endpoints are NOT individual economic series. A verified field/dimension
mapping is required before any returned numbers may enter the research DB.
"""
from datetime import date
import math
import requests
import pandas as pd

BASE = 'https://bank.gov.ua/NBUStatService/v1/statdirectory/'
BLOCKS = {'interbank': ('kursf', 'd'), 'interventions': ('kursf', 'd'),
          'reserves': ('res', 'm'), 'cpi': ('inflation', 'm')}


def fetch_block(code: str, start: date, end: date, *, session=None):
    if code not in BLOCKS:
        raise ValueError('Невідомий статистичний блок')
    if start > end:
        raise ValueError('Некоректний період')
    block, period = BLOCKS[code]
    client = session or requests
    response = client.get(BASE + block,
        params={'start': start.strftime('%Y%m%d'), 'end': end.strftime('%Y%m%d'),
                'period': period, 'json': ''}, timeout=45,
        headers={'Accept': 'application/json', 'User-Agent': 'UAH-Spread-Forecast/1.0'})
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list) or len(payload) > 150000 or not all(isinstance(x, dict) for x in payload):
        raise ValueError('Неочікуваний формат статистичного блоку; нічого не збережено')
    return payload


def extract_verified_series(payload, *, value_field, date_field, dimensions,
                            expected_frequency, published_field=None):
    """Extract exactly one explicitly identified indicator, never guess fields.

    The publication timestamp remains missing if not supplied by the provider.
    Never equate observation date with historical availability.
    """
    if not isinstance(dimensions, dict) or not dimensions or not value_field or not date_field:
        raise ValueError('Потрібна підтверджена специфікація показника')
    if expected_frequency not in ('d', 'm'):
        raise ValueError('Частота має бути d або m')
    if not isinstance(payload, list):
        raise ValueError('Неправильний формат відповіді')
    rows = []
    for item in payload:
        if not isinstance(item, dict) or not all(str(item.get(k)) == str(v) for k, v in dimensions.items()):
            continue
        if value_field not in item or date_field not in item:
            raise ValueError('Відсутні поля підтвердженого показника')
        raw = item[value_field]
        if isinstance(raw, bool):
            raise ValueError('Булеве значення замість числового')
        try:
            value = float(raw)
            observed = pd.to_datetime(item[date_field], errors='raise')
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError('Некоректне значення або дата показника') from exc
        if not math.isfinite(value) or pd.isna(observed):
            raise ValueError('Не скінченне значення або дата')
        publication = pd.NaT
        if published_field and item.get(published_field) is not None:
            publication = pd.to_datetime(item[published_field], errors='coerce')
            if pd.isna(publication) or publication < observed:
                raise ValueError('Некоректна дата публікації')
        rows.append({'date': observed, 'value': value, 'published_at': publication})
    frame = pd.DataFrame(rows, columns=['date', 'value', 'published_at'])
    if frame.empty:
        raise ValueError('Підтверджений показник відсутній у відповіді')
    if frame.date.duplicated().any():
        raise ValueError('Дублікати дат: потрібне правило обробки ревізій')
    if expected_frequency == 'm' and frame.date.dt.to_period('M').duplicated().any():
        raise ValueError('Більше одного спостереження за місяць')
    return frame.sort_values('date').reset_index(drop=True)


def load_verified_mapping(mapping, *, start, end, session=None):
    """Fetch one explicitly mapped NBU series; never infer a measure.

    Mapping must be independently validated against NBU's official
    dimensions and units before use. This function does not save data.
    """
    required = {'source', 'value_field', 'date_field', 'dimensions', 'frequency', 'unit'}
    if not required.issubset(mapping) or not mapping['unit']:
        raise ValueError('Не підтверджено поля, виміри, частоту або одиниці показника')
    if mapping['source'] not in BLOCKS:
        raise ValueError('Невідоме джерело')
    payload = fetch_block(mapping['source'], start, end, session=session)
    result = extract_verified_series(
        payload, value_field=mapping['value_field'],
        date_field=mapping['date_field'], dimensions=mapping['dimensions'],
        expected_frequency=mapping['frequency'],
        published_field=mapping.get('published_field'))
    result = result.loc[(result['date'].dt.date >= start) &
                        (result['date'].dt.date <= end)].copy()
    if result.empty:
        raise ValueError('За обраний період немає підтверджених спостережень')
    return result



# Official NBU indicator identifiers, not guesses from numeric response fields.
# Documentation: https://bank.gov.ua/admin_uploads/article/Data_set_fields_FXmarket.pdf
#                https://bank.gov.ua/admin_uploads/article/Data_set_fields_macro_prices.pdf
INDICATOR_IDS = {
    'interventions_buy_monthly': 'VolumNbuICM_BuyPerM',
    'interventions_sell_monthly': 'VolumNbuICM_SelPerM',
    'interventions_balance_monthly': 'VolumNbuICM_BalPerM',
    'interbank_volume_daily': 'Total_IFEM',  # volume, NOT a currency exchange rate
    'cpi': 'prices_price_cpi_',
}

def extract_by_official_id(payload, identifier, start, end, *, frequency):
    """Read only an exact NBU id_api; fail closed on unknown dimensions.

    Does not claim an observation date is a verified publication timestamp.
    """
    if identifier not in INDICATOR_IDS.values():
        raise ValueError('Невідомий офіційний ідентифікатор показника НБУ')
    if not isinstance(payload, list) or not all(isinstance(x, dict) for x in payload):
        raise ValueError('API повернув неочікуваний формат')
    matched = [x for x in payload if x.get('id_api') == identifier]
    if not matched:
        raise ValueError(f'Показник {identifier} відсутній у відповіді НБУ')
    # Refuse multiple dimensions sharing one id_api, e.g. different currencies or CPI bases.
    excluded = {'id_api','dt','date','value','txt','txten','freq','published_at'}
    dimensions = {tuple(sorted((k,str(v)) for k,v in row.items() if k not in excluded)) for row in matched}
    if len(dimensions)>1:
        raise ValueError('Показник має кілька вимірів; потрібне однозначне визначення')
    for row in matched:
        if row.get('freq') is not None and str(row['freq']).upper() != frequency.upper():
            raise ValueError('Періодичність показника не відповідає очікуваній')
    date_key = 'dt' if all('dt' in x for x in matched) else 'date'
    result = extract_verified_series(matched, value_field='value', date_field=date_key,
        dimensions={'id_api': identifier}, expected_frequency=frequency,
        published_field='published_at' if all('published_at' in x for x in matched) else None)
    return result.loc[result.date.dt.date.between(start,end)].reset_index(drop=True)
