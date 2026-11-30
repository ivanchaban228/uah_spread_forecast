"""UAH Spread Forecast 0.9.3: real data only; incomplete datasets explicitly flagged."""
from datetime import date,timedelta
import time
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import numpy as np
from data_sources import nbu_history,request_json,ecb_eurusd,nbu_policy_rate
from storage import save,load,checked,mark_checked,all_sources,load_history,publication_coverage,DB
from remote_sources import read_verified_csv,validate_releases
from features import build_features, feature_quality
from research_analysis import ablation, structural_breaks, walkforward_ablation, regime_strategy_comparison, block_bootstrap_pettitt
from forecasting import evaluate, evaluate_walk_forward
from dm_test import compare_forecasts
from recurrent import recurrent_predictions
from calendar_audit import audit_observation_calendar, audit_publications
from macro_integration import attach_macro_to_features, publication_gated_features
from release_audit import release_readiness
from nbu_statistics import load_verified_mapping
from nbu_live import fetch_indicator
from interbank_minfin import fetch_interbank
import json

st.set_page_config(page_title='UAH Spread Forecast',page_icon='📈',layout='wide',menu_items={'About':'UAH Spread Forecast — прогнозування валютного спреду'})
st.markdown('''<style>
#MainMenu {visibility: hidden !important;}
[data-testid="stToolbar"] {display: none !important;}
[data-testid="stDeployButton"] {display: none !important;}
</style>''', unsafe_allow_html=True)
st.title('📈 UAH Spread Forecast')
st.caption('Система аналізу та прогнозування валютного спреду')
CURRENCIES=['USD','EUR','PLN','GBP','CZK']
SOURCES={
 'official':'Офіційний курс НБУ (API)',
 'cash_sell':'Готівковий курс продажу ПриватБанку (API)',
 'cash_buy':'Готівковий курс купівлі ПриватБанку (API)',
 'interbank':'Міжбанківський курс USD/UAH (котирування Мінфін, mid)',
 'interventions':'Інтервенції НБУ (НБУ / CSV)',
 'policy_rate':'Облікова ставка НБУ (офіційний архів / CSV)',
 'reserves':'Міжнародні резерви (НБУ / CSV)',
 'cpi':'Індекс споживчих цін (НБУ / CSV)',
 'eurusd':'Крос-курс EUR/USD (CSV)',
}

with st.sidebar:
    st.header('Параметри дослідження')
    currency=st.selectbox('Валютна пара',[f'{x}/UAH' for x in CURRENCIES]).split('/')[0]
    start=st.date_input('Початок періоду',date(2026,9,1))
    end=st.date_input('Кінець періоду',date(2026,9,30),max_value=date.today())
    if start>end: st.error('Початок має бути раніше кінця.')
    st.caption('Для архіву ПриватБанку потрібен один запит на дату. Великі діапазони можуть завантажуватися довго.')
    mode=st.radio('Режим API',['Тільки відсутні дати (кеш)','Оновити всі дати'],index=0)
    fetch_nbu=st.checkbox('НБУ: офіційний курс',True)
    fetch_cash=st.checkbox('ПриватБанк: готівкові курси',True)
    fetch_ecb=st.checkbox('ЄЦБ: EUR/USD (щоденні котирування)',False)
    fetch_policy=st.checkbox('НБУ: облікова ставка (архів НБУ, офлайн-знімок)',False)
    ecb_refresh=st.checkbox('Оновити раніше завантажені EUR/USD',False)
    cash_download_mode='Порціями (ручний контроль)'
    with st.expander('Додаткові налаштування завантаження'):
        daily_limit=st.number_input('Максимум запитів до ПриватБанку за один запуск',min_value=1,max_value=2000,value=120,step=30)
    fetch=st.button('⬇ Завантажити API-дані',type='primary',use_container_width=True,disabled=start>end)
    st.caption('Під час завантаження дані додаються до бази, навіть якщо частина запитів завершується помилкою.')

# PrivatBank historical endpoint is one request per calendar date. Cache successes and confirmed absences.
def fetch_privat(currency,start,end,refresh,limit,progress):
    dates=[start+timedelta(days=i) for i in range((end-start).days+1)]
    stored=set(load('cash_sell',currency,start,end)['date'].dt.strftime('%Y-%m-%d'))
    previously_checked=checked('cash_sell',currency,start,end)
    pending=[d for d in dates if refresh or (d.isoformat() not in stored and d.isoformat() not in previously_checked)]
    batch=pending[:limit]
    errors=[]; unavailable=[]; successful=0
    for i,d in enumerate(batch):
        try:
            payload=request_json('https://api.privatbank.ua/p24api/exchange_rates',{'json':'','date':d.strftime('%d.%m.%Y')})
            entries=payload.get('exchangeRate',[]) if isinstance(payload,dict) else []
            item=next((x for x in entries if x.get('currency','').upper()==currency),None)
            if item is None or item.get('saleRate') is None or item.get('purchaseRate') is None:
                unavailable.append(d.isoformat())
            else:
                sell=float(item['saleRate']);buy=float(item['purchaseRate'])
                save('cash_sell',currency,pd.DataFrame([{'date':d,'value':sell}]))
                save('cash_buy',currency,pd.DataFrame([{'date':d,'value':buy}]))
                successful+=1
        except Exception as exc:
            errors.append(f'{d}: {exc}')
        progress.progress((i+1)/len(batch),text=f'ПриватБанк: {i+1}/{len(batch)} запитів')
        time.sleep(0.1)
    if unavailable: mark_checked('cash_sell',currency,unavailable)
    return successful,len(pending)-len(batch),unavailable,errors

if fetch:
    issues=[]
    if fetch_nbu:
        with st.spinner('НБУ: отримання історичних курсів...'):
            try:
                nbu=nbu_history(currency,start,end)
                n=save('official',currency,nbu.rename(columns={'official':'value'}))
                st.success(f'НБУ: збережено {n} спостережень у SQLite.')
            except Exception as exc: issues.append(f'НБУ: {exc}')
    if fetch_ecb:
        try:
            cached=load('eurusd','EURUSD',start,end)
            if not ecb_refresh and not cached.empty:
                st.info('ЄЦБ: історія вже є в SQLite. Для повного оновлення постав галочку оновлення EUR/USD.')
            else:
                with st.spinner('ЄЦБ: отримання EUR/USD...'):
                    ecb=ecb_eurusd(start,end)
                    st.success(f'ЄЦБ: збережено {save("eurusd","EURUSD",ecb)} фактичних котирувань. Дата публікації не підтверджена, для backtesting ці значення ще не використовувати.')
        except Exception as exc: issues.append(f'ЄЦБ: {exc}')
    if fetch_policy:
        try:
            with st.spinner('НБУ: отримання історії облікової ставки...'):
                rate_data=nbu_policy_rate(start,end)
                if rate_data.empty:
                    st.warning('НБУ: у вбудованому історичному знімку немає дат рішень за вибраний період. Це не означає нульову ставку.')
                else:
                    st.success(f'НБУ: збережено {save("policy_rate","UAH",rate_data)} історичних значень облікової ставки з офіційного архіву (локальний знімок). Це не онлайн-API; дати публікації не підтверджені.')
        except Exception as exc: issues.append(f'Облікова ставка НБУ: {exc}')
    if fetch_cash:
        bar=st.progress(0)
        with st.spinner('ПриватБанк: завантаження та збереження даних у SQLite...'):
            ok,left,unavailable,errors=fetch_privat(currency,start,end,mode=='Оновити всі дати',int(daily_limit),bar)
        bar.empty()
        st.success(f'ПриватБанк ({currency}/UAH): додано/оновлено {ok} дат; залишилося необроблених запитів: {left}.')
        if left==0:
            st.info('Обраний діапазон опрацьовано. Дати, для яких API не повернув повних котирувань, залишилися позначеними як недоступні; вони не заповнюються штучно.')
        elif cash_download_mode=='Усі відсутні дати за один запуск':
            st.warning('Досягнуто ліміту безпеки. Для продовження натисни кнопку ще раз у режимі кешу.')
        if unavailable: st.warning(f'Немає повних готівкових котирувань: {len(unavailable)} дат.')
        if errors: issues+=errors
    if issues:
        st.error(f'Помилки запитів: {len(issues)}. Дані за невдалими запитами не вигадуються.')
        with st.expander('Деталі помилок'): st.code('\n'.join(issues[:100]))

