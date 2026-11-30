# -*- coding: utf-8 -*-
"""Hybrid UAH spread data downloader: 5 online sources + 3 user CSV imports."""
import csv, json, queue, sqlite3, threading, tkinter as tk, subprocess, sys, os, time, shutil
from tkinter import ttk, messagebox, filedialog
from pathlib import Path
from datetime import date, datetime
from download import official, privat, eurusd, DATA, ROOT
from extra_sources import key_rate
from minfin_interbank import download_minfin
from data_quality import diagnose, full_report

ONLINE = [
 ('Офіційний USD/UAH — НБУ', 'usd_nbu.csv', official),
 ('Готівковий USD/UAH — ПриватБанк', 'cash_usd_privat.csv', privat),
 ('EUR/USD — ЄЦБ', 'eur_usd.csv', eurusd),
 ('Облікова ставка — НБУ', 'key_rate_nbu.csv', key_rate),
 ('Міжбанківський USD/UAH — Мінфін', 'interbank_usd_uah.csv', None),
]
IMPORTS = [
 ('Валютні інтервенції — НБУ', 'interventions_nbu.csv', ['date','buy_billion_usd','sell_billion_usd_signed','balance_billion_usd']),
 ('Міжнародні резерви — НБУ', 'reserves_nbu.csv', ['date','gross_reserves_usd_bn','net_reserves_usd_bn']),
 ('ІСЦ — Держстат', 'cpi_sssu.csv', ['date','cpi_index_prev_month']),
]
ALL_FILES = [
 ('Офіційний USD/UAH — НБУ','usd_nbu.csv',['date','usd_nbu']),
 ('Готівковий USD/UAH — ПриватБанк','cash_usd_privat.csv',['date','cash_usd_privat_sale']),
 ('EUR/USD — ЄЦБ','eur_usd.csv',['date','eur_usd']),
 ('Облікова ставка — НБУ','key_rate_nbu.csv',['date','key_rate_percent']),
 ('Міжбанківський USD/UAH — Мінфін','interbank_usd_uah.csv',['date','buy','sell','mid']),
 *IMPORTS,
]

def read_csv(path):
    for enc in ('utf-8-sig','cp1251','utf-8'):
        try:
            with open(path,'r',encoding=enc,newline='') as f:
                rd=csv.DictReader(f); return rd.fieldnames or [], list(rd)
        except UnicodeDecodeError: continue
    raise ValueError(f'Не вдалося прочитати кодування CSV: {path}')

def validate_csv(path, required):
    fields, rows=read_csv(path)
    missing=[x for x in required if x not in fields]
    if missing: raise ValueError(f'{Path(path).name}: немає колонок {missing}. Наявні: {fields}')
    if not rows: raise ValueError(f'{Path(path).name}: файл порожній')
    for n,row in enumerate(rows,2):
        if not (row.get(required[0]) or '').strip(): raise ValueError(f'{Path(path).name}: порожня дата у рядку {n}')
        for col in required[1:]:
            val=(row.get(col) or '').strip()
            if val:
                try: float(val.replace(',','.'))
                except ValueError: raise ValueError(f'{Path(path).name}: нечислове значення {col}, рядок {n}: {val}')
    return fields,rows

def normalize_interbank(path):
    """Accept CSV with date + buy/sell, or date + mid; write canonical CSV.

    Dates must be explicit: calendar-page copies without reliable dates are rejected.
    """
    fields, rows = read_csv(path)
    lookup = {f.strip().lower(): f for f in fields}
    def key(*aliases):
        return next((lookup[a] for a in aliases if a in lookup), None)
    date_col = key('date','дата','day')
    buy_col = key('buy','bid','купівля','покупка')
    sell_col = key('sell','ask','продаж','продажа')
    mid_col = key('mid','middle','середній','rate')
    if not date_col or not ((buy_col and sell_col) or mid_col):
        raise ValueError('Для міжбанку потрібен CSV із колонками date,buy,sell (або date,mid). Кожен рядок повинен мати повну дату YYYY-MM-DD.')
    normalized = {}
    for i, row in enumerate(rows, 2):
        raw = (row.get(date_col) or '').strip()
        if not raw: continue
        try:
            d = date.fromisoformat(raw)
            def number(col):
                v = (row.get(col) or '').strip().replace(',','.') if col else ''
                return float(v) if v else None
            buy, sell, mid = number(buy_col), number(sell_col), number(mid_col)
            if mid is None and buy is not None and sell is not None: mid=(buy+sell)/2
            if mid is None: raise ValueError('немає курсу')
            if buy is not None and sell is not None and buy>sell: raise ValueError('buy більше sell')
            if raw in normalized: raise ValueError('дубльована дата')
            normalized[raw]={'date':raw,'buy':f'{buy:.6f}' if buy is not None else '', 'sell':f'{sell:.6f}' if sell is not None else '', 'mid':f'{mid:.6f}'}
        except Exception as exc: raise ValueError(f'Помилка міжбанку в рядку {i}: {exc}') from exc
    if not normalized: raise ValueError('У CSV немає рядків із котируваннями')
    DATA.mkdir(exist_ok=True)
    out=DATA/'interbank_usd_uah.csv'
    with out.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['date','buy','sell','mid']);writer.writeheader();writer.writerows(normalized[k] for k in sorted(normalized))
    return len(normalized)

def import_one(path, target, required):
    fields,rows=validate_csv(path,required)
    DATA.mkdir(exist_ok=True)
    shutil.copy2(path,DATA/target)
    return len(rows), fields, rows

def make_spread():
    f1,r1=read_csv(DATA/'usd_nbu.csv'); f2,r2=read_csv(DATA/'cash_usd_privat.csv')
    for c in ('date','usd_nbu'):
        if c not in f1: raise ValueError(f'usd_nbu.csv: відсутня колонка {c}')
    for c in ('date','cash_usd_privat_sale'):
        if c not in f2: raise ValueError(f'cash_usd_privat.csv: відсутня колонка {c}')
    official_map={r['date']:float(r['usd_nbu'].replace(',','.')) for r in r1 if r.get('date') and r.get('usd_nbu')}
    cash_map={r['date']:float(r['cash_usd_privat_sale'].replace(',','.')) for r in r2 if r.get('date') and r.get('cash_usd_privat_sale')}
    common=sorted(set(official_map)&set(cash_map))
    if not common: raise ValueError('Немає спільних дат офіційного та готівкового USD/UAH')
    rows=[{'date':d,'usd_nbu':f'{official_map[d]:.6f}','cash_usd_privat_sale':f'{cash_map[d]:.6f}','spread_uah':f'{cash_map[d]-official_map[d]:.6f}'} for d in common]
    path=DATA/'spread_usd_uah.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['date','usd_nbu','cash_usd_privat_sale','spread_uah']);w.writeheader();w.writerows(rows)
    return rows

