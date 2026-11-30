# -*- coding: utf-8 -*-
"""Data diagnostics; no invented publication dates or synthetic observations."""
import csv, math
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from statistics import median

MONTHLY = {'interventions_nbu.csv', 'reserves_nbu.csv', 'cpi_sssu.csv'}
DATE_COLUMNS = {'date', 'publication_date', 'available_at', 'published_at'}

def read(path):
    for encoding in ('utf-8-sig', 'cp1251', 'utf-8'):
        try:
            with open(path, encoding=encoding, newline='') as stream:
                reader=csv.DictReader(stream)
                return reader.fieldnames or [], list(reader)
        except UnicodeDecodeError:
            continue
    raise ValueError('Невідоме кодування CSV')

def diagnose(filename, fields, rows):
    n=len(rows); lines=[]; warnings=[]
    parsed=[]; invalid=[]
    for i,r in enumerate(rows,2):
        try: parsed.append(date.fromisoformat((r.get('date') or '').strip()))
        except (TypeError,ValueError): invalid.append(i)
    counts=Counter(parsed)
    duplicates=sum(v-1 for v in counts.values() if v>1)
    lines.append(f'Записів: {n} | Коректних дат: {len(parsed)} | Унікальних дат: {len(counts)}')
    lines.append(f'Некоректних дат: {len(invalid)} | Дублікатів: {duplicates}')
    if invalid: warnings.append(f'Некоректні дати у рядках: {invalid[:10]}')
    if duplicates: warnings.append(f'Дублікати дат: {duplicates}')
    if parsed:
        first,last=min(parsed),max(parsed)
        lines.append(f'Період: {first} — {last}')
        if filename in MONTHLY:
            observed={(d.year,d.month) for d in parsed}
            expected={(first.year+(first.month-1+i)//12, (first.month-1+i)%12+1) for i in range((last.year-first.year)*12+last.month-first.month+1)}
            missing=sorted(expected-observed)
            lines.append(f'Відсутні місяці: {len(missing)}'+(' | '+', '.join(f'{y}-{m:02d}' for y,m in missing[:12]) if missing else ''))
            if missing: warnings.append('Є відсутні місяці')
        elif filename=='key_rate_nbu.csv':
            lines.append('Облікова ставка: подієвий ряд. Відсутні будні НЕ вважаються пропусками.')
        else:
            d=first; expected=set()
            while d<=last:
                if d.weekday()<5: expected.add(d)
                d+=timedelta(days=1)
            missing=sorted(expected-set(parsed))
            lines.append(f'Відсутні будні (можливі свята/неробочі дні): {len(missing)}')
            if missing: lines.append('Перші дати: '+', '.join(map(str,missing[:12])))
    lines.append('\nПРОПУСКИ ТА ЧИСЛОВІ ЗНАЧЕННЯ')
    for col in fields:
        empty=sum(not (r.get(col) or '').strip() for r in rows)
        lines.append(f'  {col}: порожніх {empty} ({100*empty/n:.1f}%)' if n else f'  {col}: порожніх 0')
        if col.lower() in DATE_COLUMNS: continue
        vals=[]; bad=0; indexed=[]
        for i,r in enumerate(rows,2):
            raw=(r.get(col) or '').strip().replace(',','.')
            if not raw: continue
            try:
                value=float(raw)
                if not math.isfinite(value): raise ValueError()
                vals.append(value); indexed.append((i,value))
            except ValueError: bad+=1
        if bad: warnings.append(f'{col}: {bad} нечислових або нескінченних значень')
        if not vals: continue
        center=median(vals); mad=median([abs(x-center) for x in vals])
        lines.append(f'    min={min(vals):.5f}, медіана={center:.5f}, max={max(vals):.5f}')
        # MAD is a flag, not proof of an error. On FX series structural breaks can be real.
        if len(vals)>=12 and mad>0:
            suspects=[i for i,v in indexed if abs(v-center)/(1.4826*mad)>6]
            lines.append(f'    Кандидати в аномалії (robust z > 6): {len(suspects)}'+(f' | рядки {suspects[:10]}' if suspects else ''))
        if col in ('usd_nbu','cash_usd_privat_sale','eur_usd','key_rate_percent','buy','sell','mid','gross_reserves_usd_bn','net_reserves_usd_bn','cpi_index_prev_month'):
            nonpositive=sum(v<=0 for v in vals)
            if nonpositive: warnings.append(f'{col}: {nonpositive} недодатних значень')
    lines.append('\nУЗГОДЖЕНІСТЬ')
    if filename=='interbank_usd_uah.csv':
        bad=0
        for r in rows:
            try:
                if r.get('buy') and r.get('sell') and float(r['buy'])>float(r['sell']): bad+=1
            except ValueError: pass
        lines.append(f'Міжбанк: buy > sell у {bad} записах')
        if bad: warnings.append('Курс купівлі перевищує продаж')
    if filename=='spread_usd_uah.csv':
        bad=0
        for r in rows:
            try:
                if abs(float(r['cash_usd_privat_sale'])-float(r['usd_nbu'])-float(r['spread_uah']))>0.00002:bad+=1
            except (ValueError,KeyError,TypeError):bad+=1
        lines.append(f'Перевірка формули спреду: невідповідностей {bad}')
        if bad:warnings.append('Помилки у формулі спреду')
    lines.append('\nДАТИ ПУБЛІКАЦІЇ ТА ДОСТУПНОСТІ')
    publication=[c for c in fields if c.lower() in ('publication_date','available_at','published_at')]
    if publication:
        for c in publication:
            valid=sum(bool((r.get(c) or '').strip()) for r in rows)
            lines.append(f'{c}: заповнено {valid}/{n}; походження дат необхідно перевірити')
            if valid<n: warnings.append(f'{c}: частина дат відсутня')
    else:
        lines.append('Дати publication_date / available_at не надано джерелом.')
        lines.append('НЕ створюємо фіктивні дати публікації. Для ML потрібен окремий календар доступності.')
        if filename in MONTHLY: warnings.append('Місячний показник без підтверджених дат публікації: ризик витоку майбутньої інформації')
    if warnings:
        lines.append('\nПОПЕРЕДЖЕННЯ')
        lines.extend('  ! '+w for w in warnings)
    else: lines.append('\nЯвних проблем у виконаних перевірках не виявлено.')
    lines.append('\nПримітка: статистичні викиди можуть бути реальними змінами валютного режиму; без перевірки не видаляти.')
    return '\n'.join(lines),len(warnings)

def full_report(data_dir, datasets):
    output=['ЗВІТ ПРО ЯКІСТЬ ДАНИХ — UAH Spread Forecast', 'Дані не змінено; дати публікації не вигадано.', '='*72]
    total=0
    for label, filename in datasets:
        output.extend(['',f'{label} [{filename}]','-'*72])
        path=Path(data_dir)/filename
        if not path.exists(): output.append('ФАЙЛ ВІДСУТНІЙ');total+=1;continue
        try:
            fields,rows=read(path)
            report,warnings=diagnose(filename,fields,rows)
            output.append(report);total+=warnings
        except Exception as e: output.append(f'ПОМИЛКА: {e}');total+=1
    output.extend(['','='*72,f'Загалом попереджень: {total}'])
    return '\n'.join(output)
