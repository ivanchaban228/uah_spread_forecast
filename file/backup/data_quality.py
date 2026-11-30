"""Read-only, reproducible SQLite quality audit; never infer publication timestamps."""
import sqlite3
import pandas as pd
import numpy as np

EXPECTED = ('official','cash_sell','cash_buy','interbank','interventions','reserves','cpi','policy_rate','eurusd')
MONTHLY = {'interventions','reserves','cpi'}
CURRENCY = {'interventions':'USD','reserves':'USD','cpi':'UAH','policy_rate':'UAH','eurusd':'EURUSD'}
RANGES = {'official':(1,200),'cash_sell':(1,200),'cash_buy':(1,200),'interbank':(1,200),'eurusd':(.1,3),
          'cpi':(50,200),'reserves':(0,float('inf')),'policy_rate':(0,100)}

def inspect_database(path, start, end, currency='USD'):
    start,end=pd.Timestamp(start).normalize(),pd.Timestamp(end).normalize()
    if start>end: raise ValueError('Початкова дата пізніше кінцевої')
    with sqlite3.connect(f'file:{path}?mode=ro',uri=True) as conn:
        rows=pd.read_sql_query('SELECT source,currency,date,value,published_at FROM observations WHERE date>=? AND date<=?',conn,params=(start.strftime('%Y-%m-%d'),end.strftime('%Y-%m-%d')))
        duplicates=pd.read_sql_query('SELECT source,currency,date,COUNT(*) n FROM observations GROUP BY 1,2,3 HAVING COUNT(*)>1',conn)
    if len(rows):
        rows['date']=pd.to_datetime(rows['date'],errors='coerce')
        rows['value']=pd.to_numeric(rows['value'],errors='coerce')
        rows['published_at']=pd.to_datetime(rows['published_at'],errors='coerce')
    summary=[]; issues=[]
    for src in EXPECTED:
        cc=CURRENCY.get(src,currency)
        df=rows.loc[(rows.source==src)&(rows.currency==cc)].sort_values('date') if len(rows) else pd.DataFrame(columns=['date','value','published_at'])
        valid=df.dropna(subset=['date','value'])
        lower,upper=RANGES.get(src,(-np.inf,np.inf))
        invalid=int((~df.value.between(lower,upper) | df.value.isna() | df.date.isna()).sum()) if len(df) else 0
        pub=int(df.published_at.notna().sum()) if len(df) else 0
        months=pd.period_range(start,end,freq='M') if src in MONTHLY else []
        present=set(valid.date.dt.to_period('M')) if len(valid) else set()
        missing=[str(m) for m in months if m not in present]
        business_missing=None
        if src in {'interbank','official','cash_sell','cash_buy','eurusd'}:
            expected=set(pd.bdate_range(start,end).normalize())
            actual=set(valid.date.dt.normalize())
            business_missing=len(expected-actual)
        summary.append({'Показник':src,'Валюта':cc,'Записів':len(df),'Перша дата':str(valid.date.min().date()) if len(valid) else '—',
                        'Остання дата':str(valid.date.max().date()) if len(valid) else '—',
                        'Некоректні/підозрілі значення':invalid,'Без дати публікації':len(df)-pub,
                        'Пропущено місяців':len(missing) if src in MONTHLY else None,
                        'Пропущено буднів (орієнтовно)':business_missing})
        if invalid: issues.append({'Показник':src,'Проблема':'Підозрілі значення або дата','Кількість':invalid,'Деталі':'Перевірити одиниці та джерело'})
        if missing: issues.append({'Показник':src,'Проблема':'Відсутні місяці','Кількість':len(missing),'Деталі':', '.join(missing[:24])})
        if business_missing: issues.append({'Показник':src,'Проблема':'Відсутні будні (не обов’язково торгові дні)','Кількість':business_missing,'Деталі':'Календар свят не враховано'})
        if len(df) and pub<len(df): issues.append({'Показник':src,'Проблема':'Непідтверджені дати публікації','Кількість':len(df)-pub,'Деталі':'Виключати з PIT-макроознак'})
    if len(duplicates): issues.append({'Показник':'усі','Проблема':'Дублікати ключа в SQLite','Кількість':len(duplicates),'Деталі':'Перевірити схему БД'})
    return pd.DataFrame(summary),pd.DataFrame(issues,columns=['Показник','Проблема','Кількість','Деталі'])
