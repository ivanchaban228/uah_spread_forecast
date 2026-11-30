"""Real NBU and PrivatBank APIs; no synthetic observations."""
from datetime import date, timedelta
import time
import requests
import pandas as pd

HEADERS = {"User-Agent": "UAH-Spread-Forecast/0.2 (academic research)", "Accept": "application/json"}


def request_json(url, params):
    last = None
    for attempt in range(3):
        try:
            response = requests.get(url, params=params, headers=HEADERS, timeout=25)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            last = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"API request failed: {last}")


def nbu_history(currency: str, start: date, end: date) -> pd.DataFrame:
    # Split into yearly chunks to avoid large responses.
    records = []
    cursor = start
    while cursor <= end:
        chunk_end = min(end, date(cursor.year, 12, 31))
        data = request_json("https://bank.gov.ua/NBU_Exchange/exchange_site", {
            "start": cursor.strftime("%Y%m%d"), "end": chunk_end.strftime("%Y%m%d"),
            "valcode": currency.lower(), "sort": "exchangedate", "order": "asc", "json": ""
        })
        if not isinstance(data, list):
            raise RuntimeError("Unexpected NBU API response format")
        for item in data:
            if item.get("cc", "").upper() == currency.upper():
                records.append({"date": pd.to_datetime(item["exchangedate"], dayfirst=True),
                                "official": float(item.get("rate_per_unit") or (float(item["rate"]) / float(item.get("units", 1))))})
        cursor = chunk_end + timedelta(days=1)
    if not records:
        return pd.DataFrame(columns=["date", "official"])
    return pd.DataFrame(records).drop_duplicates("date").sort_values("date")


def privat_history(currency: str, start: date, end: date, progress=None) -> tuple[pd.DataFrame, list[str]]:
    records, warnings = [], []
    days = (end - start).days + 1
    for i in range(days):
        day = start + timedelta(days=i)
        try:
            data = request_json("https://api.privatbank.ua/p24api/exchange_rates", {
                "json": "", "date": day.strftime("%d.%m.%Y")})
            if not isinstance(data, dict) or not isinstance(data.get("exchangeRate"), list):
                raise ValueError("Unexpected PrivatBank API response")
            matches = [r for r in data["exchangeRate"] if r.get("currency", "").upper() == currency.upper()]
            if matches:
                item = matches[0]
                sale, buy = item.get("saleRate"), item.get("purchaseRate")
                if sale is not None and buy is not None:
                    records.append({"date": pd.Timestamp(day), "cash_sell": float(sale), "cash_buy": float(buy)})
                else:
                    warnings.append(f"{day}: no cash buy/sell fields")
            else:
                warnings.append(f"{day}: currency {currency} unavailable")
        except (RuntimeError, ValueError, TypeError) as exc:
            warnings.append(f"{day}: {exc}")
        if progress:
            progress((i + 1) / days)
        time.sleep(0.08)  # modest pacing for per-day endpoint
    frame = pd.DataFrame(records) if records else pd.DataFrame(columns=["date", "cash_sell", "cash_buy"])
    return frame, warnings


def combine(nbu: pd.DataFrame, cash: pd.DataFrame) -> pd.DataFrame:
    if nbu.empty or cash.empty:
        return pd.DataFrame(columns=["date", "official", "cash_sell", "cash_buy", "spread", "spread_pct"])
    merged = pd.merge(nbu, cash, on="date", how="inner", validate="one_to_one").sort_values("date")
    merged["spread"] = merged["cash_sell"] - merged["official"]
    merged["spread_pct"] = merged["spread"] / merged["official"] * 100
    return merged


def ecb_eurusd(start: date, end: date) -> pd.DataFrame:
    """ECB EXR.D.USD.EUR.SP00.A: USD per 1 EUR, business-day observations."""
    url = "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A"
    response = requests.get(url, params={"startPeriod": start.isoformat(), "endPeriod": end.isoformat(), "format": "csvdata"}, headers={"User-Agent": HEADERS["User-Agent"], "Accept": "text/csv"}, timeout=60)
    response.raise_for_status()
    from io import StringIO
    raw = pd.read_csv(StringIO(response.text))
    if not {"TIME_PERIOD", "OBS_VALUE"}.issubset(raw.columns):
        raise ValueError("ECB CSV missing TIME_PERIOD or OBS_VALUE")
    frame = raw[["TIME_PERIOD", "OBS_VALUE"]].rename(columns={"TIME_PERIOD":"date", "OBS_VALUE":"value"})
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    return frame.dropna().drop_duplicates("date").sort_values("date")


def nbu_policy_rate(start: date, end: date) -> pd.DataFrame:
    """Verified NBU historical effective-date snapshot bundled with this release.

    This is NOT a live API, and effective dates are NOT publication timestamps.
    Only actual rate-change/decision dates are stored; never forward-fill to today.
    Official reference: https://bank.gov.ua/en/monetary/archive-rish
    """
    from pathlib import Path
    path = Path(__file__).resolve().parent / 'policy_rate_nbu_official_snapshot.csv'
    raw = pd.read_csv(path)
    if not {'date', 'value'}.issubset(raw.columns):
        raise ValueError('Неправильний формат історії облікової ставки')
    raw['date'] = pd.to_datetime(raw['date'], format='%Y-%m-%d', errors='coerce')
    raw['value'] = pd.to_numeric(raw['value'], errors='coerce')
    raw = raw.dropna(subset=['date','value']).drop_duplicates('date')
    return raw.loc[(raw['date'].dt.date >= start) & (raw['date'].dt.date <= end), ['date','value']].sort_values('date')