st.divider()
tabs=st.tabs(['📊 Курси і спред','🗃 Імпорт інших показників','🔗 Консолідація','🧪 Якість даних','📁 SQLite та експорт','🧠 Ознаки ML','🔮 Прогнозування (експеримент)','🗓 Календар і публікації','📐 Абляція та структурні зміни','📋 Фінальна дослідницька панель'])

def gap_safe_plot(fig, df, column, label, max_gap_days=4, markers=False):
    """Break a Plotly line across missing calendar spans; never interpolate."""
    if df.empty: return
    frame=df[['date',column]].sort_values('date').copy()
    frame['gap']=frame['date'].diff().dt.days.gt(max_gap_days)
    frame['segment']=frame['gap'].cumsum()
    for j,(_,seg) in enumerate(frame.groupby('segment')):
        fig.add_scatter(x=seg['date'],y=seg[column],name=label,legendgroup=label,showlegend=(j==0),mode='lines+markers' if markers else 'lines',connectgaps=False)

def get(source,cc=currency):
    return load(source,cc,start,end)

def series(source,cc=currency):
    df=get(source,cc)
    if df.empty:return pd.DataFrame(columns=['date',source])
    return df[['date','value']].rename(columns={'value':source})

with tabs[0]:
    off=series('official'); sell=series('cash_sell');buy=series('cash_buy')
    merged=off.merge(sell,on='date',how='inner')
    if not merged.empty:
        merged['spread']=merged['cash_sell']-merged['official']
        merged['spread_pct']=merged['spread']/merged['official']*100
    a,b,c=st.columns(3)
    a.metric('Днів із курсом НБУ',len(off));b.metric('Днів із готівковим курсом',len(sell));c.metric('Днів зі спредом',len(merged))
    fig=go.Figure()
    for df,col,name in [(off,'official','НБУ'),(sell,'cash_sell','ПриватБанк продаж'),(buy,'cash_buy','ПриватБанк купівля')]:
        gap_safe_plot(fig,df,col,name)
    fig.update_layout(xaxis_title='Дата',yaxis_title='грн / одиницю валюти')
    st.plotly_chart(fig,use_container_width=True)
    if merged.empty: st.info('Для спреду потрібні обидва курси на однакові дати.')
    else:
        fig2=go.Figure();gap_safe_plot(fig2,merged,'spread','Спред',markers=True)
        fig2.update_layout(xaxis_title='Дата',yaxis_title='Спред, грн')
        st.plotly_chart(fig2,use_container_width=True)
        st.metric('Останній спред',f'{merged.spread.iloc[-1]:.4f} грн')
        st.caption('Лінії розриваються за прогалин понад 4 календарні дні. Значення не інтерполюються.')
        st.dataframe(merged,use_container_width=True)
        st.download_button('Завантажити спред CSV',merged.to_csv(index=False).encode('utf-8-sig'),f'{currency}_spread.csv','text/csv')
    st.caption('Цільова змінна = курс продажу ПриватБанку − офіційний курс НБУ; це спред конкретного банку, не середньоринковий.')

