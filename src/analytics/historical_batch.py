"""Run append-only SSI_ONLY monthly batches with durable per-session checkpoints."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import sqlite3
from time import monotonic

from src.data.paths import RESEARCH_DB
from src.analytics.historical_scan import SOURCE, calculations, universe
from src.finance.alert_ns import DEFAULT_THRESHOLD
from src.finance.pvrm_rm import VERSION
from src.neo_api.sources import stamp
from src.data.storage import connect

INPUTS = ('ssi_ohlcv', 'index_daily_closes', 'neo_observations',
          'ssi_backfill_windows', 'ssi_backfill_issues')
OUTPUTS = ('scans', 'historical_scans', 'ns_results', 'pvrm_relative_results',
           'pvrm_market_results')
BEGIN, END = '2021-01-01', '2026-11-20'
STATE = """
CREATE TABLE IF NOT EXISTS batch_manifest (
    id INTEGER PRIMARY KEY CHECK(id=1), manifest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS batch_days (
    day TEXT PRIMARY KEY, scan_id TEXT, outcome TEXT NOT NULL,
    metrics TEXT NOT NULL, verified_at TEXT NOT NULL
);
"""


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def fingerprint(conn, tables, prefixes=None):
    result = {}
    for table in tables:
        count = prefixes[table][0] if prefixes else conn.execute(
            f'SELECT count(*) FROM {table}').fetchone()[0]
        rows = conn.execute(f'SELECT * FROM {table} ORDER BY rowid LIMIT ?', (count,))
        digest = sha256()
        for row in rows:
            digest.update((json.dumps(row, ensure_ascii=False) + '\n').encode('utf8'))
        result[table] = [count, digest.hexdigest()]
    return result


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)


def days_for(conn, symbols):
    days = {d for (d,) in conn.execute("""SELECT trading_date FROM index_daily_closes
        WHERE index_code='VNINDEX' AND source=? AND trading_date BETWEEN ? AND ?""",
        (SOURCE, BEGIN, END))}
    days.update(d for s,d in conn.execute("""SELECT DISTINCT symbol,trading_date FROM ssi_ohlcv
        WHERE source=? AND trading_date BETWEEN ? AND ?""", (SOURCE, BEGIN, END)) if s in symbols)
    return sorted(days)


def manifest(conn, symbols, effective, backup):
    file = Path(__file__)
    finance = file.resolve().parents[1] / 'finance'
    code = [file, file.with_name('historical_scan.py'), finance / 'alert_ns.py', finance / 'pvrm_rm.py']
    observed = days_for(conn, set(symbols))
    return dict(backup=str(backup.resolve()), symbols=list(symbols), effective=effective,
                days=observed, inputs=fingerprint(conn, INPUTS),
                code={p.name:sha256(p.read_bytes()).hexdigest() for p in code})


def init(conn, backup, symbols, effective):
    conn.executescript(STATE)
    current = manifest(conn, symbols, effective, backup)
    prior = conn.execute('SELECT manifest FROM batch_manifest WHERE id=1').fetchone()
    if prior:
        saved = json.loads(prior[0])
        baseline = saved.pop('baseline')
        require(saved == current, 'INPUT_OR_CODE_CHANGED: reconcile before resuming')
    else:
        require(backup.is_file(), 'BACKUP_REQUIRED')
        with closing(readonly(backup)) as source:
            require(source.execute('PRAGMA integrity_check').fetchone()==('ok',), 'BACKUP_INTEGRITY')
            require(fingerprint(source, INPUTS)==current['inputs'], 'BACKUP_INPUT_MISMATCH')
            baseline = fingerprint(source, OUTPUTS)
            require(baseline==fingerprint(conn, OUTPUTS), 'BACKUP_OUTPUT_MISMATCH')
        with conn:
            conn.execute('INSERT INTO batch_manifest VALUES (1,?)',
                         (json.dumps({**current,'baseline':baseline}),))
    require(fingerprint(conn, OUTPUTS, baseline)==baseline, 'VERIFIED_BASELINE_CHANGED')
    return current,baseline


def read_scan(conn, key, day, symbols):
    row = conn.execute('SELECT target_date,symbols FROM scans WHERE scan_id=?',(key,)).fetchone()
    require(row is not None and row[0]==day and set(json.loads(row[1]))==set(symbols),
            f'SCAN_METADATA_MISMATCH:{key}')
    pair = []
    for table in ('ns_results','pvrm_relative_results'):
        version = ' AND version=?' if table=='pvrm_relative_results' else ''
        args = (key,VERSION) if version else (key,)
        result = {s:json.loads(raw) for s,raw in conn.execute(
            f'SELECT symbol,result FROM {table} WHERE scan_id=?{version}',args)}
        require(set(result)==set(symbols), f'SCAN_SYMBOLS_MISMATCH:{key}:{table}')
        pair.append(result)
    row = conn.execute('SELECT result FROM pvrm_market_results WHERE scan_id=? AND version=?',
                       (key,VERSION)).fetchone()
    require(row is not None, f'MISSING_MARKET:{key}')
    market = json.loads(row[0])
    require(market.get('date')==day and all(r.get('date')==day for r in pair[1].values()), f'DATE_MISMATCH:{key}')
    return market,*pair


def metrics(market,pv,relative):
    enough = sum(pv[s]['status']==relative[s]['status']=='OK' and
                 market['status']!='INSUFFICIENT_DATA' for s in pv)
    missing = {}
    for symbol in pv:
        reasons = {}
        for name, value in (('P/V',pv[symbol]),('R',relative[symbol]),('M',market)):
            if value['status'] in ('INSUFFICIENT_DATA','INVALID_DATA'):
                reasons[name] = value['reason']
        if reasons:
            missing[symbol]=reasons
    return dict(eligible=enough, missing=missing, P=sum(r['n'] is True for r in pv.values()),
                V=sum(r['s'] is True for r in pv.values()),
                both=sum(r['n'] is True and r['s'] is True for r in pv.values()),
                M=market['status'])


def insert(conn,key,day,symbols,effective,market,pv,relative,eligible):
    at=stamp()
    conn.execute('INSERT INTO scans VALUES (?,?,?,?,?,?,?)',
                 (key,at,at,'HOSE',json.dumps(symbols),day,'OK' if eligible==len(symbols) else 'PARTIAL'))
    conn.execute('INSERT INTO historical_scans VALUES (?,?,?)',(key,effective,'SSI_ONLY'))
    conn.executemany('INSERT INTO ns_results VALUES (?,?,?,?,?)',
                     ((key,s,at,DEFAULT_THRESHOLD,json.dumps(pv[s])) for s in symbols))
    conn.executemany('INSERT INTO pvrm_relative_results VALUES (?,?,?,?,?)',
                     ((key,s,VERSION,at,json.dumps(relative[s])) for s in symbols))
    conn.execute('INSERT INTO pvrm_market_results VALUES (?,?,?,?)',(key,VERSION,at,json.dumps(market)))


def existing_scans(conn, days, symbols):
    found={}
    for key,day,source,raw in conn.execute("""SELECT s.scan_id,s.target_date,h.source,s.symbols
        FROM scans s LEFT JOIN historical_scans h USING(scan_id)
        WHERE EXISTS (SELECT 1 FROM ns_results r WHERE r.scan_id=s.scan_id)"""):
        if day in days and set(json.loads(raw))==set(symbols):
            require(day not in found, f'DUPLICATE_SCAN:{day}')
            if key.startswith('SSI_ONLY:'):
                require(source=='SSI_ONLY', f'SOURCE_MISMATCH:{key}')
            found[day]=key
    return found


def run(conn,backup,first,stop):
    symbols,effective=universe()
    version=conn.execute('PRAGMA data_version').fetchone()[0]
    current,baseline=init(conn,backup,symbols,effective)
    all_days=set(current['days'])
    selected=[d for d in current['days'] if first<=d<=stop]
    existing=existing_scans(conn,all_days,symbols)
    known={d:(key,o,json.loads(raw)) for d,key,o,raw in conn.execute(
        'SELECT day,scan_id,outcome,metrics FROM batch_days')}
    require(set(known)<=all_days, 'CHECKPOINT_OUTSIDE_CALENDAR')
    for d,(key,outcome,summary) in known.items():
        require(existing.get(d)==key, f'CHECKPOINT_SCAN_MISMATCH:{d}')
        if key:
            require(metrics(*read_scan(conn,key,d,symbols))==summary, f'CHECKPOINT_METRIC_MISMATCH:{d}')
        else:
            require(outcome=='ZERO' and summary['eligible']==0 and len(summary['missing'])==len(symbols),
                    f'CHECKPOINT_ZERO_MISMATCH:{d}')
    original_ids={key for (key,) in conn.execute('SELECT scan_id FROM scans ORDER BY rowid LIMIT ?', (baseline['scans'][0],))}
    pending=set(selected)-known.keys()
    computed_days={d for d in pending if existing.get(d) not in original_ids}
    calculated=calculations(conn,symbols,first,stop,targets=computed_days)
    for month,group in groupby(selected,key=lambda d:d[:7]):
        batch=list(group)
        counts=Counter()
        for day in batch:
            if day in known:
                counts['resumed']+=1
                continue
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                require(conn.execute('PRAGMA data_version').fetchone()[0]==version, 'DATABASE_CHANGED_DURING_RUN')
                key=existing.get(day)
                if key:
                    current_result=read_scan(conn,key,day,symbols)
                    summary=metrics(*current_result)
                    outcome='EXISTING'
                    if key not in original_ids:
                        actual,m,pv,rr=next(calculated)
                        require(actual==day and current_result==(json.loads(json.dumps(m)),pv,rr),
                                f'UNVERIFIED_PREVIOUS_COMMIT_MISMATCH:{day}')
                        outcome='RECOVERED'
                else:
                    actual,m,pv,rr=next(calculated)
                    require(actual==day, f'CALENDAR_MISMATCH:{day}')
                    current_result=(json.loads(json.dumps(m)),pv,rr)
                    summary=metrics(*current_result)
                    outcome='ZERO'
                    if summary['eligible']:
                        key=f'SSI_ONLY:{effective}:{day}'
                        insert(conn,key,day,symbols,effective,m,pv,rr,summary['eligible'])
                        require(read_scan(conn,key,day,symbols)==current_result, f'WRITE_MISMATCH:{day}')
                        outcome='WRITTEN'
            # Commit scan first. A restart verifies and adopts a scan left without a checkpoint.
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                require(conn.execute('PRAGMA data_version').fetchone()[0]==version, 'DATABASE_CHANGED_DURING_RUN')
                if key:
                    require(read_scan(conn,key,day,symbols)==current_result, f'POST_COMMIT_MISMATCH:{day}')
                conn.execute('INSERT INTO batch_days VALUES (?,?,?,?,?)',
                             (day,key,outcome,json.dumps(summary),stamp()))
            counts[outcome]+=1
        committed=conn.execute('SELECT count(*) FROM batch_days WHERE day BETWEEN ? AND ?',
                               (batch[0],batch[-1])).fetchone()[0]
        require(committed==len(batch), f'MONTH_CHECKPOINT_MISMATCH:{month}')
        require(fingerprint(conn, OUTPUTS, baseline)==baseline, f'BASELINE_CHANGED:{month}')
        require(conn.execute('PRAGMA data_version').fetchone()[0]==version, 'DATABASE_CHANGED_DURING_RUN')
        print(json.dumps(dict(month=month,expected=len(batch),verified=committed,**counts)),flush=True)
    require(set(existing_scans(conn,all_days,symbols)) <= (set(existing) | set(selected)), 'UNEXPECTED_SCAN_DATE')
    require(next(calculated,None) is None,'UNEXPECTED_EXTRA_CALCULATION')
    require(fingerprint(conn,INPUTS)==current['inputs'],'FINAL_INPUT_MISMATCH')
    require(conn.execute('PRAGMA data_version').fetchone()[0]==version, 'DATABASE_CHANGED_DURING_RUN')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup',type=Path,required=True)
    parser.add_argument('--from',dest='first',default=BEGIN,type=lambda s:date.fromisoformat(s).isoformat())
    parser.add_argument('--through',default=END,type=lambda s:date.fromisoformat(s).isoformat())
    parser.add_argument('--db',type=Path,default=RESEARCH_DB)
    args=parser.parse_args()
    require(BEGIN<=args.first<=args.through<=END,'DATE_OUTSIDE_POLICY')
    began=monotonic()
    with closing(connect(args.db)) as conn:
        run(conn,args.backup,args.first,args.through)
    print(json.dumps(dict(elapsed_seconds=round(monotonic()-began,2))),flush=True)


if __name__=='__main__':
    main()
