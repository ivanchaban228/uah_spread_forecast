import unittest
import pandas as pd
from release_audit import release_readiness

class ReleaseAuditTests(unittest.TestCase):
    def test_missing_publications_are_not_counted_as_verified(self):
        def fake(source, currency, start, end):
            if source != 'reserves':
                return pd.DataFrame(columns=['date','value','published_at'])
            return pd.DataFrame({'date':['2026-01-01','2026-02-01'],
                                 'value':[40000,41000], 'published_at':[None,None]})
        a=release_readiness('2026-01-01','2026-02-28',loader=fake)
        row=a[a['Показник']=='reserves'].iloc[0]
        self.assertEqual(row['Записів'],2)
        self.assertEqual(row['З датою в SQLite'],0)
        self.assertEqual(row['Код'],'USD')
        self.assertIn('Не допускати',row['Статус для PIT'])

if __name__=='__main__': unittest.main()