with tabs[1]:
    st.subheader('Завантаження показників за вибраний період')
    st.caption('Для всіх джерел зберігаються лише отримані фактичні значення. Існуюча база не очищається.')
    st.caption(f'Період із бічної панелі: {start:%d.%m.%Y} — {end:%d.%m.%Y}. Кожне джерело оновлюється окремо; наявні дані SQLite зберігаються.')
    st.info('EUR/USD завантажується з ЄЦБ; облікова ставка — з архіву НБУ. Для інтервенцій, резервів та ІСЦ передбачено прямі запити до API НБУ; для міжбанківського курсу потрібен підтверджений безкоштовний ряд.')
    st.markdown('**Завантажити всі підключені додаткові показники**')
    st.caption('Одна кнопка для EUR/USD (ЄЦБ) та облікової ставки (локальний архів). Наявні записи SQLite не видаляються; невідомі дати публікації не заповнюються.')
    if st.button('Завантажити доступні показники', key='load_all_direct', disabled=start>end):
        for _code, _ccy, _label, _loader in (
            ('eurusd', 'EURUSD', 'ЄЦБ · EUR/USD', ecb_eurusd),
            ('policy_rate', 'UAH', 'НБУ · облікова ставка', nbu_policy_rate),
        ):
            try:
                with st.spinner('Завантаження: ' + _label):
                    _frame = _loader(start, end)
                    _count = save(_code, _ccy, _frame)
                if _count:
                    st.success(f'{_label}: збережено/оновлено {_count} записів.')
                else:
                    st.info(f'{_label}: за вибраний період нових значень не отримано.')
            except Exception as _exc:
                st.error(f'{_label}: {_exc}')
        st.warning('Історичні дати публікації цих двох джерел не підтверджені. Дані не можна автоматично вважати point-in-time доступними.')
    st.divider()
    st.subheader('Статистичні показники НБУ')

    st.caption('Міжбанк USD/UAH — публічний архів котирувань Мінфіну (mid купівлі/продажу). Інші показники — API НБУ.')
    for _code, _label, _ccy in (
        ('interbank', 'Міжбанківський курс', currency),
        ('interventions', 'Валютні інтервенції НБУ (місячне сальдо)', 'USD'),
        ('reserves', 'Міжнародні резерви', 'USD'),
        ('cpi', 'Індекс споживчих цін', 'UAH'),
    ):
        with st.expander('⬇ ' + _label):
            _mode = 'Вручну кнопкою'
            _fp = (str(start), str(end))
            _run = st.button('Завантажити ' + _label, key='stat_load_'+_code)
            _auto = _mode.startswith('Автоматично') and st.session_state.get('stat_done_'+_code) != _fp
            if (_run or _auto) and start <= end:
                try:
                    with st.spinner('Отримання: ' + _label):
                        _frame = fetch_interbank(start, end) if _code == 'interbank' and currency == 'USD' else fetch_indicator(_code, start, end)
                        _n = save(_code, _ccy, _frame, publication_col='published_at')
                    st.session_state['stat_done_'+_code] = _fp
                    st.success(f'{_label}: збережено {_n} значень. Одиниці: {_frame.attrs.get("unit", "невідомі")}')
                    if _code == 'cpi':
                        st.caption('Покриття ІСЦ: ' + _frame.attrs.get('coverage', 'невідоме'))
                        if _frame.attrs.get('missing_months', 0):
                            st.warning('ІСЦ: історичний ряд неповний. Відсутні місяці: ' + str(_frame.attrs['missing_months']))
                    st.warning('Дати публікації не підтверджені; не використовуйте як point-in-time без перевірки.')
                    if _code == 'interbank':
                        st.caption('Джерело: архів Мінфіну, котирування купівлі/продажу USD/UAH на закритті; значення = (bid+ask)/2, НЕ курс НБУ і НЕ середньозважений курс угод.')
                        if _frame.attrs.get('missing_days'):
                            st.warning(f'Міжбанк: НЕПОВНЕ покриття — немає котирувань за {_frame.attrs["missing_days"]} робочих днів (свята, обмеження або недоступні сторінки).')
                except Exception as _exc:
                    st.error(f'{_label}: {_exc}. Дані не змінено.')
    st.divider()
    direct_sources = {'eurusd': ('ЄЦБ · EUR/USD', 'EURUSD'), 'policy_rate': ('НБУ · облікова ставка (локальний архів)', 'UAH')}
    for code, (label, code_currency) in direct_sources.items():
        with st.expander('⬇ ' + label):
            update_mode = 'Вручну кнопкою'
            refresh = st.checkbox('Повторно отримати значення за вибраний період', value=False, key=f'direct_refresh_{code}')
            existing = load(code, code_currency, start, end)
            st.caption(f'У базі за цей період: {len(existing)} записів. Дати публікації цим адаптером не підтверджуються.')
            trigger = st.button('Завантажити ' + label, key=f'direct_load_{code}', disabled=start>end)
            session_key = f'direct_done_{code}'
            fingerprint = (str(start), str(end), bool(refresh))
            auto = update_mode.startswith('Автоматично') and st.session_state.get(session_key) != fingerprint
            if (trigger or auto) and start <= end:
                try:
                    with st.spinner('Отримання фактичних значень: ' + label):
                        if code == 'eurusd':
                            # Request the full selected window: cached coverage may be partial.
                            frame = ecb_eurusd(start, end)
                        else:
                            frame = nbu_policy_rate(start, end)
                        n = save(code, code_currency, frame)
                    st.session_state[session_key] = fingerprint
                    if n:
                        st.success(f'{label}: збережено/оновлено {n} фактичних записів.')
                    else:
                        st.warning('Джерело не повернуло значень за цей період. Нульові значення не створювалися.')
                    if code == 'policy_rate':
                        st.warning('Облікова ставка: це вбудований історичний знімок, НЕ живий API. Він містить лише дати змін ставки, а не щоденні значення.')
                    else:
                        st.warning('EUR/USD: API ЄЦБ не надає в цьому адаптері підтвердженого часу публікації. Не трактуй дату спостереження як дату доступності.')
                except Exception as exc:
                    st.error(f'Не вдалося завантажити {label}: {exc}')
    st.divider()
    st.divider()
    st.subheader('Імпорт реальних економічних показників')
    st.info('Облікова ставка — локальний знімок архіву НБУ, EUR/USD — API ЄЦБ. Інтервенції, резерви, ІСЦ та міжбанк імпортуються з перевірених CSV із датою доступності; вигаданих значень немає.')
    source=st.selectbox('Показник',list(SOURCES.keys())[3:],format_func=lambda x:SOURCES[x])
    st.caption('CSV: date,value,published_at. date — дата показника/набрання чинності; published_at — підтверджена дата доступності. Одиниці виміру слід фіксувати в описі джерела.')
    if source=='policy_rate':
        st.warning('Для облікової ставки імпортуй підтверджені дати публікації рішень НБУ. Рядки без published_at з локального архіву залишаються лише довідковими.')
    elif source in ('interventions','reserves','cpi'):
        st.info('Цей показник має власну частоту й затримку публікації. Не став published_at рівним date без документального підтвердження.')
    with st.expander('Додатковий імпорт CSV (за потреби)', expanded=False):
        st.download_button('Шаблон CSV (лише заголовки)', 'date,value,published_at\n'.encode('utf-8'), f'{source}_template.csv', 'text/csv', key=f'template_{source}')
        upload=st.file_uploader('CSV з реального джерела',type=['csv'],key=source)
        ccy='EURUSD' if source=='eurusd' else 'USD' if source in ['interventions','reserves'] else 'UAH' if source in ['policy_rate','cpi'] else currency
        if upload:
            try:
                data=pd.read_csv(upload,sep=None,engine='python')
                st.dataframe(data.head(10),use_container_width=True)
                required={'date','value','published_at'}
                if not required.issubset(data.columns): st.error('Потрібні колонки date, value, published_at. Дату публікації не можна вгадувати.')
                elif data['date'].isna().any() or pd.to_datetime(data['date'],errors='coerce').isna().any(): st.error('Некоректні дати спостереження.')
                elif pd.to_numeric(data['value'],errors='coerce').isna().any(): st.error('Некоректні числові значення.')
                else:
                    parsed=pd.to_datetime(data['published_at'],errors='coerce')
                    if parsed.isna().any(): st.error('Є невідомі/некоректні дати публікації; імпорт заблоковано.')
                    elif (parsed.dt.normalize()<pd.to_datetime(data['date']).dt.normalize()).any(): st.error('Дата публікації раніше дати спостереження: перевір джерело.')
                    elif data['date'].duplicated().any(): st.error('У файлі є дублікати дат показника. Спочатку усунь їх, щоб не приховувати перегляди даних.')
                    elif st.button('Зберегти підтверджені дані у SQLite'):
                        count=save(source,ccy,data,publication_col='published_at')
                        st.success(f'Збережено {count} рядків. Перевір джерело та одиниці виміру в науковому звіті.')
            except Exception as exc:st.error(f'Не вдалося прочитати CSV: {exc}')
        st.divider()
        st.markdown('**Підключення офіційного CSV за HTTPS**')
        st.caption('Для міжбанку, інтервенцій, резервів та ІСЦ: встав пряме CSV-посилання з офіційного сайту. Джерело має містити date,value,published_at. Програма НЕ вгадує дати публікації та не перетворює довільні таблиці на економічні показники.')
        remote_url=st.text_input('Пряме HTTPS-посилання на CSV',key=f'remote_url_{source}',placeholder='https://bank.gov.ua/.../verified.csv')
        remote_mode='Вручну кнопкою'
        manual_remote=st.button('Перевірити та завантажити CSV',key=f'remote_btn_{source}',disabled=not remote_url.strip())
        auto_remote=(remote_mode.startswith('Автоматично') and bool(remote_url.strip()) and st.session_state.get(f'remote_loaded_{source}')!=remote_url)
        if manual_remote or auto_remote:
            try:
                with st.spinner('Отримання офіційного CSV...'):
                    remote_data=validate_releases(read_verified_csv(remote_url))
                st.dataframe(remote_data.head(12),use_container_width=True)
                st.info(f'Перевірено формат {len(remote_data)} рядків. Перевірка формату НЕ підтверджує справжність дат публікації, визначення показника або одиниці виміру.')
                st.session_state[f'remote_preview_{source}']=remote_data
                st.session_state[f'remote_loaded_{source}']=remote_url
            except Exception as exc:
                st.error(f'Завантаження CSV не виконано: {exc}')
        preview=st.session_state.get(f'remote_preview_{source}')
        if preview is not None:
            st.warning('Перед збереженням перевір, що published_at документально підтверджено першоджерелом і що одиниці виміру відповідають показнику.')
            verified=st.checkbox('Я перевірив джерело, дату публікації та одиниці виміру',key=f'confirm_remote_{source}')
            if st.button('Зберегти перевірений CSV у SQLite',key=f'save_remote_{source}',disabled=not verified):
                count=save(source,ccy,preview,publication_col='published_at')
                st.success(f'Збережено {count} спостережень у SQLite.')
    st.markdown('**Стан економічних показників у базі**')
    st.dataframe(publication_coverage(),use_container_width=True)
    st.caption('НБУ та ПриватБанк працюють через API; ЄЦБ — через API за вибором; інші індикатори підтримують перевірені CSV-файли та прямі офіційні HTTPS CSV-посилання. Повноцінні адаптери форматів статистичних API ще не реалізовано.')

