import unittest
from datetime import date
from unittest.mock import Mock
from nbu_live import fetch_indicator

class CPITests(unittest.TestCase):
    def mock(self, payload):
        response=Mock(); response.json.return_value=payload
        client=Mock(); client.get.return_value=response
        return client
    def test_monthly_metadata_changes_do_not_block(self):
        payload=[{'id_api':'prices_price_cpi_','dt':'202401','value':101.2,'ku':None,'updated':'2024-02-10'},
                 {'id_api':'prices_price_cpi_','dt':'202402','value':100.8,'ku':None,'updated':'2024-03-10'}]
        frame=fetch_indicator('cpi',date(2024,1,1),date(2024,2,29),self.mock(payload))
        self.assertEqual(len(frame),2)
    def test_ambiguous_month_is_rejected(self):
        payload=[{'id_api':'prices_price_cpi_','dt':'202401','value':101.2,'ku':None},
                 {'id_api':'prices_price_cpi_','dt':'202401','value':112.2,'ku':None}]
        with self.assertRaises(ValueError):
            fetch_indicator('cpi',date(2024,1,1),date(2024,2,29),self.mock(payload))
if __name__=='__main__': unittest.main()
