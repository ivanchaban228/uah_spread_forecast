import unittest
from datetime import date
from unittest.mock import Mock
from nbu_live import fetch_indicator

class TestMonthlyCoverage(unittest.TestCase):
    def test_api_ignoring_date_does_not_fake_coverage(self):
        row={'id_api':'prices_price_cpi_','dt':'01.02.2024','value':1.2,'ku':'','tzep':'PCPM_','mcrd081':'Total'}
        response=Mock();response.json.return_value=[row];response.raise_for_status.return_value=None
        client=Mock();client.get.return_value=response
        result=fetch_indicator('cpi',date(2024,1,1),date(2024,3,31),client)
        self.assertEqual(len(result),1)
        self.assertEqual(result.attrs['coverage'],'1/3 місяців у вибраному періоді')
        self.assertEqual(result.attrs['missing_months'],2)
        self.assertEqual(client.get.call_count,3)
if __name__=='__main__':unittest.main()