def import_database():
    db=ROOT/'uah_data.sqlite'; report=[]
    with sqlite3.connect(db) as con:
        for idx,(label,filename,required) in enumerate(ALL_FILES,1):
            path=DATA/filename
            if not path.exists():
                raise FileNotFoundError(f'Не знайдено {filename}. Спочатку завантаж онлайн-дані або імпортуй CSV.')
            fields,rows=validate_csv(path,required)
            table=f'indicator_{idx}'
            con.execute(f'DROP TABLE IF EXISTS "{table}"')
            con.execute(f'CREATE TABLE "{table}" ('+', '.join('"'+c.replace('"','')+'" TEXT' for c in fields)+')')
            con.executemany(f'INSERT INTO "{table}" VALUES ('+','.join('?' for _ in fields)+')',[[r.get(c,'') for c in fields] for r in rows])
            ds=[r[required[0]] for r in rows if r.get(required[0])]
            report.append({'indicator':label,'file':filename,'rows':len(rows),'first_date':min(ds) if ds else None,'last_date':max(ds) if ds else None})
        spread=make_spread()
        fields,rows=read_csv(DATA/'spread_usd_uah.csv')
        con.execute('DROP TABLE IF EXISTS spread_usd_uah')
        con.execute('CREATE TABLE spread_usd_uah (date TEXT, usd_nbu REAL, cash_usd_privat_sale REAL, spread_uah REAL)')
        con.executemany('INSERT INTO spread_usd_uah VALUES (?,?,?,?)',[(r['date'],float(r['usd_nbu']),float(r['cash_usd_privat_sale']),float(r['spread_uah'])) for r in rows])
    result={'status':'success','indicators':report,'spread_rows':len(spread),'spread_file':str(DATA/'spread_usd_uah.csv'),'database':str(db)}
    (ROOT/'csv_import_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result

def refresh_spread_only():
    """Recalculate target from existing source CSVs, independently of other indicators."""
    rows=make_spread()
    db=ROOT/'uah_data.sqlite'
    with sqlite3.connect(db) as con:
        con.execute('CREATE TABLE IF NOT EXISTS spread_usd_uah (date TEXT, usd_nbu REAL, cash_usd_privat_sale REAL, spread_uah REAL)')
        con.execute('DELETE FROM spread_usd_uah')
        con.executemany('INSERT INTO spread_usd_uah VALUES (?,?,?,?)',
                        [(r['date'],float(r['usd_nbu']),float(r['cash_usd_privat_sale']),float(r['spread_uah'])) for r in rows])
    return rows

class App:
 def __init__(self,root):
    self.root=root
    root.title('UAH Spread Forecast | Дані валютного ринку')
    root.geometry('1120x800');root.minsize(900,650)
    root.configure(bg='#f2f5fa')
    self.events=queue.Queue()
    self.configure_style()
    outer=ttk.Frame(root,style='Page.TFrame',padding=22)
    outer.pack(fill='both',expand=True)
    header=ttk.Frame(outer,style='Page.TFrame');header.pack(fill='x',pady=(0,14))
    ttk.Label(header,text='UAH Spread Forecast',style='Title.TLabel').pack(anchor='w')
    ttk.Label(header,text='Завантаження та зберігання 8 показників валютного ринку',style='Muted.TLabel').pack(anchor='w',pady=(3,0))
    panel=ttk.Frame(outer,style='Card.TFrame',padding=18);panel.pack(fill='x')
    dates=ttk.Frame(panel,style='Card.TFrame');dates.pack(fill='x',pady=(0,12))
    ttk.Label(dates,text='Період даних',style='Section.TLabel').pack(side='left',padx=(0,20))
    ttk.Label(dates,text='Від',style='CardText.TLabel').pack(side='left')
    self.start=tk.StringVar(value='2022-01-01')
    ttk.Entry(dates,textvariable=self.start,width=15).pack(side='left',padx=(7,22))
    ttk.Label(dates,text='До',style='CardText.TLabel').pack(side='left')
    self.end=tk.StringVar(value='2026-10-30')
    ttk.Entry(dates,textvariable=self.end,width=15).pack(side='left',padx=(7,0))
    ttk.Separator(panel).pack(fill='x',pady=(0,12))
    ttk.Label(panel,text='Показники',style='Section.TLabel').pack(anchor='w',pady=(0,8))
    self.status={};self.selected={};self.import_status={}
    for name,filename,fn in ONLINE:
        row=ttk.Frame(panel,style='Card.TFrame');row.pack(fill='x',pady=3)
        exists=(DATA/filename).exists()
        var=tk.BooleanVar(value=not exists)
        self.selected[filename]=var
        ttk.Checkbutton(row,text=name,variable=var,style='Indicator.TCheckbutton').pack(side='left',fill='x',expand=True)
        lab=ttk.Label(row,text='Збережено' if exists else 'Файл відсутній',style='Status.TLabel',width=27,anchor='e')
        lab.pack(side='right');self.status[name]=lab
    for label,filename,required in IMPORTS:
        row=ttk.Frame(panel,style='Card.TFrame');row.pack(fill='x',pady=3)
        var=tk.BooleanVar(value=(DATA/filename).exists())
        self.selected[filename]=var
        ttk.Checkbutton(row,text=label+' (CSV)',variable=var,style='Indicator.TCheckbutton').pack(side='left',fill='x',expand=True)
        lab=ttk.Label(row,text=self.csv_status(filename,required),style='Status.TLabel',width=27,anchor='e')
        lab.pack(side='right');self.import_status[label]=lab
    actions=ttk.Frame(outer,style='Page.TFrame');actions.pack(fill='x',pady=(14,8))
    self.btn_online=ttk.Button(actions,text='⬇  Завантажити показники',style='Primary.TButton',command=self.run_online)
    self.btn_online.pack(side='left')
    ttk.Button(actions,text='▤  Переглянути дані',style='Secondary.TButton',command=self.show_data).pack(side='left',padx=(10,0))
    ttk.Button(actions,text='⚙  Інструменти',style='Secondary.TButton',command=self.show_tools).pack(side='left',padx=(10,0))
    ttk.Button(actions,text='📁  Папка CSV',style='Secondary.TButton',command=self.open_data).pack(side='left',padx=(10,0))
    self.progress=ttk.Progressbar(actions,mode='indeterminate',length=120);self.progress.pack(side='right',padx=(10,0))
    self.elapsed=ttk.Label(actions,text='Готово до роботи',style='Muted.TLabel');self.elapsed.pack(side='right')
    loghead=ttk.Frame(outer,style='Page.TFrame');loghead.pack(fill='x',pady=(8,5))
    ttk.Label(loghead,text='Журнал операцій',style='SectionPage.TLabel').pack(side='left')
    logwrap=ttk.Frame(outer,style='Card.TFrame',padding=2);logwrap.pack(fill='both',expand=True)
    self.log=tk.Text(logwrap,height=10,wrap='word',font=('Consolas',10),bg='#ffffff',fg='#334155',relief='flat',borderwidth=0,padx=12,pady=12,insertbackground='#1e293b')
    self.log.pack(side='left',fill='both',expand=True)
    scroll=ttk.Scrollbar(logwrap,orient='vertical',command=self.log.yview);scroll.pack(side='right',fill='y');self.log.configure(yscrollcommand=scroll.set)
    self.log.insert('end','Оберіть галочками показники для оновлення. Наявні файли без галочок не завантажуються повторно.\n')
    root.after(150,self.poll)
 def configure_style(self):
    style=ttk.Style(self.root)
    if 'clam' in style.theme_names():style.theme_use('clam')
    style.configure('Page.TFrame',background='#f2f5fa')
    style.configure('Card.TFrame',background='#ffffff')
    style.configure('Title.TLabel',background='#f2f5fa',foreground='#102a43',font=('Segoe UI',23,'bold'))
    style.configure('Muted.TLabel',background='#f2f5fa',foreground='#64748b',font=('Segoe UI',10))
    style.configure('Section.TLabel',background='#ffffff',foreground='#172b4d',font=('Segoe UI',12,'bold'))
    style.configure('SectionPage.TLabel',background='#f2f5fa',foreground='#172b4d',font=('Segoe UI',11,'bold'))
    style.configure('CardText.TLabel',background='#ffffff',foreground='#475569',font=('Segoe UI',10))
    style.configure('Status.TLabel',background='#ffffff',foreground='#64748b',font=('Segoe UI',9))
    style.configure('Indicator.TCheckbutton',background='#ffffff',foreground='#1e293b',font=('Segoe UI',10),padding=(3,4))
    style.map('Indicator.TCheckbutton',background=[('active','#ffffff')])
    style.configure('Primary.TButton',font=('Segoe UI',10,'bold'),padding=(15,10),background='#2563eb',foreground='#ffffff',borderwidth=0)
    style.map('Primary.TButton',background=[('active','#1d4ed8'),('disabled','#94a3b8')],foreground=[('disabled','#ffffff')])
    style.configure('Secondary.TButton',font=('Segoe UI',10),padding=(12,10),background='#ffffff',foreground='#1e40af',borderwidth=1)
    style.map('Secondary.TButton',background=[('active','#eaf1ff')])
    style.configure('Data.Treeview',font=('Segoe UI',10),rowheight=29,background='#ffffff',fieldbackground='#ffffff',foreground='#334155')
    style.configure('Data.Treeview.Heading',font=('Segoe UI',10,'bold'),background='#eaf0f9',foreground='#172b4d')
    style.map('Data.Treeview',background=[('selected','#dbeafe')],foreground=[('selected','#1e3a8a')])
 def csv_status(self,filename,required):
    path=DATA/filename
    if not path.exists(): return 'Файл відсутній'
    try:
        _,rows=validate_csv(path,required)
        return f'OK · {len(rows)} рядків'
    except Exception as e:
        return f'Помилка CSV: {e}'
 def refresh_csv_status(self):
    for label,filename,required in IMPORTS:
        self.import_status[label].config(text=self.csv_status(filename,required))
 def show_data(self):
    window=tk.Toplevel(self.root)
    window.title('UAH Spread Forecast | Перегляд даних')
    window.geometry('1050x640');window.minsize(760,480)
    window.configure(bg='#f2f5fa')
    body=ttk.Frame(window,style='Page.TFrame',padding=18);body.pack(fill='both',expand=True)
    ttk.Label(body,text='Збережені дані',style='Title.TLabel').pack(anchor='w')
    ttk.Label(body,text='Перегляд CSV без повторного завантаження з інтернету',style='Muted.TLabel').pack(anchor='w',pady=(2,14))
    top=ttk.Frame(body,style='Page.TFrame');top.pack(fill='x',pady=(0,9))
    options=[(label,filename) for label,filename,_ in ALL_FILES]
    selected=tk.StringVar(value=options[0][0])
    ttk.Label(top,text='Набір даних:',style='SectionPage.TLabel').pack(side='left',padx=(0,12))
    combo=ttk.Combobox(top,textvariable=selected,values=[x[0] for x in options],state='readonly',width=48)
    combo.pack(side='left')
    info=ttk.Label(body,text='',style='Muted.TLabel');info.pack(anchor='w',pady=(0,9))
    tabs=ttk.Notebook(body)
    tabs.pack(fill='both',expand=True)
    table_tab=ttk.Frame(tabs,style='Card.TFrame',padding=5)
    quality_tab=ttk.Frame(tabs,style='Card.TFrame',padding=14)
    tabs.add(table_tab,text='  Таблиця даних  ')
    tabs.add(quality_tab,text='  Якість даних  ')
    quality_summary=ttk.Label(quality_tab,text='',style='Section.TLabel',wraplength=850,justify='left')
    quality_summary.pack(anchor='w',pady=(0,12))
    quality_text=tk.Text(quality_tab,wrap='word',font=('Consolas',10),bg='#ffffff',fg='#334155',relief='flat',padx=10,pady=10)
    quality_text.pack(fill='both',expand=True)
    quality_text.configure(state='disabled')
    holder=ttk.Frame(table_tab,style='Card.TFrame');holder.pack(fill='both',expand=True)
    tree=ttk.Treeview(holder,show='headings',style='Data.Treeview')
    sy=ttk.Scrollbar(holder,orient='vertical',command=tree.yview)
    sx=ttk.Scrollbar(holder,orient='horizontal',command=tree.xview)
    tree.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
    holder.columnconfigure(0,weight=1);holder.rowconfigure(0,weight=1)
    tree.grid(row=0,column=0,sticky='nsew');sy.grid(row=0,column=1,sticky='ns');sx.grid(row=1,column=0,sticky='ew')
    def render_quality(filename,fields,rows):
        report,warnings=diagnose(filename,fields,rows)
        quality_summary.config(text=f'Діагностика: {filename} — {len(rows)} записів · попереджень: {warnings}')
        quality_text.configure(state='normal');quality_text.delete('1.0','end')
        quality_text.insert('1.0',report);quality_text.configure(state='disabled')
    def save_all_quality():
        datasets=[(label,filename) for label,filename,_ in ALL_FILES]+[('Спред USD/UAH','spread_usd_uah.csv')]
        report=full_report(DATA,datasets)
        target=ROOT/'data_quality_report.txt'
        target.write_text(report,encoding='utf-8-sig')
        quality_summary.config(text=f'Звіт для всіх 9 наборів збережено: {target.name}')
        quality_text.configure(state='normal');quality_text.delete('1.0','end')
        quality_text.insert('1.0',report);quality_text.configure(state='disabled')
    ttk.Button(quality_tab,text='Перевірити всі 8 показників і спред · зберегти звіт',
               style='Secondary.TButton',command=save_all_quality).pack(anchor='w',pady=(0,8))
    def load(*_):
        tree.delete(*tree.get_children())
        filename=dict(options)[selected.get()]
        path=DATA/filename
        if not path.exists():
            tree['columns']=();info.config(text=f'Файл {filename} відсутній');quality_summary.config(text='Файл відсутній');quality_text.configure(state='normal');quality_text.delete('1.0','end');quality_text.configure(state='disabled');return
        try:
            fields,rows=read_csv(path)
            render_quality(filename,fields,rows)
            tree['columns']=fields
            for field in fields:
                tree.heading(field,text=field)
                tree.column(field,width=max(130,min(240,len(field)*11+32)),minwidth=100,stretch=True)
            for row in rows[:1000]:tree.insert('', 'end',values=[row.get(f,'') for f in fields])
            dates=[r.get('date','') for r in rows if r.get('date')]
            span=f' · {min(dates)} — {max(dates)}' if dates else ''
            shown=f' · показано перші {min(len(rows),1000)}' if len(rows)>1000 else ''
            info.config(text=f'{filename} · {len(rows)} записів{span}{shown}')
        except Exception as exc:info.config(text=f'Помилка читання: {exc}')
    combo.bind('<<ComboboxSelected>>',load)
    ttk.Button(top,text='Оновити таблицю',style='Secondary.TButton',command=load).pack(side='left',padx=12)
    load()
 def show_tools(self):
    window=tk.Toplevel(self.root)
    window.title('UAH Spread Forecast | Інструменти')
    window.geometry('1060x720');window.minsize(780,530)
    window.configure(bg='#f2f5fa')
    tabs=ttk.Notebook(window)
    tabs.pack(fill='both',expand=True,padx=12,pady=12)
    tools_body=ttk.Frame(tabs,style='Card.TFrame',padding=18)
    tabs.add(tools_body,text='Спред USD/UAH')
    ml_tab=ttk.Frame(tabs,style='Card.TFrame',padding=18)
    tabs.add(ml_tab,text='Машинне навчання')
    ttk.Label(tools_body,text='Інструменти · Спред USD/UAH',style='Section.TLabel').pack(anchor='w',pady=(0,5))
    ttk.Label(tools_body,text='Розрахунок, графік і таблиця спреду з локальних CSV. Повторне завантаження показників не потрібне.',style='CardText.TLabel').pack(anchor='w',pady=(0,15))
    # Independent target-variable view: no re-download of eight sources.
    spread_toolbar=ttk.Frame(tools_body,style='Card.TFrame');spread_toolbar.pack(fill='x',pady=(0,10))
    ttk.Label(spread_toolbar,text='Від:',style='Section.TLabel').pack(side='left')
    spread_start=tk.StringVar(value='2022-01-01')
    ttk.Entry(spread_toolbar,textvariable=spread_start,width=13).pack(side='left',padx=(5,12))
    ttk.Label(spread_toolbar,text='До:',style='Section.TLabel').pack(side='left')
    spread_end=tk.StringVar(value=date.today().isoformat())
    ttk.Entry(spread_toolbar,textvariable=spread_end,width=13).pack(side='left',padx=(5,12))
    spread_info=ttk.Label(tools_body,text='',style='Muted.TLabel',wraplength=900)
    spread_info.pack(anchor='w',pady=(0,7))
    spread_chart=tk.Canvas(tools_body,bg='#ffffff',height=205,highlightthickness=1,highlightbackground='#dce5f1')
    spread_chart.pack(fill='x',pady=(0,9))
    spread_holder=ttk.Frame(tools_body,style='Card.TFrame');spread_holder.pack(fill='both',expand=True)
    spread_tree=ttk.Treeview(spread_holder,show='headings',height=8,style='Data.Treeview')
    spread_cols=('date','usd_nbu','cash_usd_privat_sale','spread_uah')
    spread_tree['columns']=spread_cols
    for c,label in zip(spread_cols,('Дата','Офіційний НБУ, грн','Готівковий продаж, грн','Спред, грн')):
        spread_tree.heading(c,text=label);spread_tree.column(c,width=170,anchor='center',stretch=True)
    spread_sy=ttk.Scrollbar(spread_holder,orient='vertical',command=spread_tree.yview)
    spread_tree.configure(yscrollcommand=spread_sy.set)
    spread_holder.columnconfigure(0,weight=1);spread_holder.rowconfigure(0,weight=1)
    spread_tree.grid(row=0,column=0,sticky='nsew');spread_sy.grid(row=0,column=1,sticky='ns')
    spread_plot_data=[]
    def draw_spread_chart(*_):
        spread_chart.delete('all')
        w=max(300,spread_chart.winfo_width());h=max(150,spread_chart.winfo_height())
        left,right,top,bottom=62,18,16,30
        x0,x1=left,w-right;y0,y1=top,h-bottom
        spread_chart.create_line(x0,y0,x0,y1,x1,y1,fill='#94a3b8')
        if not spread_plot_data:
            spread_chart.create_text(w/2,h/2,text='Немає даних за вибраний період',fill='#64748b');return
        vals=[v for _,v in spread_plot_data];lo=min(vals);hi=max(vals)
        if hi==lo:hi=lo+0.5;lo-=0.5
        pad=(hi-lo)*.08;lo-=pad;hi+=pad
        for k in range(5):
            y=y1-(y1-y0)*k/4
            spread_chart.create_line(x0,y,x1,y,fill='#edf2f7')
            spread_chart.create_text(x0-7,y,text=f'{lo+(hi-lo)*k/4:.2f}',anchor='e',fill='#64748b',font=('Segoe UI',9))
        n=len(vals)
        coords=[]
        for i,v in enumerate(vals):
            x=x0+(x1-x0)*(i/max(n-1,1));y=y1-(v-lo)/(hi-lo)*(y1-y0)
            coords.extend((x,y))
        if len(coords)>=4:spread_chart.create_line(*coords,fill='#2563eb',width=2,smooth=False)
        else:spread_chart.create_oval(coords[0]-3,coords[1]-3,coords[0]+3,coords[1]+3,fill='#2563eb',outline='')
        spread_chart.create_text(x0,y1+15,text=spread_plot_data[0][0],anchor='w',fill='#64748b',font=('Segoe UI',9))
        spread_chart.create_text(x1,y1+15,text=spread_plot_data[-1][0],anchor='e',fill='#64748b',font=('Segoe UI',9))
    def load_spread():
        nonlocal spread_plot_data
        try:
            start=date.fromisoformat(spread_start.get().strip()).isoformat()
            end=date.fromisoformat(spread_end.get().strip()).isoformat()
            if start>end:raise ValueError('Дата «Від» пізніша за дату «До»')
            path=DATA/'spread_usd_uah.csv'
            if not path.exists():raise FileNotFoundError('Файл спреду відсутній. Натисни «Перерахувати спред».')
            fields,rows=read_csv(path)
            if any(c not in fields for c in spread_cols):raise ValueError('Невірна структура CSV спреду')
            chosen=sorted((r for r in rows if start<=r.get('date','')<=end),key=lambda r:r['date'])
            spread_plot_data=[(r['date'],float(r['spread_uah'])) for r in chosen]
            spread_tree.delete(*spread_tree.get_children())
            for r in chosen:spread_tree.insert('', 'end',values=[r.get(c,'') for c in spread_cols])
            if chosen:
                vals=[v for _,v in spread_plot_data]
                spread_info.config(text=f'Спільних дат: {len(chosen)}  |  Середній спред: {sum(vals)/len(vals):.4f} грн  |  Мінімум: {min(vals):.4f} грн  |  Максимум: {max(vals):.4f} грн  |  Період: {chosen[0]["date"]} — {chosen[-1]["date"]}')
            else:spread_info.config(text='За вибраний період спільних дат немає.')
            draw_spread_chart()
        except Exception as exc:
            spread_info.config(text=f'Помилка: {exc}');spread_plot_data=[];draw_spread_chart()
    def recalc_spread():
        try:
            rows=refresh_spread_only()
            load_spread()
            self.log.insert('end',f'Спред перераховано: {len(rows)} спільних дат. CSV та SQLite оновлено.\n')
            self.log.see('end')
        except Exception as exc:messagebox.showerror('Не вдалося перерахувати спред',str(exc),parent=window)
    ttk.Button(spread_toolbar,text='Показати період',style='Secondary.TButton',command=load_spread).pack(side='left',padx=(0,8))
    ttk.Button(spread_toolbar,text='Перерахувати спред',style='Secondary.TButton',command=recalc_spread).pack(side='left')
    spread_chart.bind('<Configure>',draw_spread_chart)
    load_spread()
    self.create_ml_tab(ml_tab)
 def create_ml_tab(self,parent):
    import pandas as pd
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    import ml_comparison
    state={'summary':None,'pred':None,'dm':None,'warnings':[],'stability':None}
    ttk.Label(parent,text='Порівняльне дослідження прогнозування спреду USD/UAH',style='Section.TLabel').pack(anchor='w',pady=(0,5))
    ttk.Label(parent,text='8 джерел · 7 моделей · walk-forward · горизонти 1, 5, 20 спостережених робочих днів',style='CardText.TLabel').pack(anchor='w',pady=(0,8))
    tabs=ttk.Notebook(parent);tabs.pack(fill='both',expand=True)
    pages={}
    for name in ('1. Експеримент','2. Порівняння моделей','3. Поглиблений аналіз','4. Звіт та експорт'):
        frame=ttk.Frame(tabs,padding=10);tabs.add(frame,text=name);pages[name[0]]=frame
    setup=pages['1'];compare_page=pages['2'];analysis=pages['3'];export=pages['4']
    bar=ttk.Frame(setup);bar.pack(fill='x',pady=8)
    start=tk.StringVar(value='2022-01-01');end=tk.StringVar(value='2026-08-26');count=tk.StringVar(value='60')
    ttk.Label(bar,text='Від:').pack(side='left');ttk.Entry(bar,textvariable=start,width=12).pack(side='left',padx=5)
    ttk.Label(bar,text='До:').pack(side='left');ttk.Entry(bar,textvariable=end,width=12).pack(side='left',padx=5)
    ttk.Label(bar,text='Тестових прогнозів:').pack(side='left',padx=(12,3))
    ttk.Combobox(bar,textvariable=count,values=('24','40','60','80'),width=5,state='readonly').pack(side='left')
    horizons={h:tk.BooleanVar(value=True) for h in (1,5,20)}
    for h,v in horizons.items():ttk.Checkbutton(bar,text=f'{h} дн.',variable=v).pack(side='left',padx=5)
    ttk.Label(setup,text='Моделі: випадкове блукання · сезонна наївна · ARIMA · ARIMAX · Gradient Boosting · LSTM · GRU',wraplength=950).pack(anchor='w',pady=8)
    ttk.Label(setup,text='Навчання: ковзне вікно до 420 доступних прикладів; часовий embargo за датою цільового значення. Всі моделі оцінюються на тих самих датах.',wraplength=950).pack(anchor='w',pady=8)
    status=ttk.Label(setup,text='Готово до запуску. Дані публікації місячних показників поки умовні.',wraplength=1000)
    status.pack(anchor='w',pady=10)
    progressbar=ttk.Progressbar(setup,mode='indeterminate');progressbar.pack(fill='x',pady=6)
    ttk.Label(setup,text='Примітка: 60–80 прогнозів для семи моделей і трьох горизонтів можуть обчислюватися тривалий час. Не закривайте програму під час експерименту.',wraplength=950).pack(anchor='w',pady=8)
    def make_table(where,columns,headings,widths,height=12):
        frame=ttk.Frame(where);frame.pack(fill='both',expand=True,pady=5)
        t=ttk.Treeview(frame,columns=columns,show='headings',height=height)
        for col,label,w in zip(columns,headings,widths):t.heading(col,text=label);t.column(col,width=w,anchor='center',stretch=True)
        scroll=ttk.Scrollbar(frame,orient='vertical',command=t.yview);t.configure(yscrollcommand=scroll.set)
        t.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y');return t
    ttk.Label(compare_page,text='Порівняння семи моделей за кожним горизонтом',style='Section.TLabel').pack(anchor='w')
    summary_tree=make_table(compare_page,('h','model','mae','rmse','direction','n'),('Горизонт','Модель','MAE (грн)','RMSE (грн)','Напрям (%)','Прогнозів'),(90,210,110,110,110,95),height=14)
    # Shared source-data coverage view: same 8 CSV files as the ML feature loader.
    source_audit_state={'data':None}
    def refresh_source_coverage():
        from ml_forecasting import publication_audit
        audit=publication_audit()
        source_audit_state['data']=audit
        for tree in (source_compare_tree,source_analysis_tree,source_export_tree):
            tree.delete(*tree.get_children())
            for r in audit.itertuples(index=False):
                tree.insert('','end',values=(r.source,r.first_date,r.last_date,r.rows,
                    r.verified_dates,r.missing_dates,r.status))
        return audit
    def make_source_panel(parent,label):
        section=ttk.LabelFrame(parent,text=label)
        section.pack(fill='x',pady=6)
        columns=('source','first','last','rows','pub','missing','status')
        tree=ttk.Treeview(section,columns=columns,show='headings',height=5)
        headers=('Показник','Перша дата','Остання дата','Записів','Дат публікації','Без дат','Стан доступності')
        widths=(185,100,100,75,110,80,360)
        for c,h,w in zip(columns,headers,widths):
            tree.heading(c,text=h);tree.column(c,width=w,anchor='center')
        tree.pack(fill='x',expand=True)
        return tree
    source_compare_tree=make_source_panel(compare_page,'Джерела даних, використані для порівняння моделей')
    source_analysis_tree=make_source_panel(analysis,'Вихідні дані та дати для поглибленого аналізу')
    controls=ttk.Frame(analysis);controls.pack(fill='x',pady=5)
    ttk.Label(controls,text='Графік:').pack(side='left')
    chart=tk.StringVar(value='Фактичний і прогнозований спред')
    ttk.Combobox(controls,textvariable=chart,state='readonly',width=35,values=('Фактичний і прогнозований спред','Порівняння MAE','Порівняння RMSE','Точність напряму','Розподіл помилок','Помилки за датами','Стабільність MAE за періодами','Дібольд–Маріано: p-value')).pack(side='left',padx=5)
    ttk.Label(controls,text='Горизонт:').pack(side='left',padx=(12,0));horizon=tk.StringVar(value='1')
    ttk.Combobox(controls,textvariable=horizon,values=('1','5','20'),width=5,state='readonly').pack(side='left',padx=5)
    ttk.Label(controls,text='Модель:').pack(side='left',padx=(12,0));model=tk.StringVar(value='LSTM')
    model_box=ttk.Combobox(controls,textvariable=model,values=ml_comparison.MODELS,width=22,state='readonly');model_box.pack(side='left',padx=5)
    def sync_model_control(*_):
        model_box.configure(state='readonly' if chart.get() in ('Фактичний і прогнозований спред','Розподіл помилок','Помилки за датами','Стабільність MAE за періодами') else 'disabled')
    chart.trace_add('write',sync_model_control)
    sync_model_control()
    fig=Figure(figsize=(9,4.5),dpi=95);ax=fig.add_subplot(111)
    canvas=FigureCanvasTkAgg(fig,master=analysis);canvas.get_tk_widget().pack(fill='both',expand=True,pady=8)
    def plot():
        if state['summary'] is None:return
        h=int(horizon.get());m=model.get();kind=chart.get();ax.clear()
        summ=state['summary'];pred=state['pred'];dm=state['dm'];rows=summ[summ.horizon==h]
        if kind=='Фактичний і прогнозований спред':
            data=pred[(pred.horizon==h)&(pred.model==m)].sort_values('date');x=pd.to_datetime(data.date)
            ax.plot(x,data.actual,label='Фактичний спред',lw=2);ax.plot(x,data.predicted,label=m,ls='--');ax.set_ylabel('Спред, грн');ax.legend()
        elif kind in ('Порівняння MAE','Порівняння RMSE','Точність напряму'):
            col={'Порівняння MAE':'MAE','Порівняння RMSE':'RMSE','Точність напряму':'direction_accuracy'}[kind]
            vals=rows[col].to_numpy()*(100 if col=='direction_accuracy' else 1)
            ax.barh(rows.model,vals);ax.invert_yaxis();ax.set_xlabel('%' if col=='direction_accuracy' else 'грн')
        elif kind=='Розподіл помилок':
            data=pred[(pred.horizon==h)&(pred.model==m)];ax.hist(data.actual-data.predicted,bins=min(15,max(5,len(data)//4)),edgecolor='black');ax.set_xlabel('Факт мінус прогноз, грн');ax.set_ylabel('Кількість')
        elif kind=='Помилки за датами':
            data=pred[(pred.horizon==h)&(pred.model==m)].sort_values('date');ax.plot(pd.to_datetime(data.date),data.actual-data.predicted,marker='.',lw=1);ax.axhline(0,color='gray',ls='--');ax.set_ylabel('Факт − прогноз, грн')
        elif kind=='Стабільність MAE за періодами':
            st=state['stability'];data=st[(st.horizon==h)&(st.model==m)].sort_values('period')
            ax.bar([f'{r.start_date}\n— {r.end_date}' for r in data.itertuples()],data.MAE);ax.set_ylabel('MAE, грн');ax.tick_params(axis='x',labelsize=8)
        else:
            data=dm[dm.horizon==h];ax.barh(data.model,data.p_value);ax.axvline(.05,color='red',ls='--',label='p = 0.05');ax.set_xlim(0,1);ax.set_xlabel('p-value відносно випадкового блукання');ax.invert_yaxis();ax.legend()
        ax.set_title(f'{kind} · горизонт {h}');ax.grid(alpha=.2,axis='y');fig.autofmt_xdate();fig.tight_layout();canvas.draw_idle()
    ttk.Button(controls,text='Показати',command=plot).pack(side='left',padx=8)
    for variable in (chart,horizon,model):variable.trace_add('write',lambda *_:plot())
    # Додаткові дослідження інтегровані у вкладку, без окремих вікон.
    extra=ttk.Frame(analysis);extra.pack(fill='x',pady=(5,3),before=canvas.get_tk_widget())
    extra_status=ttk.Label(extra,text='Абляція й режими: окреме позавибіркове дослідження Gradient Boosting.',wraplength=950)
    extra_status.pack(side='left',padx=5)
    extra_progress=ttk.Progressbar(analysis,mode='determinate',maximum=100)
    extra_progress.pack(fill='x',padx=5,pady=(0,5),before=canvas.get_tk_widget())
    extra_view=None
    extra_window={'window':None}
    extra_table=None
    extra_fig=None
    extra_canvas=None
    extra_results={'frame':None,'ax':None}
    def show_extra_chart():
        if extra_results['frame'] is None:return
        selected=int(extra_horizon.get())
        subset=extra_results['frame'];subset=subset[subset.horizon==selected]
        ax_extra=extra_results['ax'];ax_extra.clear()
        kind=extra_kind.get()
        if kind=='Абляція: зміна MAE':
            rows=subset[subset.study=='Абляція'].copy()
            baseline=rows.loc[rows.scenario=='Усі доступні ознаки','MAE']
            if len(baseline):
                rows=rows[rows.scenario!='Усі доступні ознаки']
                ax_extra.barh(rows.scenario,rows.MAE-float(baseline.iloc[0]))
                ax_extra.axvline(0,color='gray',linewidth=1)
                ax_extra.set_xlabel('Δ MAE (без ознаки − усі ознаки), грн; >0 означає погіршення')
        else:
            rows=subset[subset.study=='Режими']
            ax_extra.barh(rows.scenario,rows.MAE)
            ax_extra.set_xlabel('MAE, грн (менше — краще)')
        ax_extra.set_title(f'{kind} · горизонт {selected}')
        ax_extra.invert_yaxis();ax_extra.grid(alpha=.2,axis='x')
        extra_fig.tight_layout();extra_canvas.draw_idle()
    def show_extra_results(results):
        nonlocal extra_table,extra_fig,extra_canvas,extra_view
        extra_results['frame']=results
        previous=extra_window['window']
        if previous is not None and previous.winfo_exists():previous.destroy()
        window=tk.Toplevel(parent)
        window.title('Абляційний аналіз і порівняння режимів')
        window.geometry('1150x760')
        window.minsize(850,500)
        extra_window['window']=window
        extra_view=ttk.Frame(window,padding=10)
        extra_view.pack(fill='both',expand=True)
        bar=ttk.Frame(extra_view);bar.pack(fill='x')
        ttk.Label(bar,text='Додаткові результати:').pack(side='left')
        ttk.Combobox(bar,textvariable=extra_horizon,values=tuple(map(str,sorted(results.horizon.unique()))),width=5,state='readonly').pack(side='left',padx=5)
        ttk.Combobox(bar,textvariable=extra_kind,values=('Абляція: зміна MAE','Порівняння режимів'),width=27,state='readonly').pack(side='left',padx=5)
        ttk.Button(bar,text='Показати графік',command=show_extra_chart).pack(side='left')
        table_frame=ttk.Frame(extra_view);table_frame.pack(fill='both',expand=True,pady=5)
        cols=('study','scenario','h','mae','n')
        extra_table=ttk.Treeview(table_frame,columns=cols,show='headings',height=8)
        for col,title,width in zip(cols,('Дослідження','Сценарій','Горизонт','MAE (грн)','Прогнозів'),(100,380,85,100,90)):
            extra_table.heading(col,text=title);extra_table.column(col,width=width,anchor='center')
        extra_table.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(table_frame,orient='vertical',command=extra_table.yview)
        extra_table.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y')
        for r in results.itertuples(index=False):extra_table.insert('','end',values=(r.study,r.scenario,r.horizon,f'{r.MAE:.4f}',r.n_test))
        extra_fig=Figure(figsize=(9,3),dpi=90);extra_results['ax']=extra_fig.add_subplot(111)
        extra_canvas=FigureCanvasTkAgg(extra_fig,master=extra_view)
        extra_canvas.get_tk_widget().pack(fill='both',expand=True)
        extra_horizon.set(str(sorted(results.horizon.unique())[0]))
        show_extra_chart()
    extra_horizon=tk.StringVar(value='1');extra_kind=tk.StringVar(value='Абляція: зміна MAE')
    def extra_experiment():
        if state['summary'] is None:
            extra_status.config(text='Спочатку проведіть основний експеримент.');return
        chosen=tuple(h for h,v in horizons.items() if v.get())
        if not chosen:
            extra_status.config(text='Виберіть принаймні один горизонт у вкладці «1. Експеримент».');return
        extra_progress.configure(value=0)
        extra_button.config(state='disabled');extra_status.config(text='Запущено додаткове дослідження. Зачекайте, обчислення можуть тривати кілька хвилин.')
        def worker():
            try:
                frames=[]
                for h_index,h in enumerate(chosen):
                    def on_progress(number,total,name,h=h,h_index=h_index):
                        percent=100*(h_index+(number-1)/total)/len(chosen)
                        parent.after(0,lambda p=percent,h=h,n=number,t=total,name=name: (extra_progress.configure(value=p),extra_status.config(text=f'Горизонт {h}: сценарій {n}/{t} — {name}. Виконується навчання...')))
                    frames.append(ml_comparison.additional_studies(start.get(),end.get(),h,tests=int(count.get()),progress=on_progress))
                results=pd.concat(frames,ignore_index=True)
                DATA.mkdir(exist_ok=True)
                results.to_csv(DATA/'ml_additional_studies.csv',index=False,encoding='utf-8-sig')
                def done():
                    extra_button.config(state='normal')
                    extra_progress.configure(value=100)
                    extra_status.config(text=f'Готово: {len(results)} сценаріїв на {len(chosen)} горизонтах. Результати попередні.')
                    show_extra_results(results)
                    with (DATA/'ml_experiment_report.txt').open('a',encoding='utf-8') as f:
                        f.write('\n\nДОДАТКОВІ ДОСЛІДЖЕННЯ\n')
                        for h,part in results.groupby('horizon'):
                            f.write(f'Горизонт {h}:\n')
                            for r in part.itertuples(index=False):f.write(f'  {r.study} | {r.scenario}: MAE={r.MAE:.4f}, n={r.n_test}\n')
                parent.after(0,done)
            except Exception as exc:
                error=str(exc)
                parent.after(0,lambda:(extra_button.config(state='normal'),extra_status.config(text='Помилка: '+error),messagebox.showerror('Помилка додаткового дослідження',error,parent=parent.winfo_toplevel())))
        threading.Thread(target=worker,daemon=True).start()
    extra_button=ttk.Button(extra,text='Дослідити всі горизонти',command=extra_experiment)
    extra_button.pack(side='right',padx=8)
    extra_horizon.trace_add('write',lambda *_:show_extra_chart())
    extra_kind.trace_add('write',lambda *_:show_extra_chart())
    ttk.Label(export,text='Тест Дібольда–Маріано: порівняння з випадковим блуканням',style='Section.TLabel').pack(anchor='w')
    dm_tree=make_table(export,('h','model','from','to','stat','p','n','sig'),('Горизонт','Модель','Від','До','DM статистика','p-value','Прогнозів','p < 0,05'),(75,165,105,105,115,95,85,85),height=9)
    ttk.Label(export,text='Аудит доступності показників та дат публікації',style='Section.TLabel').pack(anchor='w',pady=(10,4))
    audit_status=ttk.Label(export,text='Після експерименту перевірте кількість фактичних дат публікації. Дати без джерельного підтвердження не вважаються перевіреними.',wraplength=950)
    audit_status.pack(anchor='w')
    def show_audit():
        try:
            from ml_forecasting import publication_audit
            audit=publication_audit()
            audit.to_csv(DATA/'ml_publication_audit.csv',index=False,encoding='utf-8-sig')
            window=tk.Toplevel(parent);window.title('Аудит дат доступності показників');window.geometry('1100x440')
            table=ttk.Treeview(window,columns=('source','rows','first','last','verified','missing','status'),show='headings')
            for col,label,width in zip(('source','rows','first','last','verified','missing','status'),('Показник','Рядків','Перша дата','Остання дата','Дат у CSV','Без дат','Статус'),(160,70,110,110,90,90,410)):
                table.heading(col,text=label);table.column(col,width=width,anchor='center')
            for r in audit.itertuples(index=False):table.insert('','end',values=(r.source,r.rows,r.first_date,r.last_date,r.verified_dates,r.missing_dates,r.status))
            table.pack(fill='both',expand=True,padx=10,pady=10)
            ttk.Label(window,text='Важливо: дата у CSV не підтверджує її достовірність без посилання на офіційний архів публікацій.',wraplength=1050).pack(padx=10,pady=5)
        except Exception as exc:messagebox.showerror('Аудит',str(exc))
    ttk.Button(export,text='Перевірити дати публікації (аудит)',command=show_audit).pack(anchor='w',pady=4)
    def show_prediction_dates():
        if state['pred'] is None:messagebox.showinfo('Прогнози','Спочатку виконайте експеримент.');return
        win=tk.Toplevel(parent);win.title('Тестові прогнози: дати та помилки');win.geometry('1220x580')
        filters=ttk.Frame(win);filters.pack(fill='x',padx=8,pady=8)
        hh=tk.StringVar(value=str(sorted(state['pred'].horizon.unique())[0]));mm=tk.StringVar(value='Gradient Boosting')
        ttk.Label(filters,text='Горизонт:').pack(side='left')
        ttk.Combobox(filters,textvariable=hh,values=[str(v) for v in sorted(state['pred'].horizon.unique())],state='readonly',width=6).pack(side='left',padx=6)
        ttk.Label(filters,text='Модель:').pack(side='left')
        ttk.Combobox(filters,textvariable=mm,values=ml_comparison.MODELS,state='readonly',width=25).pack(side='left',padx=6)
        columns=('origin','target','training','actual','predicted','error')
        table=ttk.Treeview(win,columns=columns,show='headings')
        for col,label,width in zip(columns,('Дата прогнозу','Цільова дата','Остання навчальна ціль','Факт, грн','Прогноз, грн','Помилка, грн'),(145,145,200,135,135,135)):
            table.heading(col,text=label);table.column(col,width=width,anchor='center')
        scroll=ttk.Scrollbar(win,orient='vertical',command=table.yview);table.configure(yscrollcommand=scroll.set)
        table.pack(side='left',fill='both',expand=True,padx=(8,0),pady=8);scroll.pack(side='right',fill='y',pady=8)
        def refresh(*_):
            table.delete(*table.get_children())
            subset=state['pred'][(state['pred'].horizon==int(hh.get()))&(state['pred'].model==mm.get())].sort_values('date')
            for r in subset.itertuples(index=False):table.insert('','end',values=(r.origin_date,r.date,r.training_last_target_date,f'{r.actual:.4f}',f'{r.predicted:.4f}',f'{r.error:.4f}'))
        hh.trace_add('write',refresh);mm.trace_add('write',refresh);refresh()
    ttk.Button(export,text='Переглянути всі тестові дати та помилки',command=show_prediction_dates).pack(anchor='w',pady=4)
    ttk.Label(export,text='Детальні дати також зберігаються у data/ml_comparison_predictions.csv.',wraplength=950).pack(anchor='w',pady=3)
    source_export_tree=make_source_panel(export,'Охоплення восьми джерел для звіту та експорту')
    ttk.Button(export,text='Оновити відомості про джерела з CSV',command=refresh_source_coverage).pack(anchor='w',pady=4)
    ttk.Label(export,text='«Перша/остання дата» — дати спостережень; «Дат публікації» — лише явно вказані у файлі. Відсутні дати не підміняються підтвердженими.',wraplength=1050).pack(anchor='w')

    ttk.Label(export,text='Автоматичний підсумок та застереження',style='Section.TLabel').pack(anchor='w',pady=(10,4))
    report=tk.Text(export,height=10,wrap='word');report.pack(fill='both',expand=True)
    report.insert('1.0','Після завершення експерименту тут з’являться висновки та обмеження.');report.config(state='disabled')
    def report_text(summary,dm,warnings,stability=None,audit=None):
        lines=['ПІДСУМКИ ПОРІВНЯЛЬНОГО ЕКСПЕРИМЕНТУ','']
        for h,part in summary.groupby('horizon'):
            best=part.loc[part.MAE.idxmin()];direction=part.loc[part.direction_accuracy.idxmax()]
            lines.append(f'Тестові дати: {part.first_test_date.iloc[0]} — {part.last_test_date.iloc[0]}')
            lines.append(f'Горизонт {h}: найменша MAE — {best["model"]} ({best["MAE"]:.4f} грн), RMSE {best["RMSE"]:.4f} грн; {int(best["n_test"])} тестових прогнозів.')
            lines.append(f'Найвища точність напряму — {direction["model"]} ({direction["direction_accuracy"]:.1%}).')
            significant=dm[(dm.horizon==h)&(dm.p_value<.05)]
            lines.append('DM (p<0,05) проти випадкового блукання: '+(', '.join(significant.model) if len(significant) else 'значущих відмінностей не виявлено або тест не визначений')+'.')
            lines.append('')
        if stability is not None:
            lines.append('СТАБІЛЬНІСТЬ НА ТРЬОХ ХРОНОЛОГІЧНИХ ЧАСТИНАХ ТЕСТУ:')
            for (hh,mm),part in stability.groupby(['horizon','model']):
                lines.append(f'Горизонт {hh}, {mm}: '+', '.join(f'{r.start_date}–{r.end_date}: MAE {r.MAE:.4f}' for r in part.itertuples(index=False)))
        if audit is not None:
            lines.append('АУДИТ ДАТ ПУБЛІКАЦІЇ:')
            for r in audit.itertuples(index=False):lines.append(f'{r.source}: дат у CSV {r.verified_dates}/{r.rows}; {r.status}')
        lines.extend(['ОБМЕЖЕННЯ:',*('- '+w for w in warnings),'','Результати є попередніми до перевірки дат доступності показників, налаштування RNN, реальних дат публікації та стійкості висновків.'])
        return '\n'.join(lines)
    def export_all():
        if state['summary'] is None:messagebox.showinfo('Експорт','Спочатку запустіть експеримент.');return
        from zipfile import ZipFile,ZIP_DEFLATED
        target=filedialog.asksaveasfilename(defaultextension='.zip',filetypes=[('ZIP','*.zip')],initialfile='UAH_Experiment_Results.zip')
        if not target:return
        old_chart,old_horizon,old_model=chart.get(),horizon.get(),model.get()
        try:
            with ZipFile(target,'w',ZIP_DEFLATED) as z:
                for name in ('ml_comparison_summary.csv','ml_comparison_predictions.csv','ml_diebold_mariano.csv','ml_limitations.txt','ml_experiment_report.txt','ml_additional_studies.csv','ml_stability_by_period.csv','ml_publication_audit.csv'):
                    file=DATA/name
                    if file.exists():z.write(file,name)
                # Export exact source CSV snapshots used to construct model features.
                from ml_forecasting import FILES
                for filename in sorted(set(FILES.values()) | {'spread_usd_uah.csv'}):
                    file=DATA/filename
                    if file.exists():z.write(file,'source_data/'+filename)
                for h in sorted(state['summary'].horizon.unique()):
                    horizon.set(str(h))
                    for label,filename in [('Порівняння MAE','mae'),('Порівняння RMSE','rmse'),('Точність напряму','direction'),('Дібольд–Маріано: p-value','dm'),('Фактичний і прогнозований спред','forecast'),('Розподіл помилок','errors'),('Помилки за датами','errors_by_date'),('Стабільність MAE за періодами','stability')]:
                        chart.set(label);plot()
                        import io
                        buffer=io.BytesIO();fig.savefig(buffer,format='png',dpi=150,bbox_inches='tight');z.writestr(f'charts/h{h}_{filename}.png',buffer.getvalue())
            messagebox.showinfo('Експорт',f'Результати збережено:\n{target}')
        except Exception as exc:messagebox.showerror('Експорт',str(exc))
        finally:
            chart.set(old_chart);horizon.set(old_horizon);model.set(old_model);plot()
    ttk.Button(export,text='Зберегти всі результати (ZIP, CSV, PNG, TXT)',command=export_all).pack(anchor='w',pady=8)
    def run_experiment():
        try:
            a=date.fromisoformat(start.get());b=date.fromisoformat(end.get())
            if a>=b:raise ValueError('Некоректний період')
            chosen=tuple(h for h,v in horizons.items() if v.get())
            if not chosen:raise ValueError('Оберіть горизонт')
            tests=int(count.get());button.config(state='disabled');progressbar.start(12);status.config(text='Обчислення...')
            def worker():
                try:
                    def progress(msg):
                        try:parent.after(0,lambda t=msg:status.config(text=t) if parent.winfo_exists() else None)
                        except RuntimeError:pass
                    summary,pred,dm,warnings=ml_comparison.compare(str(a),str(b),chosen,tests=tests,progress=progress)
                    DATA.mkdir(exist_ok=True)
                    stability=ml_comparison.stability_report(pred)
                    from ml_forecasting import publication_audit
                    audit=publication_audit()
                    stability.to_csv(DATA/'ml_stability_by_period.csv',index=False,encoding='utf-8-sig')
                    audit.to_csv(DATA/'ml_publication_audit.csv',index=False,encoding='utf-8-sig')
                    summary.to_csv(DATA/'ml_comparison_summary.csv',index=False,encoding='utf-8-sig');pred.to_csv(DATA/'ml_comparison_predictions.csv',index=False,encoding='utf-8-sig');dm.to_csv(DATA/'ml_diebold_mariano.csv',index=False,encoding='utf-8-sig')
                    (DATA/'ml_limitations.txt').write_text('\n'.join(warnings),encoding='utf-8')
                    result=report_text(summary,dm,warnings,stability,audit);(DATA/'ml_experiment_report.txt').write_text(result,encoding='utf-8')
                    def done():
                        if not parent.winfo_exists():return
                        state.update(summary=summary,pred=pred,dm=dm,warnings=warnings,stability=stability)
                        refresh_source_coverage()
                        for t in (summary_tree,dm_tree):t.delete(*t.get_children())
                        for r in summary.itertuples(index=False):summary_tree.insert('','end',values=(r.horizon,r.model,f'{r.MAE:.4f}',f'{r.RMSE:.4f}',f'{r.direction_accuracy:.1%}',r.n_test))
                        for r in dm.itertuples(index=False):dm_tree.insert('','end',values=(r.horizon,r.model,r.first_test_date,r.last_test_date,f'{r.DM_stat:.3f}' if pd.notna(r.DM_stat) else '—',f'{r.p_value:.4f}' if pd.notna(r.p_value) else '—',r.n_test,'Так' if pd.notna(r.p_value) and r.p_value<.05 else 'Ні'))
                        report.config(state='normal');report.delete('1.0','end');report.insert('1.0',result);report.config(state='disabled')
                        progressbar.stop();button.config(state='normal');status.config(text=f'Готово: {len(summary)} порівнянь. Результати збережені в data.')
                        horizon.set(str(chosen[0]));plot();tabs.select(compare_page)
                    parent.after(0,done)
                except Exception as exc:
                    err=str(exc)
                    parent.after(0,lambda:(progressbar.stop(),button.config(state='normal'),status.config(text='Помилка: '+err)) if parent.winfo_exists() else None)
            threading.Thread(target=worker,daemon=True).start()
        except Exception as exc:status.config(text='Помилка: '+str(exc))
    refresh_source_coverage()
    button=ttk.Button(setup,text='Провести порівняльний експеримент',command=run_experiment)
    button.pack(anchor='w',pady=10)
 def run_online(self):
    try:
        a=date.fromisoformat(self.start.get());b=date.fromisoformat(self.end.get())
        if a>b:raise ValueError('Початкова дата пізніше кінцевої')
    except Exception as e:messagebox.showerror('Дати',str(e));return
    selected_online=[item for item in ONLINE if self.selected[item[1]].get()]
    selected_csv=[item for item in IMPORTS if self.selected[item[1]].get()]
    self.refresh_csv_status()
    for label,filename,required in selected_csv:
        try:validate_csv(DATA/filename,required)
        except Exception as e:
            messagebox.showerror('CSV',f'{label}: {e}');return
    if not selected_online and not selected_csv:
        self.elapsed.config(text='Оберіть показник галочкою');return
    self.btn_online.config(state='disabled');self.progress.start(12)
    self.elapsed.config(text='Виконується...')
    self.log.insert('end',f'\nОбрано онлайн: {len(selected_online)}; CSV: {len(selected_csv)}.\n');self.log.see('end')
    threading.Thread(target=self.worker,args=(str(a),str(b),selected_online),daemon=True).start()
 def worker(self,start,end,selected_online):
    for name,filename,fn in selected_online:
        self.events.put(('status',name,'Завантаження...'))
        self.events.put(('log',f'ПОЧАТОК: {name}\n'))
        try:
            if filename == 'interbank_usd_uah.csv':
                result=download_minfin(start,end,DATA/filename,progress=lambda msg:self.events.put(('log',msg+'\n')))
            else:result=fn(start,end)
            self.events.put(('status',name,f'OK · {result} записів'))
            self.events.put(('log',f'УСПІШНО: {name} — {result} записів ({filename})\n'))
        except Exception as e:
            self.events.put(('status',name,'ПОМИЛКА — журнал'))
            self.events.put(('log',f'ПОМИЛКА {name}: {type(e).__name__}: {e}\n'))
    self.events.put(('done',))
 def build_all(self):
    try:
        result=import_database()
        self.log.insert('end','\nІМПОРТ У SQLITE ЗАВЕРШЕНО\n')
        for x in result['indicators']:self.log.insert('end',f"{x['indicator']}: {x['rows']} | {x['first_date']} — {x['last_date']}\n")
        self.log.insert('end',f"Спред USD/UAH: {result['spread_rows']} спільних дат. Збережено в CSV та SQLite.\n")
        self.elapsed.config(text=f"Готово · спред: {result['spread_rows']} дат")
        self.log.see('end')
        # No success popup: results can be inspected through the Data button.
    except Exception as e:
        self.log.insert('end',f'ПОМИЛКА: {e}\n');self.log.see('end')
        self.elapsed.config(text='Помилка — див. журнал')
        messagebox.showerror('Помилка',str(e))
 def open_data(self):
    if sys.platform.startswith('win'):os.startfile(str(DATA))
    else:subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',str(DATA)])
 def poll(self):
    while True:
        try:e=self.events.get_nowait()
        except queue.Empty:break
        if e[0]=='status':self.status[e[1]].config(text=e[2])
        elif e[0]=='log':self.log.insert('end',e[1]);self.log.see('end')
        elif e[0]=='done':
            self.btn_online.config(state='normal');self.progress.stop();self.elapsed.config(text='Завантаження завершено')
            self.refresh_csv_status()
            if all((DATA/f).exists() for _,f,_ in ALL_FILES):self.build_all()
            else:self.log.insert('end','Для повного оновлення SQLite потрібні всі 8 файлів у папці data.\n')
    self.root.after(150,self.poll)

if __name__=='__main__':
 root=tk.Tk();App(root);root.mainloop()
