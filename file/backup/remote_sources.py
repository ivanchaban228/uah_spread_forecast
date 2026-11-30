"""Optional, user-configured HTTPS CSV imports. No inferred release timestamps."""
from io import BytesIO
from urllib.parse import urlsplit
import pandas as pd
import requests

ALLOWED_HOSTS = {'bank.gov.ua', 'www.bank.gov.ua', 'ukrstat.gov.ua', 'www.ukrstat.gov.ua', 'data-api.ecb.europa.eu'}
MAX_BYTES = 12_000_000

def read_verified_csv(url: str) -> pd.DataFrame:
    parsed = urlsplit(url.strip())
    if parsed.scheme != 'https' or parsed.hostname not in ALLOWED_HOSTS or parsed.username or parsed.password or parsed.port not in (None,443):
        raise ValueError('Дозволені лише HTTPS CSV-посилання з bank.gov.ua, ukrstat.gov.ua або data-api.ecb.europa.eu')
    # No redirects: prevent leaving allowlisted official hosts.
    with requests.get(url, timeout=(10,45), allow_redirects=False, stream=True, headers={'Accept':'text/csv, text/plain'}) as r:
        if r.is_redirect: raise ValueError('Джерело повернуло перенаправлення; потрібне пряме HTTPS-посилання')
        r.raise_for_status()
        chunks=[]; total=0
        for part in r.iter_content(65536):
            total += len(part)
            if total > MAX_BYTES: raise ValueError('CSV перевищує ліміт 12 МБ')
            chunks.append(part)
    return pd.read_csv(BytesIO(b''.join(chunks)), sep=None, engine='python', encoding='utf-8-sig')

def validate_releases(frame: pd.DataFrame) -> pd.DataFrame:
    required={'date','value','published_at'}
    if not required.issubset(frame.columns):
        raise ValueError('Потрібні колонки date,value,published_at; API без дат публікації не можна автоматично вважати перевіреним')
    out=frame[['date','value','published_at']].copy()
    if out.isna().any().any(): raise ValueError('CSV містить порожні значення')
    out['date']=pd.to_datetime(out['date'], errors='coerce')
    out['published_at']=pd.to_datetime(out['published_at'], errors='coerce')
    out['value']=pd.to_numeric(out['value'], errors='coerce')
    if out.isna().any().any(): raise ValueError('Некоректна дата або число')
    if (out['published_at'].dt.normalize()<out['date'].dt.normalize()).any():
        raise ValueError('Дата публікації раніше дати спостереження')
    if out['date'].duplicated().any(): raise ValueError('Дублікати дат; потрібна окрема модель ревізій')
    return out
