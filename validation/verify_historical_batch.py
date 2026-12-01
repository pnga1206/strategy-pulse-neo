import json
import sys
from contextlib import closing
from decimal import Decimal as D,localcontext
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.analytics.historical_batch import readonly, fingerprint, INPUTS, OUTPUTS, existing_scans, read_scan, metrics
from src.analytics.historical_scan import universe

def inspect(pilot):
    with closing(readonly(Path(__file__).resolve().parents[1] / 'strategy_pulse.sqlite3')) as c:
        manifest=json.loads(c.execute('SELECT manifest FROM batch_manifest').fetchone()[0])
        assert manifest['inputs']==fingerprint(c,INPUTS)
        assert manifest['baseline']==fingerprint(c,OUTPUTS,manifest['baseline'])
        symbols,_=universe()
        days=manifest['days']
        found=existing_scans(c,set(days),symbols)
        states={d:(key,outcome,json.loads(summary)) for d,key,outcome,summary in c.execute(
            'SELECT day,scan_id,outcome,metrics FROM batch_days ORDER BY day')}
        target=[d for d in days if d.startswith('2021-02')] if pilot else days
        assert list(states)==target
        for d,(key,outcome,saved) in states.items():
            assert found.get(d)==key
            if key:
                assert metrics(*read_scan(c,key,d,symbols))==saved
            else:
                assert outcome=='ZERO' and saved['eligible']==0 and len(saved['missing'])==100
        if not pilot:
            new=c.execute('SELECT scan_id,target_date FROM scans ORDER BY rowid LIMIT -1 OFFSET ?',
                          (manifest['baseline']['scans'][0],)).fetchall()
            assert len(new)==len({d for _,d in new})
            assert all(d in states and states[d][0]==key for key,d in new)
        stock={s:{} for s in symbols}
        for s,d,h,cl,v in c.execute("SELECT symbol,trading_date,high,close,volume FROM ssi_ohlcv WHERE source='SSI_REST'"):
            if s in stock: stock[s][d]=tuple(map(D,(h,cl,v)))
        idx={d:D(cl) for d,cl in c.execute("SELECT trading_date,close FROM index_daily_closes WHERE source='SSI_REST' AND index_code='VNINDEX'")}
        strat=[]
        matched=0
        for y in sorted({d[:4] for d in target}):
            options=[d for d in target if d[:4]==y and states[d][0] and states[d][0].startswith('SSI_ONLY:')]
            for day in (options[0],options[len(options)//2],options[-1]):
                i=days.index(day)
                refs=days[i-20:i]
                full=refs+[day]
                m,pv,rr=read_scan(c,states[day][0],day,symbols)
                m_days=full[1:]
                with localcontext() as ctx:
                    ctx.prec=80
                    if all(d in idx for d in m_days):
                        ma=sum(idx[d] for d in m_days)/20
                        state='POSITIVE' if idx[day]>ma else 'CAUTIOUS' if idx[day]<ma else 'NEUTRAL'
                        assert (m['status'],D(m['ma20']))==(state,ma)
                    else: assert m['status']=='INSUFFICIENT_DATA'
                    for s,bars in stock.items():
                        aligned=all(d in bars for d in full)
                        p_ok=aligned and sum(bars[d][2] for d in refs)>0
                        assert (pv[s]['status']=='OK')==p_ok,(day,s,'PV')
                        if p_ok:
                            h=max(bars[d][0] for d in refs)
                            rv=bars[day][2]/(sum(bars[d][2] for d in refs)/20)
                            assert (pv[s]['n'],pv[s]['s'])==(bars[day][1]>h,rv>=D('1.5'))
                            assert D(pv[s]['previous_20d_high'])==h and abs(D(pv[s]['rvol20'])-rv)<D('1e-45')
                        r_ok=aligned and all(d in idx for d in full)
                        assert (rr[s]['status']=='OK')==r_ok,(day,s,'R')
                        if r_ok:
                            r=100*(bars[day][1]/bars[refs[0]][1]-idx[day]/idx[refs[0]])
                            assert rr[s]['reference_date']==refs[0] and abs(r-D(rr[s]['r20_pp']))<D('1e-45')
                        matched+=1
                strat.append(day)
        print(json.dumps(dict(dates=strat,passed_pairs=matched,checkpoints=len(states),pilot=pilot)))

if __name__=='__main__':
    import argparse
    cli = argparse.ArgumentParser(description='Read-only stratified historical PVRM verification.')
    cli.add_argument('--pilot', action='store_true')
    inspect(cli.parse_args().pilot)
