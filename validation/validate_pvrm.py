"""Independent, read-only PVRM-1.0 financial validation."""
import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path

VERSION = 'PVRM-1.0'
V = Fraction(3, 2)
PRICE_MARGIN = 100  # VND/share, inclusive; diagnostics only
RVOL_MARGIN = Fraction(1, 10)  # multiple, inclusive; diagnostics only
RIGHTS = {
    'TCB': ('2026-10-29', 'Co tuc co phieu 50%', 'https://staticfile.hsx.vn/Uploads/UploadDocuments/2507504/20261023%20-%20TCB%20-%20TB%20NDKCC%20phat%20hanh%20CP%20de%20tra%20co%20tuc.pdf'),
    'PC1': ('2026-11-04', 'Co tuc co phieu 15%', 'https://staticfile.hsx.vn/Uploads/UploadDocuments/2507499/20261023%20-%20PC1%20-%20TB%202103%20phat%20hanh%20CP%20de%20tra%20co%20tuc%20nam%202025.pdf'),
    'VNM': ('2026-11-11', 'Co tuc tien mat 2500 VND/cp', 'https://staticfile.hsx.vn/Uploads/UploadDocuments/2510446/20261102%20-%20VNM%20-%20Thong%20bao%202143%20tra%20co%20tuc%20bang%20tien.pdf'),
}


class InvalidEvidence(ValueError):
    pass


def number(value, positive=False, integral=False):
    try:
        value = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise InvalidEvidence('INVALID_NUMBER') from None
    if not value.is_finite() or value < 0 or (positive and not value):
        raise InvalidEvidence('INVALID_NUMBER')
    n = Fraction(value)
    if integral and n.denominator != 1:
        raise InvalidEvidence('FRACTIONAL_VOLUME')
    return n


def trading_day(value):
    try:
        if '/' in value:
            return datetime.strptime(value, '%d/%m/%Y').date()
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (ValueError, TypeError):
        pass
    raise InvalidEvidence('INVALID_TRADING_DATE')


def as_text(value):
    if not isinstance(value, Fraction):
        return value
    with localcontext() as ctx:
        ctx.prec = 90
        return str(Decimal(value.numerator) / Decimal(value.denominator))


def compare_num(exact, saved, precision=None):
    if exact is None or saved is None:
        return 'MISSING_DATA'
    try:
        value = Fraction(Decimal(str(saved)))
    except (ValueError, InvalidOperation, OverflowError):
        return 'INVALID_DATA'
    delta = abs(exact - value)
    if not delta:
        return 'EXACT'
    if precision and delta <= max(abs(exact), 1) / 10**precision:
        return 'ROUNDING_ONLY'
    return 'ARITHMETIC_MISMATCH'


def combine(*checks):
    order = ('INVALID_DATA', 'MISSING_DATA', 'REFERENCE_DATE_MISMATCH',
             'ARITHMETIC_MISMATCH', 'ROUNDING_ONLY', 'EXACT')
    return next(status for status in order if status in checks)


def compare_flag(exact, saved):
    if exact is None or saved is None:
        return 'MISSING_DATA'
    if type(saved) is not bool:
        return 'INVALID_DATA'
    return 'EXACT' if exact == saved else 'ARITHMETIC_MISMATCH'


def compare_date(exact, saved):
    if not exact or not saved:
        return 'MISSING_DATA'
    return 'EXACT' if exact == saved else 'REFERENCE_DATE_MISMATCH'