with tabs[2]:
    st.subheader('Консолідація за доступністю на дату прогнозу')
    st.caption('Денні курси поєднуються за датою; місячні/рідкісні індикатори стають доступними тільки після published_at. Жодного backfill із майбутнього.')
    st.info('Облікова ставка: лише рішення з підтвердженим published_at беруть участь у консолідації. Верифіковане значення зберігається до наступного опублікованого рішення (as-of join).')
    st.caption('Консервативне правило для CSV із датою без часу: публікація зараховується як доступна лише з наступного календарного дня. Це не замінює фактичні часові мітки.')
    st.warning('Консолідація є попередньою: API НБУ, ПриватБанку й ЄЦБ не зберігають точні часові мітки доступності та ревізії. Не використовуй ці ряди в чесному backtest до визначення часу прогнозу та лагів публікації.')
    base=series('official').merge(series('cash_sell'),on='date',how='inner')
    if base.empty: st.warning('Спершу завантаж обидва валютні ряди.')
    else:
        base=base.sort_values('date');base['spread']=base.cash_sell-base.official
        # Use the same source/currency mapping and publication gate as ML features.
        # No values without a recorded publication date are silently joined.
        macro_daily, macro_source_audit = publication_gated_features(base['date'], currency)
        base = base.merge(macro_daily, on='date', how='left', validate='one_to_one')
        st.markdown('**Аудит доступності показників на дату прогнозу**')
        st.dataframe(macro_source_audit, use_container_width=True, hide_index=True)
        st.caption('rows_with_release_date — кількість записів, що пройшли технічну перевірку дати; '
                   'це НЕ незалежне підтвердження фактичної дати оприлюднення.')
        st.dataframe(base,use_container_width=True)
        st.caption(f'Дат з обома курсами: {len(base)}. Інші показники не заповнюються, доки не мають перевіреної дати публікації.')
        st.download_button('Експорт консолідованого CSV',base.to_csv(index=False).encode('utf-8-sig'),f'{currency}_consolidated.csv','text/csv')
        st.warning('Це дослідницький набір для первинного аналізу. Для backtesting потрібні часові мітки фактичної публікації, визначення часу прогнозу та контроль переглядів історичних даних.')

with tabs[3]:
    st.write('Збережено лише відповіді API та імпортовані значення. Відсутні дати не заповнюються синтетичними даними.')
    for key in ['official','cash_sell','cash_buy']:
        df=get(key)
        st.write(f'{SOURCES[key]}: **{len(df)}** записів за вибраний період; повтори дат: **{df.date.duplicated().sum() if not df.empty else 0}**')
    st.caption('Однакові котирування у вихідні та свята не означають незалежні торгові спостереження. Календар робочих днів і перевірка достовірності ще в роботі.')
    available=series('official').merge(series('cash_sell'),on='date',how='inner')
    if not available.empty:
        dates=available.date.sort_values().reset_index(drop=True)
        gaps=dates.diff().dt.days.fillna(1)
        st.metric('Найдовша прогалина між спостереженнями спреду',f'{int(gaps.max())-1} календарних днів')
        st.metric('Проміжків понад 4 дні',int((gaps>4).sum()))
        st.write('Розподіл на безперервні фрагменти (проміжки до 4 днів):')
        segments=(gaps>4).cumsum()
        st.dataframe(pd.DataFrame({'date':dates,'segment':segments}).groupby('segment').agg(first=('date','min'),last=('date','max'),observations=('date','size')),use_container_width=True)
    st.subheader('Повнота календарних дат і експорт пропусків')
    st.caption('Відсутні календарні дні — це не обов’язково відсутні торгові спостереження. Перевіряй календар і першоджерело перед використанням у моделях.')
    calendar=pd.date_range(start,end,freq='D')
    official_days=set(get('official')['date'].dt.normalize())
    sell_days=set(get('cash_sell')['date'].dt.normalize())
    buy_days=set(get('cash_buy')['date'].dt.normalize())
    audit=pd.DataFrame({'date':calendar})
    audit['official_present']=audit.date.isin(official_days)
    audit['cash_sell_present']=audit.date.isin(sell_days)
    audit['cash_buy_present']=audit.date.isin(buy_days)
    audit['complete']=audit[['official_present','cash_sell_present','cash_buy_present']].all(axis=1)
    audit['weekday']=audit.date.dt.day_name()
    missing=audit.loc[~audit.complete].copy()
    left,right=st.columns(2)
    left.metric('Календарних дат у періоді',len(audit))
    right.metric('Дат із неповними курсами',len(missing))
    st.dataframe(missing.head(200),use_container_width=True)
    st.download_button('Експорт відсутніх дат CSV',missing.to_csv(index=False).encode('utf-8-sig'),f'{currency}_missing_dates.csv','text/csv',key='missing_dates_export')
    st.download_button('Експорт повного аудиту дат CSV',audit.to_csv(index=False).encode('utf-8-sig'),f'{currency}_date_audit.csv','text/csv',key='date_audit_export')
    if not missing.empty:
        st.caption('У списку можуть бути дати, які API не надає принципово. Автоматично підставляти значення за ці дні не можна.')
    ec=get('eurusd','EURUSD')
    st.write(f'ЄЦБ EUR/USD: **{len(ec)}** котирувань у вибраному періоді.')
    for src in ['interbank','interventions','policy_rate','reserves','cpi']:
        cc=currency if src=='interbank' else 'USD' if src in ('interventions','reserves') else 'UAH'
        df=get(src,cc)
        with_date=int(df.published_at.notna().sum()) if not df.empty else 0
        st.write(f'{SOURCES[src]}: **{len(df)}** значень, **{with_date}** з заповненим полем дати доступності (статус перевіряй в аудиті).')

