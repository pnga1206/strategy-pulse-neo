"""Sanitized SSI connectivity and historical range probes. Never writes SQLite."""
import argparse
from datetime import date
import json
from pathlib import Path
import sqlite3

import requests
from urllib.parse import urlsplit
from dotenv import load_dotenv
import os

from sources import SSI, SourceError, ssi_headers, ssi_history


def emit(**facts):
    print(json.dumps(facts), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Request a Market Data token and sample daily bars.')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    load_dotenv(root / '.env')
    proxies = requests.utils.get_environ_proxies(SSI)
    selected = proxies.get('https') or proxies.get('all')
    emit(stage='configuration', proxy_selected=bool(selected),
         proxy_loopback=urlsplit(selected).hostname in ('127.0.0.1', 'localhost', '::1') if selected else False,
         variables={k: bool(os.getenv(k) or os.getenv(k.lower())) for k in
                    ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','SSI_API_KEY','SSI_API_SECRET')})
    if not args.live:
        return
    try:
        with requests.Session() as session:
            headers = ssi_headers(session)
            emit(stage='auth', http=200)
            path = root / 'strategy_pulse.sqlite3'
            with sqlite3.connect(path.as_uri()+'?mode=ro', uri=True) as conn:
                for symbol in ('HPG', 'VNINDEX'):
                    for first, last in (('2026-10-01','2026-11-20'), ('2021-01-01','2021-03-31'),
                                        ('2018-01-01','2018-03-31'), ('2015-01-01','2015-03-31')):
                        bars = ssi_history(session, symbol, date.fromisoformat(first),
                                           date.fromisoformat(last), headers=headers, attempts=3)
                        sql = ('SELECT trading_date,close,NULL FROM index_daily_closes WHERE index_code=?'
                               if symbol == 'VNINDEX' else
                               'SELECT trading_date,close,volume FROM ssi_ohlcv WHERE symbol=?')
                        local = {d: (c,v) for d,c,v in conn.execute(sql, (symbol,))}
                        from decimal import Decimal
                        shared = [bar for bar in bars if bar['date'] in local]
                        differences = sum(Decimal(bar['close']) != Decimal(local[bar['date']][0]) or
                                          (symbol != 'VNINDEX' and
                                           Decimal(bar['volume']) != Decimal(local[bar['date']][1]))
                                          for bar in shared)
                        emit(stage='ohlc', http=200, symbol=symbol, requested=[first,last],
                             records=len(bars), first=bars[0]['date'] if bars else None,
                             last=bars[-1]['date'] if bars else None, overlap=len(shared),
                             differing=differences)
    except SourceError as exc:
        emit(stage='ssi_error', code=exc.code, http=exc.http, detail=exc.detail)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
