import unittest
from datetime import date
from unittest.mock import Mock
from nbu_live import fetch_indicator

class TestCPIExplicitBase(unittest.TestCase):
    def fetch(self, records):
        response = Mock()
        response.json.return_value = records
        client = Mock()
        client.get.return_value = response
        return fetch_indicator('cpi', date(2024, 1, 1), date(2024, 1, 31), client)

    def test_selects_explicit_previous_month(self):
        common = {'id_api': 'prices_price_cpi_', 'dt': '202401', 'ku': None}
        records = [dict(common, value=101.2, comparison='to previous month'),
                   dict(common, value=112.2, comparison='to previous year')]
        self.assertEqual(self.fetch(records).iloc[0]['value'], 101.2)

    def test_identical_duplicate_safe(self):
        row = {'id_api': 'prices_price_cpi_', 'dt': '202401', 'ku': None, 'value': 101.2}
        self.assertEqual(len(self.fetch([row, dict(row)])), 1)

    def test_unlabeled_competing_values_rejected(self):
        row = {'id_api': 'prices_price_cpi_', 'dt': '202401', 'ku': None, 'value': 101.2}
        with self.assertRaises(ValueError):
            self.fetch([row, dict(row, value=112.2)])