with tabs[4]:
    st.caption(f'Локальна база: {DB}')
    st.dataframe(all_sources(),use_container_width=True)
    st.subheader('Перевірка дат публікації')
    st.dataframe(publication_coverage(),use_container_width=True)
    st.caption('verified_publications — лише дати з позначкою verified у publication_evidence; estimated_publications — орієнтовні; legacy_unclassified — дати без класифікації.')
    st.warning('Орієнтовні дати можна використовувати лише в сценарному аналізі, не як документально підтверджений point-in-time експеримент.')
    st.info('SQLite зберігає дані між запусками. Зроби резервну копію файлу research.sqlite3 перед перевстановленням програми.')

    st.subheader('Аудит якості історичних даних')
    st.caption('Аудит читає SQLite без змін. Кількість значень — за вибраний період, а не за останнє завантаження.')
    from data_quality import inspect_database
    quality_summary, quality_issues = inspect_database(DB, start, end, currency)
    st.dataframe(quality_summary, use_container_width=True, hide_index=True)
    if not quality_issues.empty:
        st.warning(f'Знайдено {len(quality_issues)} категорій зауважень. Пропущені будні не обов’язково є помилками.')
        st.dataframe(quality_issues, use_container_width=True, hide_index=True)
    else:
        st.success('Автоматичних зауважень у вибраному періоді немає.')
    st.download_button('Експорт аудиту якості CSV', quality_summary.to_csv(index=False).encode('utf-8-sig'), 'data_quality_summary.csv', 'text/csv', key='quality_export')
    st.download_button('Експорт зауважень CSV', quality_issues.to_csv(index=False).encode('utf-8-sig'), 'data_quality_issues.csv', 'text/csv', key='quality_issues_export')
    st.caption('Інтервенції/резерви мають код USD. Дати доступності можуть бути орієнтовними; значення курсів не генеруються синтетично.')

    st.subheader('Автоматичні орієнтовні дати доступності')
    st.warning('Це НЕ підтверджені дати першої публікації. Програма застосовує прозорі консервативні припущення. Для основного наукового висновку порівнюй результати з режимом без оцінених дат.')
    from auto_publications import populate_estimates, evidence_coverage, export_evidence
    if st.button('Розрахувати відсутні дати та зберегти в SQLite', key='auto_release_fill'):
        try:
            counts = populate_estimates()
            st.success('Записано орієнтовні дати: ' + ', '.join(f'{k}: {v}' for k,v in counts.items()))
        except Exception as exc:
            st.error(f'Помилка оновлення SQLite: {exc}')
    st.dataframe(evidence_coverage(), use_container_width=True, hide_index=True)
    st.download_button('Експорт походження дат CSV', export_evidence().to_csv(index=False).encode('utf-8-sig'), 'publication_evidence.csv', 'text/csv', key='evidence_csv')
    st.caption('Поточний режим прогнозування може використовувати оцінені дати. Це експеримент із припущеннями, не підтверджений point-in-time backtest.')

    st.subheader('Доступність показників для прогнозування (PIT)')
    st.caption('Це та сама перевірка доступності, що потрібна для консолідації. Таблиця читає наявну SQLite; завантажувати дані повторно не потрібно.')
    readiness = release_readiness(start, end, currency)
    st.dataframe(readiness, use_container_width=True, hide_index=True)
    st.download_button('Експорт аудиту доступності CSV', readiness.to_csv(index=False).encode('utf-8-sig'),
                       'release_readiness.csv', 'text/csv', key='release_readiness_export')
    st.warning('0 дат публікації не означає 0 спостережень. Без підтверджених історичних дат оприлюднення показники не можна автоматично включати до point-in-time ознак. Запис published_at сам по собі не доводить його достовірність.')
    st.caption('Для ІСЦ перевір базу «попередній місяць = 100»; для резервів та інтервенцій — одиниці виміру. Без першоджерела програма не може підтвердити ці метадані.')
    st.caption('Шість пропусків ПриватБанку на неділях зміни часу — ознака для перевірки, а не доказ помилки часових поясів. Не підставляй вигадані котирування.')


    st.subheader('Офіційний календар ІСЦ: планові дати 2024–2025')
    st.caption('Дати з офіційного календаря Держстату записуються як scheduled, а не verified. Уже підтверджені записи не змінюються.')
    if st.button('Імпортувати планові дати ІСЦ',key='import_cpi_schedule'):
        from publication_review import import_official_cpi_calendar
        try:
            st.success(f'Додано {import_official_cpi_calendar()} записів із типом scheduled.')
        except Exception as exc:
            st.error(str(exc))

    st.subheader('Повторне навчання: вплив затримки макропублікацій')
    st.caption('Чотири окремі walk-forward навчання Gradient Boosting на однакових тестових датах. ARIMA/ARIMAX (календар) не залежать від макроознак.')
    lag_horizon=st.selectbox('Горизонт для сценарного тесту',[1,5,20],key='lag_horizon')
    lag_verified=st.checkbox('Лише документально підтверджені дати (строгий PIT-сценарій)',value=False,key='lag_verified')
    st.warning('Якщо обрано оцінені дати, результат є сценарним і НЕ підтверджує історичну відсутність витоку. Заплановані дати календаря не є підтвердженими.')
    if st.button('▶ Перенавчити для затримок 0/1/3/5 днів',key='run_lag_sensitivity'):
        from publication_review import run_lag_backtest
        with st.spinner('Повторне навчання чотирьох моделей…'):
            try:
                lag_scores,lag_details=run_lag_backtest(currency,start,end,lag_horizon,verified_only=lag_verified)
                from lag_results_store import save_lag_experiment
                saved_id=save_lag_experiment(currency,start,end,lag_horizon,lag_verified,lag_scores,lag_details)
                st.session_state['lag_sensitivity_scores']=lag_scores
                st.session_state['lag_sensitivity_details']=lag_details
                st.success(f'Експеримент №{saved_id} збережено в SQLite. Його можна переглянути у фінальній панелі після перезапуску.')
            except Exception as exc:
                st.error(f'Не вдалося виконати сценарії: {exc}')
    if 'lag_sensitivity_scores' in st.session_state:
        st.dataframe(st.session_state['lag_sensitivity_scores'],use_container_width=True,hide_index=True)
        st.download_button('Експорт сценарного порівняння CSV',st.session_state['lag_sensitivity_scores'].to_csv(index=False).encode('utf-8-sig'),'macro_lag_scores.csv','text/csv',key='lag_scores_export')
        st.download_button('Експорт детальних прогнозів CSV',st.session_state['lag_sensitivity_details'].to_csv(index=False).encode('utf-8-sig'),'macro_lag_predictions.csv','text/csv',key='lag_details_export')