def object_json(raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise InvalidEvidence('INVALID_JSON_OBJECT')
    return data


def map_unique(rows):
    result = {}
    for key, *data in rows:
        if key in result:
            raise InvalidEvidence('DUPLICATE_KEY')
        result[key] = data
    return result


def check_market(target, index, saved):
    dates = sorted(index, reverse=True)[:20]
    if len(dates) != 20 or dates[0] != target:
        return {'comparison': 'MISSING_DATA', 'reason': 'MISSING_INDEX_20_OR_TARGET'}
    try:
        closes = [number(index[d][0], positive=True) for d in dates]
        for day in dates:
            if trading_day(day).weekday() >= 5:
                raise InvalidEvidence('INVALID_INDEX_SESSION')
    except InvalidEvidence as exc:
        return {'comparison': 'INVALID_DATA', 'reason': str(exc)}
    close = closes[0]
    average = sum(closes) / 20
    state = 'POSITIVE' if close > average else 'CAUTIOUS' if close < average else 'NEUTRAL'
    dates_match = combine(compare_date(target, saved.get('date')),
                          compare_date(dates[-1], saved.get('window_start')),
                          compare_date(target, saved.get('window_end')))
    if saved.get('window_dates') != dates:
        dates_match = 'REFERENCE_DATE_MISMATCH' if saved.get('window_dates') else 'MISSING_DATA'
    comparison = combine(dates_match, compare_num(close, saved.get('close')),
                         compare_num(average, saved.get('ma20')),
                         'EXACT' if state == saved.get('status') else 'ARITHMETIC_MISMATCH')
    return {'comparison': comparison, 'state': state, 'saved_state': saved.get('status'),
            'close': as_text(close), 'saved_close': saved.get('close'), 'ma20': as_text(average),
            'saved_ma20': saved.get('ma20'), 'first_date': dates[-1], 'last_date': dates[0]}


def check_symbol(symbol, target, neo, stock, index, pv, r):
    out = {'symbol': symbol, 'pv_input_status': 'MISSING_DATA', 'r_input_status': 'MISSING_DATA',
           'p_comparison': 'MISSING_DATA', 'v_comparison': 'MISSING_DATA', 'r_comparison': 'MISSING_DATA',
           'pv_saved_status': pv.get('status'), 'r_saved_status': r.get('status'),
           'p_saved': pv.get('n'), 'v_saved': pv.get('s'), 'r20_saved': r.get('r20_pp'),
           'saved_rvol': pv.get('rvol20'), 'saved_h20': pv.get('previous_20d_high'),
           'saved_average_volume': pv.get('average_20d_volume'), 'saved_threshold': pv.get('threshold'),
           'saved_reference_date': r.get('reference_date'),
           'saved_pv_first': pv.get('window_start'), 'saved_pv_last': pv.get('window_end'),
           'saved_r_date': r.get('date')}
    if neo is None:
        out['input_reason'] = 'MISSING_NEO_STOCK_DETAIL'
        return out
    try:
        http, error, source, raw_json, norm_json = neo
        if http != 200 or error or source != 'NEO_REST':
            raise InvalidEvidence('INVALID_NEO_STATUS')
        raw, normalized = object_json(raw_json), object_json(norm_json)
        if raw.get('marketCode') != 'HOSE' or raw.get('symbol') != symbol:
            raise InvalidEvidence('NEO_IDENTITY_MISMATCH')
        if 'tradingDate' not in raw:
            out['input_reason'] = 'MISSING_NEO_TRADING_DATE'
            return out
        if trading_day(raw['tradingDate']).isoformat() != target or normalized.get('date') != target:
            out.update(input_reason='NEO_TARGET_DATE_MISMATCH', p_comparison='REFERENCE_DATE_MISMATCH',
                       v_comparison='REFERENCE_DATE_MISMATCH', r_comparison='REFERENCE_DATE_MISMATCH',
                       pv_input_status='INVALID_DATA', r_input_status='INVALID_DATA')
            return out
        if raw.get('closePrice') is None or raw.get('totalTradingVolume') is None:
            out['input_reason'] = 'MISSING_NEO_CLOSE_OR_VOLUME'
            return out
        close = number(raw['closePrice'], positive=True)
        volume = number(raw['totalTradingVolume'], integral=True)
        if close != number(normalized.get('close'), positive=True) or volume != number(normalized.get('volume'), integral=True):
            raise InvalidEvidence('NEO_RAW_NORMALIZED_MISMATCH')
    except (ValueError, TypeError) as exc:
        out.update(pv_input_status='INVALID_DATA', r_input_status='INVALID_DATA',
                   p_comparison='INVALID_DATA', v_comparison='INVALID_DATA', r_comparison='INVALID_DATA',
                   input_reason=str(exc) if isinstance(exc, InvalidEvidence) else 'INVALID_NEO_PAYLOAD')
        return out

    out.update(neo_date=target, close=close, volume=volume)
    window = sorted(stock, reverse=True)[:20]
    if len(window) != 20:
        out['input_reason'] = 'MISSING_20_SSI_SESSIONS'
    else:
        try:
            if any(trading_day(d).weekday() >= 5 for d in window):
                raise InvalidEvidence('INVALID_STOCK_SESSION')
            high = max(number(stock[d][0], positive=True) for d in window)
            average_volume = sum(number(stock[d][2], integral=True) for d in window) / 20
            if not average_volume:
                raise InvalidEvidence('ZERO_SSI_AVERAGE_VOLUME')
        except InvalidEvidence as exc:
            out.update(pv_input_status='INVALID_DATA', p_comparison='INVALID_DATA',
                       v_comparison='INVALID_DATA', input_reason=str(exc))
        else:
            rvol = volume / average_volume
            p_flag, v_flag = close > high, rvol >= V
            days = combine(compare_date(window[-1], pv.get('window_start')),
                           compare_date(window[0], pv.get('window_end')))
            out.update(pv_input_status='OK', h20=high, average_volume=average_volume,
                       rvol20=rvol, p=p_flag, v=v_flag, close_minus_h20=close-high,
                       rvol_minus_threshold=rvol-V, pv_first=window[-1], pv_last=window[0],
                       p_comparison=combine(days, compare_flag(p_flag, pv.get('n')),
                                            compare_num(high, pv.get('previous_20d_high')),
                                            compare_num(close, pv.get('close'))),
                       v_comparison=combine(days, compare_flag(v_flag, pv.get('s')),
                                            compare_num(average_volume, pv.get('average_20d_volume')),
                                            compare_num(volume, pv.get('volume')),
                                            compare_num(V, pv.get('threshold')),
                                            compare_num(rvol, pv.get('rvol20'), 75)))
    benchmark = sorted(index, reverse=True)[:21]
    if len(benchmark) != 21 or benchmark[0] != target or not set(benchmark[1:]) <= stock.keys():
        out['r_reason'] = 'MISSING_ALIGNED_21_SESSIONS'
        return out
    try:
        if any(trading_day(d).weekday() >= 5 for d in benchmark):
            raise InvalidEvidence('INVALID_ALIGNED_SESSION')
        index_closes = [number(index[d][0], positive=True) for d in benchmark]
        stock_closes = [number(stock[d][1], positive=True) for d in benchmark[1:]]
    except InvalidEvidence as exc:
        out.update(r_input_status='INVALID_DATA', r_comparison='INVALID_DATA', r_reason=str(exc))
        return out
    sret = close / stock_closes[-1] - 1
    iret = index_closes[0] / index_closes[-1] - 1
    relative = (sret - iret) * 100
    ref = benchmark[-1]
    out.update(r_input_status='OK', reference_date=ref, stock_close_start=stock_closes[-1],
               index_close_start=index_closes[-1], index_close_end=index_closes[0],
               stock_return_20=sret, index_return_20=iret, r20_pp=relative,
               r_comparison=combine(compare_date(ref, r.get('reference_date')),
                                    compare_date(target, r.get('date')),
                                    compare_num(stock_closes[-1], r.get('stock_close_start')),
                                    compare_num(close, r.get('stock_close_end')),
                                    compare_num(index_closes[-1], r.get('index_close_start')),
                                    compare_num(index_closes[0], r.get('index_close_end')),
                                    compare_num(sret, r.get('stock_return_20'), 45),
                                    compare_num(iret, r.get('index_return_20'), 45),
                                    compare_num(relative, r.get('r20_pp'), 45)))
    return out


def read_scan(conn, scan_id):
    record = conn.execute('SELECT target_date,market,symbols,status FROM scans WHERE scan_id=?',
                          (scan_id,)).fetchone()
    if not record or record[1] != 'HOSE' or record[3] not in ('OK', 'PARTIAL', 'FAILED'):
        raise InvalidEvidence('MISSING_OR_UNFINISHED_HOSE_SCAN')
    target = trading_day(record[0]).isoformat()
    symbols = json.loads(record[2])
    if not isinstance(symbols, list) or any(not isinstance(s, str) or not s for s in symbols):
        raise InvalidEvidence('INVALID_SCAN_SYMBOLS')
    if len(set(symbols)) != len(symbols):
        raise InvalidEvidence('DUPLICATE_SCAN_SYMBOL')
    neo = map_unique(conn.execute("""
        SELECT symbol,http_status,error_code,source,raw_market,normalized FROM neo_observations
        WHERE scan_id=? AND endpoint='stockDetail'
    """, (scan_id,)))
    pv = map_unique(conn.execute('SELECT symbol,result,threshold FROM ns_results WHERE scan_id=?', (scan_id,)))
    relative = map_unique(conn.execute("""
        SELECT symbol,result FROM pvrm_relative_results WHERE scan_id=? AND version=?
    """, (scan_id, VERSION)))
    market = conn.execute('SELECT result FROM pvrm_market_results WHERE scan_id=? AND version=?',
                          (scan_id, VERSION)).fetchone()
    index = map_unique(conn.execute("""
        SELECT trading_date,close FROM index_daily_closes
        WHERE index_code='VNINDEX' AND source='SSI_REST' AND trading_date<=?
    """, (target,)))
    stock = defaultdict(dict)
    for symbol, day, high, close, volume in conn.execute("""
            SELECT symbol,trading_date,high,close,volume FROM ssi_ohlcv
            WHERE source='SSI_REST' AND trading_date<?""", (target,)):
        if day in stock[symbol]:
            raise InvalidEvidence('DUPLICATE_STOCK_DAY')
        stock[symbol][day] = (high, close, volume)
    output = []
    for s in sorted(symbols):
        n = neo.get(s)
        saved_pv = object_json(pv[s][0]) if s in pv else {}
        if s in pv:
            saved_pv['threshold'] = pv[s][1]
        saved_r = object_json(relative[s][0]) if s in relative else {}
        output.append({'scan_id': scan_id, 'date': target,
                       **check_symbol(s, target, n, stock[s], index, saved_pv, saved_r)})
    extras = {name: sorted(set(data) - set(symbols)) for name, data in
              (('NEO', neo), ('PV', pv), ('R', relative))}
    return target, output, check_market(target, index, object_json(market[0]) if market else {}), extras


def exceptions(rows, scan_id, target):
    keys = {'scan_id': scan_id, 'date': target}
    result = []
    def add(symbol, kind, reason, impact, source=''):
        result.append({**keys, 'symbol': symbol, 'type': kind, 'detail': reason,
                       'financial_impact': impact, 'source': source})
    for row in rows:
        s = row['symbol']
        for component in ('p', 'v', 'r'):
            status = row[f'{component}_comparison']
            if status not in ('EXACT', 'ROUNDING_ONLY'):
                add(s, status, component.upper() + ': ' + (row.get('r_reason' if component == 'r' else 'input_reason') or 'See results'),
                    'REVIEW_REQUIRED')
        if row.get('p') or row.get('v'):
            if abs(row['close_minus_h20']) <= PRICE_MARGIN:
                add(s, 'NEAR_P', f"Close-H20={as_text(row['close_minus_h20'])} VND/cp",
                    'P_SENSITIVE_TO_PRICE_BASIS')
            if abs(row['rvol_minus_threshold']) <= RVOL_MARGIN:
                add(s, 'NEAR_V', f"RVOL20-1.5={as_text(row['rvol_minus_threshold'])}",
                    'V_SENSITIVE_TO_VOLUME_SCOPE')
        if s in RIGHTS:
            day, action, source = RIGHTS[s]
            begin = min((row[k] for k in ('pv_first', 'reference_date') if row.get(k)), default=target)
            if begin <= day <= target:
                add(s, 'CORPORATE_ACTION', f'{day}: {action}', 'P_R_PRICE_BASIS_REQUIRES_REVIEW', source)
    add('', 'UNVERIFIED_PRICE_BASIS', 'NEO/SSI adjustment equivalence across the window is unverified.',
        'P_R_CONDITIONAL')
    add('', 'UNVERIFIED_VOLUME_SCOPE', 'SSI/NEO agreement on 12 symbols on 2026-11-20 does not establish volume scope.',
        'V_CONDITIONAL')
    return result


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open('x', encoding='utf-8-sig', newline='') as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        writer.writerows({k: as_text(v) for k, v in row.items()} for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--scan-id', required=True)
    parser.add_argument('--out', type=Path, required=True, help='New directory, must not exist.')
    args = parser.parse_args()
    digest = hashlib.sha256(args.db.read_bytes()).hexdigest()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.execute('BEGIN')
        target, rows, market, extras = read_scan(conn, args.scan_id)
    if hashlib.sha256(args.db.read_bytes()).hexdigest() != digest:
        raise InvalidEvidence('SQLITE_CHANGED_DURING_VALIDATION')
    counts = {k: dict(Counter(r[k + '_comparison'] for r in rows)) for k in ('p', 'v', 'r')}
    groups = Counter(('P&V' if r['p'] and r['v'] else 'P only' if r['p'] else
                      'V only' if r['v'] else 'Neither') if r['pv_input_status'] == 'OK'
                     else 'Unassessed' for r in rows)
    incidents = exceptions(rows, args.scan_id, target)
    if market['comparison'] not in ('EXACT', 'ROUNDING_ONLY'):
        incidents.append({'scan_id': args.scan_id, 'date': target, 'symbol': 'VNINDEX',
                          'type': market['comparison'], 'detail': 'M: ' + market.get('reason', 'See report'),
                          'financial_impact': 'REVIEW_REQUIRED', 'source': ''})
    for source, symbols in extras.items():
        for s in symbols:
            incidents.append({'scan_id': args.scan_id, 'date': target, 'symbol': s, 'type': 'EXTRA_SYMBOL',
                              'detail': source, 'financial_impact': 'REVIEW_REQUIRED', 'source': ''})
    summary = {'scan_id': args.scan_id, 'date': target, 'symbols': len(rows), 'comparisons': counts,
               'groups': dict(groups), 'p_true': groups['P&V']+groups['P only'],
               'v_true': groups['P&V']+groups['V only'], 'pv_evaluated': len(rows)-groups['Unassessed'],
               'r_available': sum(r['r_input_status']=='OK' for r in rows),
               'reference_dates': sorted({r['reference_date'] for r in rows if r.get('reference_date')}),
               'market': market, 'duplicate_keys': 0, 'extra_symbols': extras, 'exceptions': dict(Counter(i['type'] for i in incidents))}
    args.out.mkdir(parents=True, exist_ok=False)
    write_csv(args.out/'pvrm_validation_results.csv', rows)
    write_csv(args.out/'data_quality_exceptions.csv', incidents)
    alerts = ['| Symbol | P | V | Close - H20 (VND/cp) | RVOL20 - 1.5 |',
              '|---|---|---|---:|---:|']
    for r in rows:
        if r.get('p') or r.get('v'):
            alerts.append(f"| {r['symbol']} | {r['p']} | {r['v']} | "
                          f"{float(r['close_minus_h20']):.2f} | {float(r['rvol_minus_threshold']):+.6f} |")
    generated = datetime.now(timezone(timedelta(hours=7))).isoformat(timespec='seconds')
    report = [
        '# Independent PVRM-1.0 validation', '',
        f'Scan ID: {args.scan_id}  ', f'Data date: {target}  ', f'Generated: {generated}  ',
        f'Source: {args.db.name} (SQLite mode=ro)  ', f'Database SHA-256 before and after: `{digest}`', '',
        '## Scope and method', '',
        'Independent exact Fraction arithmetic from NEO raw_market, checked against normalized identity/date/close/volume, '
        'SSI daily high/volume/close, and SSI VNINDEX daily close. No production engine imports or network calls. '
        'This checks financial arithmetic and saved evidence. It does not measure predictive performance.', '',
        '- P: current close strictly above maximum of 20 earlier stored SSI highs.',
        '- V: current volume divided by the mean of those 20 SSI volumes; V at RVOL20 >= 1.5.',
        '- R: difference of stock and index 20-session price returns, in percentage points. '
        'Uses 21 explicit index dates, same endpoint dates, and all 20 prior stock dates.',
        '- M: current index close versus the arithmetic mean of 20 index closes including the target.', '',
        'EXACT means rational equality. ROUNDING_ONLY allows absolute error up to '
        'max(1, |independent result|) x 10^-75 for RVOL20 or x 10^-45 for R returns and R20, '
        'allowing for production precision of 80 and 50 significant digits and intermediate subtraction. '
        'Larger deviations are arithmetic differences. Date mismatches, missing evidence and invalid data are separate. '
        'Adjustment uncertainty is recorded separately and is not inferred from small rounding errors.', '',
        '## Results', '', '```json', json.dumps(summary, indent=2), '```', '',
        'The four mutually exclusive eligible groups sum to ' + str(summary['pv_evaluated']) +
        '. Unassessed rows are reported separately.', '',
        '## Sensitivity', '',
        'For symbols with P or V, flag absolute close-to-H20 distance <= 100 VND/share or '
        'absolute RVOL20-to-1.5 distance <= 0.10 times. These are diagnostic tolerances; signal thresholds are unchanged.',
        '', *alerts, '', '## Data quality and reproducibility', '',
        '- Prior source audit, 2026-11-21: 12/12 samples matched same-session close and volume on 2026-11-20. '
        'Coverage is limited to these samples and that day. No fresh provider request in this validation.',
        '- Known corporate-action cases in the comparison window are TCB, PC1 and VNM. The list is not exhaustive. '
        'Official HOSE references from the prior audit are linked in the exceptions CSV.',
        '- Price-adjustment equivalence is not established. R20 measures relative price movement, not total return. '
        'Volume scope is not established; RVOL20 must not be described as a pure matched-trade ratio.',
        '- Near-threshold and corporate-action flags can affect interpretation even when arithmetic agrees. '
        'No corrective adjustment was applied.',
        '- Replay on identical evidence: run this script with the same DB and scan ID, and specify a new output folder. '
        'The timestamp may differ. No previous package is overwritten.', '',
    ]
    with (args.out/'pvrm_validation_report.md').open('x', encoding='utf8') as out:
        out.write('\n'.join(report))
    print(json.dumps(summary, ensure_ascii=True))


if __name__ == '__main__':
    main()
