import unittest
from datetime import date
from unittest.mock import Mock
from nbu_live import fetch_indicator
class CPITzepTests(unittest.TestCase):
 def test_monthly_change_only(self):
  records=[]
  for month in ('01','02'):
   for base,val in [('PCPM_',1.2),('DTPY_',12.3),('PCCM_',2.3)]:
    records.append({'id_api':'prices_price_cpi_','dt':f'01.{month}.2024','value':val,'ku':' ','tzep':base,'mcrd081':'Total'})
  response=Mock();response.json.return_value=records;response.raise_for_status.return_value=None
  session=Mock();session.get.return_value=response
  frame=fetch_indicator('cpi',date(2024,1,1),date(2024,2,29),session)
  self.assertEqual(frame.value.tolist(),[101.2,101.2])
  self.assertEqual(len(frame),2)
 def test_reject_no_monthly(self):
  response=Mock();response.json.return_value=[{'id_api':'prices_price_cpi_','dt':'01.01.2024','value':12.3,'ku':' ','tzep':'DTPY_'}]
  session=Mock();session.get.return_value=response
  with self.assertRaisesRegex(ValueError,'PCPM_'):
   fetch_indicator('cpi',date(2024,1,1),date(2024,2,29),session)
if __name__=='__main__': unittest.main()