with tabs[5]:
    st.subheader('Формування ознак для машинного навчання')
    st.caption('Ознаки курсів і спреду будуються лише з попередніх спостережень. Значення поточного дня використовуються тільки як ціль. Жодних синтетичних курсів.')
    only_weekdays=st.checkbox('Залишити лише понеділок–п’ятницю (наближення робочих днів)',value=True,key='ml_weekdays')
    st.warning('Понеділок–п’ятниця не є повним календарем банківських свят. API не підтверджують історичні часові мітки публікації та ревізії. Це дослідницька таблиця, а НЕ готовий point-in-time backtest.')
    # Read historical context before selected start so rolling windows are not reset arbitrarily.
    history_start=start-timedelta(days=70)
    hist_off=load('official',currency,history_start,end)
    hist_sell=load('cash_sell',currency,history_start,end)
    hist_buy=load('cash_buy',currency,history_start,end)
    features=build_features(hist_off,hist_sell,hist_buy,business_days=only_weekdays)
    features=features.loc[features['date'].dt.date.between(start,end)].copy() if not features.empty else features
    if features.empty:
        st.info('Немає спільних дат із курсами НБУ та ПриватБанку. Завантаж їх у вкладці «Курси і спред».')
    else:
        feature_columns=[x for x in features.columns if x not in ('date','official','cash_sell','cash_buy','spread','spread_pct')]
        complete=features.dropna(subset=feature_columns)
        x,y,z=st.columns(3)
        x.metric('Спостережень спреду',len(features))
        y.metric('Створених ознак',len(feature_columns))
        z.metric('Повних рядків ознак',len(complete))
        st.markdown('**Перші рядки набору ознак**')
        st.dataframe(features.head(100),use_container_width=True)
        st.markdown('**Пропуски в ознаках**')
        st.dataframe(feature_quality(features),use_container_width=True)
        st.download_button('Експорт ознак CSV',features.to_csv(index=False).encode('utf-8-sig'),f'{currency}_ml_features.csv','text/csv',key='ml_features_export')
        st.markdown('**Макроекономічні ознаки: аудит історичної доступності (v0.9.8)**')
        macro_frame, macro_audit, macro_included = attach_macro_to_features(features, currency)
        st.dataframe(macro_audit,use_container_width=True)
        st.caption('Включаються тільки джерела з ≥95% покриття дат прогнозу і явно зазначеними датами публікацій. Наявність дати у CSV сама по собі не підтверджує її достовірність.')
        if macro_included:
            st.success('Доступні для дослідницької таблиці: '+', '.join(macro_included))
        else:
            st.warning('Жодне макроджерело не пройшло перевірку покриття та дат публікації. Це не помилка; синтетичних значень не додано.')
        st.download_button('Експорт ознак із доступними макропоказниками CSV',macro_frame.to_csv(index=False).encode('utf-8-sig'),f'{currency}_ml_macro_features.csv','text/csv',key='ml_macro_features_export')
        st.download_button('Експорт аудиту макроджерел CSV',macro_audit.to_csv(index=False).encode('utf-8-sig'),f'{currency}_macro_audit.csv','text/csv',key='macro_audit_export')
        st.caption('Ціль spread(t) = cash_sell(t) − official(t). Ознаки з лагами обчислюються з попередніх записів; ковзні вікна рахуються за спостереженнями, а не за календарними днями.')
        st.info('Наступний етап: визначити момент формування прогнозу, реалізувати календар робочих днів, point-in-time перевірку та walk-forward моделі. Без цього оцінки точності можуть бути завищеними.')

