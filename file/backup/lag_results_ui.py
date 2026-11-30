"""Streamlit presentation of real saved macro publication lag experiments."""
import pandas as pd
import streamlit as st
from lag_results_store import list_lag_experiments, load_lag_experiment


def render_lag_results(currency):
    st.divider()
    st.subheader('Чутливість моделей до затримки макропублікацій')
    st.caption('Результати завантажуються автоматично зі SQLite. CSV для перегляду не потрібен.')
    runs=list_lag_experiments(currency)
    if not runs:
        st.info('У SQLite ще немає збережених сценарних тестів для цієї валюти. '
                'Виконай тест у вкладці «SQLite та експорт» для горизонтів 1, 5 і 20 днів; '
                'кожен новий запуск автоматично зберігатиметься тут.')
        return
    st.caption(f'Збережено запусків: {len(runs)}')
    horizons=sorted({r['horizon'] for r in runs})
    selected=st.multiselect('Горизонти для порівняння',horizons,default=horizons,key='lag_dashboard_horizons')
    filtered=[r for r in runs if r['horizon'] in selected]
    latest={}
    for run in filtered:
        # Latest run for each horizon and verification mode; never mix modes silently.
        latest.setdefault((run['horizon'],run['verified_only']),run)
    all_scores=[]
    for run in latest.values():
        try:
            scores,_=load_lag_experiment(run['id'])
            scores=scores.copy()
            scores['run_id']=run['id']
            scores['period_start']=run['start']
            scores['period_end']=run['end']
            scores['verified_only']=bool(run['verified_only'])
            all_scores.append(scores)
        except (ValueError,KeyError,TypeError) as exc:
            st.warning(f'Не вдалося прочитати запуск №{run["id"]}: {exc}')
    if not all_scores:
        return
    df=pd.concat(all_scores,ignore_index=True)
    cols=[c for c in ('horizon','lag_days','MAE','RMSE','n_test','macro_features','verified_only','run_id','period_start','period_end') if c in df]
    st.dataframe(df[cols].sort_values(['horizon','verified_only','lag_days']),use_container_width=True,hide_index=True)
    st.download_button('Експорт зведених результатів CSV',df.to_csv(index=False).encode('utf-8-sig'),
                       'macro_lag_all_horizons.csv','text/csv',key='lag_dashboard_export')
    for verified,group in df.groupby('verified_only'):
        st.markdown('**Документально підтверджені дати**' if verified else '**Сценарні дати (не підтверджені документально)**')
        if not verified:
            st.warning('Ці результати НЕ доводять відсутності витоку майбутньої інформації. '
                       'Дати публікації оцінені; календарні плани не дорівнюють фактичним датам виходу.')
        for metric in ('MAE','RMSE'):
            if metric in group:
                plot=group.pivot_table(index='lag_days',columns='horizon',values=metric,aggfunc='mean')
                st.markdown(f'**{metric} за затримками (дні)**')
                st.line_chart(plot)
        st.markdown('**Найменша похибка за кожним горизонтом**')
        best=group.loc[group.groupby('horizon')['MAE'].idxmin()][['horizon','lag_days','MAE','RMSE','n_test']]
        st.dataframe(best.sort_values('horizon'),use_container_width=True,hide_index=True)
        pieces=[f"h={int(r.horizon)}: затримка {int(r.lag_days)} дн., MAE {r.MAE:.5f} грн" for r in best.itertuples()]
        st.write('У проведених сценаріях найнижчу MAE отримано для '+ '; '.join(pieces)+'.')
        st.caption('Мінімальна MAE у вибірці не є доказом статистичної значущості. '
                   'Для підтвердження потрібні порівняння на спільних датах і статистичні тести.')
