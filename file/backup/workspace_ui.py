"""Streamlit workspace for verified chronology, comparisons, reproducibility and export."""
import io,zipfile,json
import numpy as np
import pandas as pd
import streamlit as st
from research_workspace import leakage_audit,common_model_metrics,stability,interval_coverage,passport,json_bytes


def render(currency,start,end):
    st.subheader('Фінальна дослідницька панель')
    st.caption('Цей модуль аналізує збережені або завантажені прогнози. Він не вигадує прогнози, результати DM або підтвердження дат публікації.')
    from experiment_store import list_forecasts, load_forecast
    runs=list_forecasts(currency)
    d=None
    selected=None
    if runs:
        options=list(range(len(runs)))
        selected_idx=st.selectbox('Збережений експеримент (автоматично)',options,
            format_func=lambda i:(f"{runs[i]['created_utc'][:19].replace('T',' ')} UTC · "
                                  f"{runs[i]['currency']}/UAH · h={runs[i]['horizon']} · "
                                  f"{runs[i]['start']} — {runs[i]['end']} · {runs[i]['evaluation_mode']}"),
            key='final_saved_run')
        selected=runs[selected_idx]
        try:
            d=load_forecast(selected)
            st.success('Прогнози автоматично прочитано зі збережених результатів програми. CSV завантажувати не потрібно.')
            if selected['start']!=str(start) or selected['end']!=str(end):
                st.info('Період вибраного експерименту відрізняється від періоду в бічній панелі; показано фактичні результати вибраного запуску.')
        except (OSError,ValueError,pd.errors.ParserError) as exc:
            st.error(f'Не вдалося прочитати збережений експеримент: {exc}')
    if d is None:
        existing=st.session_state.get('forecast_result')
        if existing is not None:
            try:
                _,preds,_,cc,*_=existing
                if cc==currency:
                    d=preds.copy()
                    st.info('Використано результати поточного сеансу прогнозування.')
            except (ValueError,TypeError,AttributeError):pass
    st.markdown('**1. Аудит витоку інформації та порівняння моделей**')
    if d is None:
        st.info('Збережених прогнозів для цієї валюти поки немає. Перейди до «Прогнозування», виконай навчання — результат збережеться автоматично і з’явиться тут.')
    else:
        audit=leakage_audit(d)
        st.dataframe(audit,hide_index=True,use_container_width=True)
        scores,common=common_model_metrics(d)
        if scores.empty:st.warning('Не знайдено спільних скінченних прогнозів у колонках pred_*.')
        else:
            st.dataframe(scores,hide_index=True,use_container_width=True)
            st.caption(f'Усі моделі оцінено на однакових {len(common)} рядках; пропуски не заповнювалися. DM-тест слід обчислювати окремо із залежністю похибок у часі.')
            st.download_button('CSV порівняння моделей',scores.to_csv(index=False).encode('utf-8-sig'),'models_common_dates.csv','text/csv')
            st.markdown('**2. Стабільність точності та інтервали невизначеності**')
            pred=st.selectbox('Модель',list(c for c in common if c.startswith('pred_')),key='final_pred_model')
            monthly=stability(common,pred)
            if not monthly.empty:
                st.line_chart(monthly.set_index('місяць')['MAE'])
                st.dataframe(monthly,hide_index=True,use_container_width=True)
            result=interval_coverage(common,pred) if 'target_date' in common else None
            if result:
                st.write(f"Експериментальний 90% інтервал: прогноз ± {result['півширина']:.4f} грн; історичне покриття на відкладеній частині: {result['покриття_валідації']:.1%}.")
                st.caption('Калібрування на перших 60% спільних прогнозів, оцінювання на останніх 40%. За часової залежності/зміни режиму номінальні 90% не гарантуються.')
            st.markdown('**3. Реєстр прогнозів та перевірка фактичного результату**')
            st.caption('Для незалежного моніторингу збережи прогноз нижче, а після появи фактичного спреду введи його в CSV реєстру. Це локальний файл, не автоматичний API-моніторинг.')
            with st.form('final_register'):
                target=st.date_input('Дата цілі прогнозу',key='final_target')
                model=st.text_input('Назва моделі',value=pred[5:])
                value=st.number_input('Прогнозований спред, грн',format='%.5f',key='final_value')
                actual=st.number_input('Фактичний спред, грн (необов’язково)',value=None,format='%.5f',key='final_actual')
                add=st.form_submit_button('Додати в реєстр')
            if add:
                item={'target_date':str(target),'model':model,'forecast':float(value),'actual':actual,'abs_error':abs(value-actual) if actual is not None else None}
                st.session_state.setdefault('final_registry',[]).append(item)
            reg=pd.DataFrame(st.session_state.get('final_registry',[]))
            if not reg.empty:
                st.dataframe(reg,hide_index=True,use_container_width=True)
                st.download_button('CSV реєстру',reg.to_csv(index=False).encode('utf-8-sig'),'forecast_registry.csv','text/csv')
    st.markdown('**4. Перевірка припущень про макропублікації**')
    st.warning('Високе покриття макроознак не означає незалежного підтвердження дат публікації. Чутливість до затримки 1/3/5 днів потребує повторного запуску прогнозних моделей із відповідно зсунутими датами доступності.')
    st.caption('Поточна перевірка часу навчання не доводить відсутність витоку в історичних джерелах. Усі прогнози з непідтвердженими датами — дослідницькі.')
    from publication_review import audit as publication_audit, sensitivity_table, save_verified
    coverage=publication_audit()
    if not coverage.empty:
        st.markdown('**Аудит документальних підтверджень дат публікації**')
        st.dataframe(coverage,hide_index=True,use_container_width=True)
        st.caption('verified_publications — дати з доданими документальними доказами; estimated_publications — лише припущення; legacy_unclassified — дати без класифікації. Жодна з цих категорій автоматично не прирівнюється до перевірки всього експерименту.')
        st.download_button('Експорт аудиту публікацій CSV',coverage.to_csv(index=False).encode('utf-8-sig'),'publication_audit.csv','text/csv',key='publication_audit_download')
        sensitivity=sensitivity_table(currency,start,end)
        if not sensitivity.empty:
            with st.expander('Доступність макроданих при затримках 0/1/3/5 днів'):
                st.dataframe(sensitivity,hide_index=True,use_container_width=True)
                st.caption('Це лише підрахунок доступних спостережень, НЕ результати повторного навчання моделей. Для висновків про зміну MAE/RMSE потрібні окремі walk-forward експерименти з кожною затримкою.')
        with st.expander('Додати перевірене документальне підтвердження для окремого спостереження'):
            st.caption('Внось лише дату, прямо підтверджену в документі за посиланням. Звичайна сторінка API без історичної дати оприлюднення не є доказом.')
            with st.form('publication_verified_evidence'):
                source=st.selectbox('Макроджерело',sorted(coverage.source.unique()),key='publication_source')
                available_currencies=sorted(coverage.loc[coverage.source.eq(source),'currency'].unique())
                cur=st.selectbox('Валюта спостереження',available_currencies,key='publication_currency')
                observation_date=st.date_input('Дата спостереження',key='publication_observation_date')
                publication_date=st.date_input('Підтверджена дата публікації',key='publication_release_date')
                url=st.text_input('Посилання на документальне підтвердження',key='publication_url')
                note=st.text_area('Що саме підтверджує документ',key='publication_note')
                submitted=st.form_submit_button('Зберегти підтвердження')
            if submitted:
                try:
                    save_verified(source,cur,observation_date,publication_date,url,note)
                    st.success('Підтвердження записано в SQLite. Для застосування нової дати до оцінки моделей повтори експеримент із макроознаками.')
                    st.rerun()
                except (ValueError,TypeError) as exc:
                    st.error(str(exc))
    else:
        st.info('У базі немає макроспостережень для аудиту дат публікації.')

    st.markdown('**5. Архів результатів експерименту**')
    horizon=st.selectbox('Горизонт (робочих днів)',[1,5,20],index=([1,5,20].index(selected['horizon']) if selected and selected.get('horizon') in (1,5,20) else 0),key='final_horizon')
    notes=''
    meta=passport({'currency':currency,'start':str(start),'end':str(end),'horizon':horizon,'notes':notes,'n_predictions':len(d) if d is not None else 0,'saved_run':selected},d)
    if d is not None:
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('passport.json',json_bytes(meta))
            z.writestr('predictions.csv',d.to_csv(index=False))
            z.writestr('chronology_audit.csv',leakage_audit(d).to_csv(index=False))
            z.writestr('model_comparison.csv',common_model_metrics(d)[0].to_csv(index=False))
            z.writestr('README.txt','Експериментальні результати. Історичні дати публікації макроекономічних даних не підтверджені незалежно.\n')
        st.download_button('Завантажити архів експерименту ZIP',buf.getvalue(),'experiment_results.zip','application/zip')