with tabs[6]:
    st.subheader('Порівняння прогнозних моделей — v0.9.5')
    st.caption('Історичний експеримент: прогноз на кінець дня після отримання спреду за поточну дату. Навчання і тест відділено хронологічно.')
    st.warning('Це історичний експеримент, не point-in-time backtest. Публікації та ревізії історичних API-даних не верифіковані. Понеділок–п’ятниця — наближення банківських днів.')
    horizon=st.selectbox('Горизонт (1, 5, 20 будніх днів; пропуски будніх дат виключаються)',[1,5,20],key='forecast_horizon')
    test_share=st.slider('Частка тестових дат, %',15,35,20,5,key='forecast_share')
    evaluation_mode='Walk-forward (розширюване навчальне вікно)'
    st.caption('Перевірка: Walk-forward (розширюване навчальне вікно)')
    refit_every=st.select_slider('Перенавчати бустинг кожні N тестових дат',options=[1,5,10,20],value=10,key='refit_every')
    include_arima=st.checkbox('Додати ARIMA та ARIMAX (повільніше: окреме навчання на кожній тестовій даті)',value=True,key='include_arima')
    st.caption('ARIMAX використовує лише відомі наперед календарні ознаки (день тижня, місяць). Це не ARIMAX з макроекономічними показниками. Для статистичних моделей виконується повторне навчання на кожній тестовій даті; тривалість залежить від обсягу даних.')
    st.caption('Горизонт = рівно N будніх днів без пропущених буднів. Ділянки з пропусками (зокрема можливими святами) виключаються. Це НЕ офіційний календар банківських днів; публікації не верифіковано.')
    include_rnn=st.checkbox('Додати LSTM та GRU (потрібен PyTorch; тривале навчання)',value=False,key='include_rnn')
    rnn_epochs=st.select_slider('Епохи LSTM/GRU',options=[5,10,15,20],value=10,key='rnn_epochs') if include_rnn else 10
    if st.button('▶ Навчити та порівняти моделі',key='forecast_train'):
        with st.spinner('Підготовка історичних даних та навчання...'):
            try:
                hstart=start-timedelta(days=100)
                fo=load('official',currency,hstart,end)
                fs=load('cash_sell',currency,hstart,end)
                fb=load('cash_buy',currency,hstart,end)
                f=build_features(fo,fs,fb,business_days=True)
                f=f.loc[f['date'].dt.date.between(start,end)].copy()
                scores,preds,meta=(evaluate_walk_forward(f,horizon,test_share/100,refit_every=refit_every,include_arima=include_arima) if evaluation_mode.startswith('Walk-forward') else evaluate(f,horizon,test_share/100))
                if include_rnn:
                    if not evaluation_mode.startswith('Walk-forward'):
                        st.warning('LSTM/GRU доступні тільки для walk-forward; перемкни режим перевірки.')
                    else:
                        for kind in ('LSTM','GRU'):
                            rnn_pred=recurrent_predictions(f,preds,horizon,kind=kind,epochs=rnn_epochs,refit_every=20)
                            preds['pred_'+kind]=rnn_pred
                            valid=np.isfinite(rnn_pred)
                            if valid.any():
                                truth=preds.loc[valid,'actual_spread'].to_numpy(dtype=float)
                                origin_spread=preds.loc[valid,'origin_spread'].to_numpy(dtype=float)
                                direction=np.sign(rnn_pred[valid]-origin_spread)
                                nonflat=direction!=0
                                scores=pd.concat([scores,pd.DataFrame([{'model':kind,'horizon':horizon,'n_test':int(valid.sum()),
                                    'MAE':float(np.mean(np.abs(truth-rnn_pred[valid]))),
                                    'RMSE':float(np.sqrt(np.mean((truth-rnn_pred[valid])**2))),
                                    'direction_accuracy_nonflat':float(np.mean(np.sign(truth[nonflat]-origin_spread[nonflat])==direction[nonflat])) if nonflat.any() else np.nan,
                                    'direction_coverage':float(nonflat.mean())}])],ignore_index=True)
                st.session_state['forecast_result']=(scores,preds,meta,currency,start,end,horizon,evaluation_mode,refit_every,include_arima,include_rnn,rnn_epochs)
                try:
                    from experiment_store import save_forecast
                    saved_run=save_forecast(scores,preds,meta,currency,start,end,horizon,evaluation_mode,refit_every)
                    st.success('Результати автоматично збережено для фінальної дослідницької панелі.')
                except Exception as storage_exc:
                    st.warning(f'Прогноз обчислено, але зберегти результати на диск не вдалося: {storage_exc}')
            except Exception as exc:
                st.error(f'Не вдалося провести експеримент: {exc}')
    result=st.session_state.get('forecast_result')
    if result:
        scores,preds,meta,cc,ds,de,hh,em,re,ia,ir,ep=result
        if (cc,ds,de,hh,em,re,ia,ir,ep)!=(currency,start,end,horizon,evaluation_mode,refit_every,include_arima,include_rnn,rnn_epochs):
            st.info('Параметри змінено. Натисни кнопку навчання для оновлення результатів.')
        else:
            a,b,c=st.columns(3)
            a.metric('Навчальних прикладів',meta['train'])
            b.metric('Тестових прикладів',meta['test'])
            c.metric('Кількість ознак',meta['predictors'])
            st.caption(f"Режим: {meta.get('evaluation','chronological holdout')}. Перший тестовий прогноз: {meta['first_test_origin']}; остання навчальна ціль: {meta['last_train_target']} (без перетину навчальних міток із тестом).")
            st.markdown('**Початкові оцінки моделей (кожна на всіх доступних їй датах)**')
            st.dataframe(scores,use_container_width=True,hide_index=True)
            # A fair model comparison must use exactly the same target dates for EVERY model.
            prediction_columns=[c for c in preds.columns if c.startswith('pred_')]
            shared=preds.dropna(subset=['actual_spread']+prediction_columns).copy()
            shared=shared.loc[np.isfinite(shared[['actual_spread']+prediction_columns].to_numpy(dtype=float)).all(axis=1)].copy()
            if prediction_columns and not shared.empty:
                common_rows=[]
                actual=shared['actual_spread'].to_numpy(dtype=float)
                origin_values=shared['origin_spread'].to_numpy(dtype=float)
                for pc in prediction_columns:
                    forecast=shared[pc].to_numpy(dtype=float)
                    pred_direction=np.sign(forecast-origin_values)
                    actual_direction=np.sign(actual-origin_values)
                    nonflat=pred_direction!=0
                    common_rows.append({'model':pc[5:],'horizon':horizon,'n_test':len(shared),
                        'MAE':float(np.mean(np.abs(actual-forecast))),
                        'RMSE':float(np.sqrt(np.mean((actual-forecast)**2))),
                        'direction_accuracy_nonflat':float(np.mean(actual_direction[nonflat]==pred_direction[nonflat])) if nonflat.any() else np.nan,
                        'direction_coverage':float(nonflat.mean())})
                shared_scores=pd.DataFrame(common_rows).sort_values('MAE')
                st.markdown('**Коректне спільне порівняння: однакові дати для всіх моделей**')
                st.dataframe(shared_scores,use_container_width=True,hide_index=True)
                st.caption(f'Спільних тестових дат: {len(shared)} із {len(preds)}. Усі моделі оцінено на ідентичних спостереженнях. Початкову таблицю вище залишено для діагностики покриття.')
                st.download_button('Експорт спільного порівняння CSV',shared_scores.to_csv(index=False).encode('utf-8-sig'),f'{currency}_shared_h{horizon}.csv','text/csv',key='shared_export')
            else:
                st.warning('Немає жодної спільної тестової дати для всіх увімкнених моделей. Перевір доступність прогнозів.')
            chart=go.Figure()
            chart.add_scatter(x=preds['target_date'],y=preds['actual_spread'],name='Фактичний спред')
            for col in preds.columns:
                if col.startswith('pred_'):
                    chart.add_scatter(x=preds['target_date'],y=preds[col],name=col[5:])
            chart.update_layout(xaxis_title='Дата цільового спреду',yaxis_title='Спред, грн',height=450)
            st.plotly_chart(chart,use_container_width=True)
            st.download_button('Експорт результатів прогнозування CSV',preds.to_csv(index=False).encode('utf-8-sig'),f"{currency}_{'walkforward' if em.startswith('Walk-forward') else 'holdout'}_h{horizon}.csv",'text/csv',key='forecast_export')
            if em.startswith('Walk-forward'):
                st.markdown('**Тест Дібольда–Маріано (двосторонній, HAC, корекція для малих вибірок)**')
                names=[c[5:] for c in preds if c.startswith('pred_')]
                baseline=st.selectbox('Базова модель для DM',names,index=names.index('ARIMAX (календар)') if 'ARIMAX (календар)' in names else 0)
                loss=st.radio('Функція втрат DM',['squared','absolute'],horizontal=True,format_func=lambda x:'Квадратична' if x=='squared' else 'Абсолютна')
                st.caption('Тест DM розраховується лише на спільних датах УСІХ увімкнених моделей, як і підсумкова таблиця.')
                dm=compare_forecasts(shared,horizon,loss=loss,baseline=baseline) if not shared.empty else pd.DataFrame()
                st.dataframe(dm,use_container_width=True,hide_index=True)
                st.download_button('Експорт тесту DM CSV',dm.to_csv(index=False).encode('utf-8-sig'),f'{currency}_DM_h{horizon}.csv','text/csv')
                st.caption('DM > 0: модель має більшу середню втрату, ніж базова. p < 0.05: статистична відмінність за припущеннями тесту. Перекриття горизонтів враховано HAC лагом h−1; історична доступність джерел не верифікована.')
            else:
                st.caption('DM доступний у режимі walk-forward.')


with tabs[7]:
    st.subheader('Аудит календаря та дат публікацій — v0.9.3')
    st.warning('Календар понеділок–п’ятниця — консервативне наближення, а не офіційний календар валютного ринку. Пропущені будні не вважаються підтвердженими святами. Валідація публікацій потребує незалежних історичних джерел.')
    ao=load('official',currency,start,end)
    ac=load('cash_sell',currency,start,end)
    if ao.empty or ac.empty:
        st.info('Для аудиту завантаж офіційні й готівкові курси за вибраний період.')
    else:
        common=ao[['date']].merge(ac[['date']],on='date',how='inner').drop_duplicates()
        issues=audit_observation_calendar(common)
        c1,c2,c3=st.columns(3)
        c1.metric('Спільні дати курсів',len(common))
        c2.metric('Пропущені будні',int((issues['issue']=='Відсутнє спостереження у будній день').sum()))
        c3.metric('Спостереження у вихідні',int((issues['issue']=='Спостереження у вихідний').sum()))
        st.dataframe(issues,use_container_width=True,hide_index=True)
        st.download_button('Експорт аудиту календаря CSV',issues.to_csv(index=False).encode('utf-8-sig'),f'{currency}_calendar_audit.csv','text/csv',key='calendar_audit_export')
    st.markdown('**Покриття дат публікацій у SQLite**')
    pub=audit_publications(publication_coverage())
    st.dataframe(pub,use_container_width=True,hide_index=True)
    if not pub.empty and pub['unverified'].sum()>0:
        st.error('Є записи без підтвердженої дати публікації. Результати моделей не можна називати повністю point-in-time перевіреними.')
    st.caption('Поле published_at в SQLite не доводить достовірність часу публікації саме по собі. Для макропоказників потрібні офіційні release-календарі та історія ревізій.')


