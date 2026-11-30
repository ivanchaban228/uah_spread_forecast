from datetime import date
from unittest.mock import Mock
import nbu_live

def fake_session(rows):
    response = Mock()
    response.json.return_value = rows
    response.raise_for_status.return_value = None
    session = Mock()
    session.get.return_value = response
    return session

def test_text_labels():
    rows=[]
    for month in ('202401','202402'):
        for label,value in [('Індекс споживчих цін до попереднього місяця',101.1),
                            ('Індекс споживчих цін до відповідного місяця попереднього року',105.5),
                            ('Індекс споживчих цін до грудня попереднього року',103.1)]:
            rows.append(dict(id_api='prices_price_cpi_',dt=month,ku=None,
                             txt=label,value=value))
    result=nbu_live.fetch_indicator('cpi',date(2024,1,1),date(2024,12,31),session=fake_session(rows))
    assert result.value.tolist()==[101.1,101.1]

def test_no_labels_still_rejects():
    rows=[dict(id_api='prices_price_cpi_',dt='202401',ku=None,value=v) for v in (101,112)]
    try:
        nbu_live.fetch_indicator('cpi',date(2024,1,1),date(2024,12,31),session=fake_session(rows))
    except ValueError:
        return
    assert False,'Ambiguous rows must be rejected'

if __name__=='__main__':
    test_text_labels();test_no_labels_still_rejects();print('2 CPI label tests passed')
