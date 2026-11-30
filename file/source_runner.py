# -*- coding: utf-8 -*-
import sys, traceback
from download import official, privat, eurusd
from extra_sources import key_rate
functions={'usd_nbu.csv':official,'cash_usd_privat.csv':privat,'eur_usd.csv':eurusd,'key_rate_nbu.csv':key_rate}
try:
 fn=functions[sys.argv[1]]
 print('Підключення до джерела...',flush=True)
 result=fn(sys.argv[2],sys.argv[3])
 print('Успішно:',result,flush=True)
except Exception:
 traceback.print_exc();sys.exit(1)