with tabs[8]:
    st.subheader('Абляція ознак та діагностика структурних змін')
    st.warning('Історичні діагностики, не верифікований point-in-time експеримент. Базова абляція нижче використовує holdout; додаткова — walk-forward. Pettitt чутливий до автокореляції.')
    use_macro_research=st.checkbox('Включити доступні макроекономічні ознаки до дослідницьких експериментів', value=False, key='research_use_macro')
    st.caption('Макроознаки включаються лише за наявності дат публікації та ≥95% покриття. Дати в SQLite не мають незалежного підтвердження: результати залишаються дослідницькими.')
    st.markdown('**Додаткові експерименти (v0.9.7)**')
    research_horizon=st.selectbox('Горизонт дослідницьких тестів',[1,5,20],key='research_horizon')
    research_refit=st.number_input('Перенавчати через N прогнозів',min_value=1,max_value=100,value=20,step=1,key='research_refit')
    research_regime=st.date_input('Гіпотетична межа валютного режиму',value=date(2023,10,3),key='research_regime')
    if st.button('Обчислити walk-forward абляцію, режими та блокову перевірку',key='research_advanced_run'):
        try:
            fo=load('official',currency,start-timedelta(days=100),end)
            fs=load('cash_sell',currency,start-timedelta(days=100),end)
            fb=load('cash_buy',currency,start-timedelta(days=100),end)
            rf=build_features(fo,fs,fb,business_days=True)
            rf=rf.loc[rf.date.dt.date.between(start,end)].copy()
            if use_macro_research:
                rf, macro_check, included_macro=attach_macro_to_features(rf,currency)
                if not included_macro:
                    st.warning('Макропоказники не пройшли поріг покриття; експеримент виконується лише на курсових ознаках.')
                else:
                    st.info('Включені макроознаки: '+', '.join(included_macro))
                    st.dataframe(macro_check,use_container_width=True,hide_index=True)
            with st.spinner('Розрахунок трьох дослідницьких тестів. Може тривати кілька хвилин...'):
                wf=walkforward_ablation(rf,horizon=research_horizon,refit_every=int(research_refit))
                regimes=regime_strategy_comparison(rf,horizon=research_horizon,regime_date=research_regime,refit_every=int(research_refit))
                bootstrap=block_bootstrap_pettitt(rf)
            st.session_state['advanced_research']=(wf,regimes,bootstrap,currency,start,end,research_horizon,int(research_refit),research_regime,use_macro_research)
        except Exception as exc:
            st.error(f'Не вдалося завершити розрахунок: {exc}')
    advanced=st.session_state.get('advanced_research')
    if advanced:
        wf,regimes,bootstrap,cc,ds,de,hh,rr,rd,mm=advanced
        if (cc,ds,de,hh,rr,rd,mm)==(currency,start,end,research_horizon,int(research_refit),research_regime,use_macro_research):
            st.markdown('**Walk-forward абляція на спільних датах**')
            st.dataframe(wf,use_container_width=True,hide_index=True)
            st.download_button('CSV walk-forward абляції',wf.to_csv(index=False).encode('utf-8-sig'),'walkforward_ablation.csv','text/csv')
            st.markdown('**Три стратегії навчання — спільні тестові дати**')
            st.dataframe(regimes,use_container_width=True,hide_index=True)
            st.download_button('CSV стратегій',regimes.to_csv(index=False).encode('utf-8-sig'),'regime_strategies.csv','text/csv')
            st.markdown('**Блокова діагностика Pettitt**')
            st.dataframe(bootstrap,use_container_width=True,hide_index=True)
            st.caption('Усі тести дослідницькі. Історичні публікації макроданих не верифіковані. Блоковий bootstrap не гарантує правильного p-value за нестаціонарності.')
        else:
            st.info('Параметри змінено — перезапустіть додатковий експеримент.')
    if st.button('Обчислити аналіз',key='research_analysis_run'):
        try:
            fo=load('official',currency,start-timedelta(days=100),end)
            fs=load('cash_sell',currency,start-timedelta(days=100),end)
            fb=load('cash_buy',currency,start-timedelta(days=100),end)
            research_frame=build_features(fo,fs,fb,business_days=True)
            research_frame=research_frame.loc[research_frame.date.dt.date.between(start,end)].copy()
            if use_macro_research:
                research_frame, macro_check, included_macro=attach_macro_to_features(research_frame,currency)
                if not included_macro:
                    st.warning('Макроджерела не пройшли поріг покриття. Holdout — лише на курсових ознаках.')
            if research_frame.empty: raise ValueError('Немає спільних даних курсів.')
            with st.spinner('Обчислення абляції та структурних змін...'):
                ar,im=ablation(research_frame,horizon=1)
                br=structural_breaks(research_frame)
            st.session_state['research_analysis_results']=(ar,im,br,currency,start,end,use_macro_research)
        except Exception as exc:
            st.error(f'Помилка аналізу: {exc}')
    saved=st.session_state.get('research_analysis_results')
    if saved:
        ar,im,br,cc,ds,de,mm=saved
        if (cc,ds,de,mm)!=(currency,start,end,use_macro_research):
            st.info('Параметри змінилися: запусти аналіз повторно.')
        else:
            st.markdown('**Абляція: виключення груп ознак**')
            st.dataframe(ar,use_container_width=True,hide_index=True)
            st.download_button('CSV абляції',ar.to_csv(index=False).encode('utf-8-sig'),'ablation.csv','text/csv')
            st.markdown('**Перестановочна важливість ознак (тестова вибірка)**')
            st.dataframe(im.head(25),use_container_width=True,hide_index=True)
            st.bar_chart(im.head(20).set_index('ознака')['погіршення_MAE'])
            st.download_button('CSV важливості',im.to_csv(index=False).encode('utf-8-sig'),'importance.csv','text/csv')
            st.markdown('**Кандидати структурних змін**')
            st.dataframe(br,use_container_width=True,hide_index=True)
            st.download_button('CSV структурних змін',br.to_csv(index=False).encode('utf-8-sig'),'breaks.csv','text/csv')
            st.caption('Показані групи охоплюють наявні історичні курсові ознаки. Внесок макропоказників можна оцінити лише після їх реального включення в матрицю ознак.')

# Final research dashboard (existing functionality above remains unchanged).
with tabs[9]:
    from workspace_ui import render
    render(currency,start,end)
    from lag_results_ui import render_lag_results
    render_lag_results(currency)
