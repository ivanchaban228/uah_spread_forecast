import unittest
import pandas as pd
from macro_integration import publication_gated_features, attach_macro_to_features

class PublicationGateTests(unittest.TestCase):
    def loader(self, source, currency, end):
        if source != 'cpi':
            return pd.DataFrame(columns=['date','value','published_at'])
        return pd.DataFrame({'date':['2024-01-01','2024-02-01'], 'value':[100,102],
                             'published_at':['2024-01-15','2024-02-15']})
    def test_no_same_day_leakage(self):
        days=pd.to_datetime(['2024-01-14','2024-01-15','2024-01-16','2024-02-15','2024-02-16'])
        got,audit=publication_gated_features(days,'USD',source_loader=self.loader)
        self.assertTrue(pd.isna(got.loc[0,'macro_cpi']))
        self.assertTrue(pd.isna(got.loc[1,'macro_cpi']))
        self.assertEqual(got.loc[2,'macro_cpi'],100)
        self.assertEqual(got.loc[3,'macro_cpi'],100)
        self.assertEqual(got.loc[4,'macro_cpi'],102)
        self.assertEqual(int(audit.loc[audit.source=='cpi','available_on_test_dates'].iloc[0]),3)
    def test_no_unverified_macro(self):
        dates=pd.DataFrame({'date':pd.date_range('2024-01-01',periods=5), 'spread':[1]*5})
        out,audit,used=attach_macro_to_features(dates,'USD',source_loader=self.loader)
        self.assertEqual(used,[])
        self.assertNotIn('macro_cpi',out.columns)
    def test_future_release_not_available(self):
        def loader(source,currency,end):
            if source=='reserves':
                return pd.DataFrame({'date':['2024-01-01'],'value':[1.0],'published_at':['2024-03-01']})
            return pd.DataFrame(columns=['date','value','published_at'])
        got,_=publication_gated_features(pd.to_datetime(['2024-02-20']), 'USD',source_loader=loader)
        self.assertTrue(pd.isna(got.loc[0,'macro_reserves']))

if __name__=='__main__': unittest.main()
