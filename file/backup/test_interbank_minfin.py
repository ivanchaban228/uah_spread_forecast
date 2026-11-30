import unittest
from datetime import date
from unittest.mock import Mock
from interbank_minfin import parse_quotes, fetch_interbank
HTML='''<html><h2>Котирування міжбанківського валютного ринку України</h2><table><tr><th>Валюта</th><th>Назва</th><th>Купівля</th><th>Зміна</th><th>Продаж</th><th>Зміна</th></tr><tr><td>USD</td><td>долар США</td><td>44,8900</td><td>-0,04</td><td>44,9200</td><td>-0,04</td></tr></table></html>'''
class Tests(unittest.TestCase):
 def test_parse(self):self.assertEqual(parse_quotes(HTML),(44.89,44.92))
 def test_fetch(self):
  session=Mock(); session.get.return_value.text=HTML
  df=fetch_interbank(date(2026,10,9),date(2026,10,9),session=session,workers=1)
  self.assertAlmostEqual(df.iloc[0]['value'],44.905)
  self.assertTrue(df.published_at.isna().all())
 def test_no_unrelated_rate(self):
  with self.assertRaises(ValueError):parse_quotes('<table><tr><td>USD</td><td>45,5931</td></tr></table>')
if __name__=='__main__':unittest.main()
