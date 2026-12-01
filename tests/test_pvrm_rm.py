import json
import unittest
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal

from src.finance.pvrm_rm import calculate, market_regime, relative_performance, save_index
from src.data.storage import connect, save_neo, save_ssi

DAY = date(2026, 11, 20)
DATES = [(DAY-timedelta(days=i)).isoformat() for i in range(32)
         if (DAY-timedelta(days=i)).weekday()<5][:21]
TARGET = DATES[0]


def neo(day=TARGET, close='150'):
    return 'NEO_REST', 200, json.dumps({'date':day,'close':close}), None


class RMTests(unittest.TestCase):
    def test_relative_uses_aligned_sessions(self):
        index = dict.fromkeys(DATES, '100')
        index[TARGET] = '120'
        stock = dict.fromkeys(DATES[1:], '100')
        result = relative_performance(TARGET, neo(), stock, index)
        self.assertEqual(Decimal(result['r20_pp']), Decimal('30'))
        self.assertEqual(result['reference_date'], DATES[-1])

    def test_m_three_states_and_missing_target(self):
        index = dict.fromkeys(DATES, '100')
        for value, status, ma in [('100','NEUTRAL','100'), ('120','POSITIVE','101'), ('80','CAUTIOUS','99')]:
            index[TARGET] = value
            r = market_regime(TARGET, index)
            self.assertEqual((r['status'], r['ma20']), (status, ma))
        del index[TARGET]
        self.assertEqual(market_regime(TARGET,index)['status'], 'INSUFFICIENT_DATA')

    def test_missing_misaligned_or_zero(self):
        index = dict.fromkeys(DATES, '100')
        stock = dict.fromkeys(DATES[1:], '100')
        for observation, h, benchmark in (
            (neo(DATES[1]),stock,index), (neo(close='0'),stock,index),
            (neo(),stock,dict(list(index.items())[:-1])),
            (neo(),dict(list(stock.items())[1:]),index),
            (neo(),stock,{**index,TARGET:'0'}),
        ):
            self.assertEqual(relative_performance(TARGET,observation,h,benchmark)['status'], 'INSUFFICIENT_DATA')

    def test_storage_deduplicates_and_preserves_pv(self):
        with closing(connect(':memory:')) as c:
            bars = [{'date':d,'close':'100'} for d in DATES]
            save_index(c,bars,'first')
            save_index(c,bars,'second')
            with c:
                c.execute('INSERT INTO scans VALUES (?,?,?,?,?,?,?)',
                          ('scan','start','end','HOSE','["HPG"]',TARGET,'OK'))
                c.execute('INSERT INTO ns_results VALUES (?,?,?,?,?)',('scan','HPG','at','1.5','{}'))
                save_neo(c,'scan','stockDetail','HPG','a','b',200,{},json.loads(neo()[2]),None)
            save_ssi(c,'HPG',[dict(date=d,open='100',high='100',low='100',close='100',volume='1',value='100')
                              for d in DATES[1:]],'test')
            self.assertEqual(calculate(c,'scan')[1], {'OK':1})
            calculate(c,'scan')
            for table,count in [('index_daily_closes',21),('pvrm_market_results',1),('pvrm_relative_results',1)]:
                self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone()[0],count)
            self.assertEqual(c.execute('SELECT * FROM ns_results').fetchall(), [('scan','HPG','at','1.5','{}')])
