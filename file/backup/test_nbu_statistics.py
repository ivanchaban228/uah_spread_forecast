from datetime import date
import unittest
from unittest.mock import Mock
from nbu_statistics import fetch_block, extract_verified_series

class NBUStatisticsTests(unittest.TestCase):
    def test_query_uses_documented_parameters(self):
        r = Mock(); r.json.return_value = []
        client = Mock(); client.get.return_value = r
        fetch_block('reserves', date(2023,1,1), date(2023,12,31), session=client)
        self.assertEqual(client.get.call_args.kwargs['params']['period'], 'm')
        self.assertEqual(client.get.call_args.kwargs['params']['start'], '20230101')
    def test_rejects_ambiguous_mapping(self):
        with self.assertRaises(ValueError):
            extract_verified_series([{'date':'2023-01-01','value':3}],value_field='value',date_field='date',dimensions={},expected_frequency='m')
    def test_filters_exact_dimension_and_no_fabricated_publication(self):
        payload=[{'date':'2023-01-01','value':1,'type':'A'}, {'date':'2023-01-01','value':2,'type':'B'}]
        frame=extract_verified_series(payload,value_field='value',date_field='date',dimensions={'type':'A'},expected_frequency='m')
        self.assertEqual(len(frame),1)
        self.assertTrue(frame.published_at.isna().all())
    def test_rejects_duplicates(self):
        payload=[{'date':'2023-01-01','value':1,'type':'A'}, {'date':'2023-01-01','value':2,'type':'A'}]
        with self.assertRaises(ValueError):
            extract_verified_series(payload,value_field='value',date_field='date',dimensions={'type':'A'},expected_frequency='m')
if __name__ == '__main__':unittest.main()

class NBUAdditionalSafetyTests(unittest.TestCase):
    def test_rejects_non_finite(self):
        with self.assertRaises(ValueError):
            extract_verified_series([{'date':'2024-01-01','value':'NaN','kind':'A'}], value_field='value',date_field='date',dimensions={'kind':'A'},expected_frequency='m')
    def test_rejects_two_monthly_rows_same_month(self):
        with self.assertRaises(ValueError):
            extract_verified_series([{'date':'2024-01-01','value':1,'kind':'A'},{'date':'2024-01-20','value':2,'kind':'A'}],value_field='value',date_field='date',dimensions={'kind':'A'},expected_frequency='m')
    def test_rejects_missing_field(self):
        with self.assertRaises(ValueError):
            extract_verified_series([{'date':'2024-01-01','kind':'A'}],value_field='value',date_field='date',dimensions={'kind':'A'},expected_frequency='m')
