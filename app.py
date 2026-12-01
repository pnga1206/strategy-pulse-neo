"""Read-only StrategyPulse dashboard for saved PVRM-1.0 results."""
import html
import json
import math
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import streamlit as st

from dashboard_history import PERIODS, RESEARCH_END, history_stats, ratio

DB = Path(__file__).with_name('strategy_pulse.sqlite3')
CATEGORIES = ('P và V', 'Chỉ P', 'Chỉ V', 'Không có sự kiện P/V', 'Không đánh giá được')
COLORS = ('#C77DFF', '#70D6FF', '#FF8FAB', '#EDEDF3', '#F6EACD')
COLOR_BY_STATUS = dict(zip(CATEGORIES, COLORS))
REASONS = {
    'CLOSE_ABOVE_20D_HIGH': 'Giá đóng cửa vượt đỉnh 20 phiên trước.',
    'CLOSE_NOT_ABOVE_20D_HIGH': 'Giá đóng cửa chưa vượt đỉnh 20 phiên trước.',
    'RVOL_AT_OR_ABOVE_THRESHOLD': 'RVOL20 đạt ngưỡng đã lưu.',
    'RVOL_BELOW_THRESHOLD': 'RVOL20 dưới ngưỡng đã lưu.',
}
STYLE = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Nunito:wght@400;600;700;800;900&display=swap');
:root {--sp-bg:#FFFDF7;--sp-ink:#2B2D42;--sp-pink:#FF8FAB;--sp-blue:#70D6FF;
 --sp-lilac:#C77DFF;--sp-mint:#80ED99;--sp-shadow:4px 4px 0 var(--sp-ink)}
.stApp {font-family:Nunito,"Segoe UI",system-ui,sans-serif;font-size:18px}
[data-testid="stMainBlockContainer"] {max-width:1280px;padding-top:4rem;padding-bottom:2rem}
.stApp h2 {font-size:24px;font-weight:900}
.sp-hero,.sp-card,.sp-panel {box-sizing:border-box;border:2px solid var(--sp-ink);border-radius:18px;
 color:var(--sp-ink);box-shadow:var(--sp-shadow);min-width:0;margin:0 4px 10px 0}
.sp-hero {background:#E5F7FF;padding:20px 24px;border-left:10px solid var(--sp-blue)}
.sp-hero h1 {color:var(--sp-ink);font-size:clamp(34px,5vw,46px);margin:0;padding:0;font-weight:900}
.sp-hero p,.sp-panel p {margin:5px 0 0;font-size:18px;line-height:1.4}
.sp-meta {display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.sp-meta span,.sp-chip {background:#FFFDF7;color:var(--sp-ink);border:2px solid var(--sp-ink);
 padding:4px 10px;border-radius:999px;font-size:14px;font-weight:800;overflow-wrap:anywhere}
.sp-chip {display:inline-block;background:var(--sp-accent)}
.sp-card {background:#fff;padding:11px 16px;border-top:8px solid var(--sp-accent);min-height:128px;font-weight:800}
.sp-card strong {display:block;font-size:clamp(29px,4vw,42px);line-height:1.2;overflow-wrap:anywhere}
.sp-card small {font-size:14px;font-weight:700}
.sp-panel {padding:14px 17px;background:#fff;border-left:8px solid var(--sp-accent,var(--sp-mint))}
.sp-panel h3 {margin:0 0 5px;padding:0;font-size:20px;font-weight:900}
.sp-event {transition:transform .16s ease}
.sp-event:hover {transform:translateY(-2px)}
.st-key-sp_detail_metrics .sp-card strong {font-size:clamp(24px,3vw,33px)}
.stApp :focus-visible {outline:3px solid #6943A4;outline-offset:3px}
@media(max-width:760px) {
 .st-key-sp_kpis [data-testid="stHorizontalBlock"],.st-key-sp_detail_metrics [data-testid="stHorizontalBlock"],
 .st-key-sp_filters [data-testid="stHorizontalBlock"] {flex-wrap:wrap}
 .st-key-sp_kpis [data-testid="stColumn"],.st-key-sp_detail_metrics [data-testid="stColumn"],
 .st-key-sp_filters [data-testid="stColumn"] {flex:1 1 calc(50% - 1rem);min-width:min(225px,100%)}
}
@media(prefers-reduced-motion:reduce) {.sp-event {transition:none}.sp-event:hover {transform:none}}

.sp-hero {padding:16px 20px;overflow:visible}
.sp-card {display:grid;grid-template-rows:2.6em auto 1fr;align-content:start}
.sp-card strong {line-height:1.08}
.sp-facts {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(145px,100%),1fr));gap:8px 16px;margin:0}
.sp-facts div {min-width:0}
.sp-facts dt {font-size:14px;font-weight:800}
.sp-facts dd {margin:0;font-size:18px;font-weight:900;overflow-wrap:anywhere}
.sp-event .sp-chip {vertical-align:middle}
.sp-event p {font-size:15px}
.sp-board tr > :nth-child(n+4) {font-variant-numeric:tabular-nums}
.sp-history-board th,.sp-history-board td {height:auto;padding:9px 11px}
.sp-history-board tr > :nth-child(3) {text-align:right}
.sp-hero h1 {font-size:clamp(34px,4vw,40px)}
.sp-meta {margin-top:8px}
.sp-card {height:144px}
.sp-board,.sp-symbol,.sp-card strong {font-variant-numeric:tabular-nums}
.sp-symbol {font-size:30px;font-weight:900;margin:10px 0}
.sp-status-0 {background:#F0DDFF}
.sp-status-1 {background:#DDF5FF}
.sp-status-2 {background:#FFE4EB}
.sp-status-3 {background:#EDEDF3}
.sp-status-4 {background:#FFF0CF}
.sp-components {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-bottom:14px}
.sp-board {max-height:510px;max-width:100%;overflow:auto;border:2px solid var(--sp-ink);
 border-radius:18px;background:#fff;box-shadow:3px 3px 0 var(--sp-ink);margin:0 4px 14px 0}
.sp-board table {width:100%;min-width:650px;border-spacing:0;font-size:16px;text-align:left;color:var(--sp-ink)}
.sp-board thead th {position:sticky;top:0;z-index:1;background:#E5F7FF;border-bottom:2px solid var(--sp-ink)}
.sp-board th,.sp-board td {padding:10px 14px;height:60px;box-sizing:border-box;white-space:nowrap}
.sp-board tbody th,.sp-board td {border-bottom:1px solid #E5E3ED}
.sp-board tbody th {font-size:19px;font-weight:900}
.sp-board tr > :nth-child(n+4) {text-align:right}
.sp-board tbody tr:hover {background:#F7F0FF}
.sp-rank {display:inline-grid;place-items:center;min-width:2.2rem;padding:3px 5px;border-radius:10px;background:#EDF5FF}
.st-key-sp_nav [role="tablist"] {display:grid;grid-template-columns:repeat(5,minmax(0,1fr));width:100%;gap:8px;border:0;overflow:visible;padding:2px 4px 5px 2px;box-sizing:border-box}
.st-key-sp_nav [role="tab"] {min-width:0;width:100%;min-height:48px;justify-content:center;text-align:center;white-space:normal;line-height:1.15;padding:6px;border:2px solid #2B2D42;border-radius:999px;background:#fff;color:#2B2D42}
.st-key-sp_nav [role="tab"][aria-selected="true"] {background:#EEDCFF;color:#2B2D42;box-shadow:2px 2px 0 var(--sp-ink);font-weight:900}
.st-key-sp_nav [data-baseweb="tab-highlight"],.st-key-sp_nav [data-baseweb="tab-border"] {display:none}
@media(max-width:620px) {.st-key-sp_nav [role="tablist"] {grid-template-columns:repeat(2,minmax(0,1fr))} .sp-components {grid-template-columns:minmax(0,1fr)} .sp-card {height:auto;min-height:128px}}
</style>
"""


def open_readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)


def snapshots(conn):
    has_history = conn.execute("SELECT 1 FROM sqlite_master WHERE name='historical_scans'").fetchone()
    label = "COALESCE(h.source, 'NEO_SSI')" if has_history else "'NEO_SSI'"
    join = 'LEFT JOIN historical_scans h USING(scan_id)' if has_history else ''
    return conn.execute(f"""
        SELECT scan.scan_id,target_date,started_at,finished_at,status,{label}
        FROM scans AS scan {join}
        WHERE EXISTS (SELECT 1 FROM ns_results WHERE scan_id=scan.scan_id)
        ORDER BY target_date DESC, (6) DESC, started_at DESC, scan.scan_id DESC
        """).fetchall()


def finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def classify(raw):
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    n, s = data.get('n'), data.get('s')
    if data.get('status') == 'OK':
        fields = ('close', 'previous_20d_high', 'volume', 'average_20d_volume', 'rvol20')
        valid = all(finite(data.get(key)) is not None for key in fields)
        if valid and type(n) is bool and type(s) is bool:
            if all(finite(data[key]) > 0 for key in ('close', 'previous_20d_high', 'average_20d_volume')):
                return data, CATEGORIES[(not n) * 2 + (not s)]
        data = {**data, 'status': 'INVALID_DATA', 'reason': 'Bản ghi OK thiếu số liệu hoặc cờ P/V hợp lệ.'}
    elif data.get('status') not in ('INVALID_DATA', 'INSUFFICIENT_DATA'):
        data = {**data, 'status': 'INVALID_DATA', 'reason': 'JSON hoặc trạng thái P/V không hợp lệ.'}
    return {**data, 'n': None, 's': None}, CATEGORIES[-1]


def results(conn, scan_id):
    view = []
    for symbol, updated, threshold, raw in conn.execute("""
        SELECT symbol,calculated_at,threshold,result FROM ns_results WHERE scan_id=?
        """, (scan_id,)):
        data, category = classify(raw)
        view.append({**data, 'symbol': symbol, 'updated': updated, 'threshold': threshold, 'category': category})
    return sorted(view, key=lambda row: (CATEGORIES.index(row['category']), row['symbol']))


def vi(value, places=0):
    if finite(value) is None:
        return '—'
    try:
        number = Decimal(str(value))
        return f'{number:,.{places}f}'.translate(str.maketrans(',.', '.,'))
    except InvalidOperation:
        return '—'


def reason(row):
    raw = str(row.get('reason') or 'Bản ghi chưa có giải thích.')
    explanations = [REASONS.get(item.strip(), item.strip()) for item in raw.split(';')]
    return ' '.join(explanations)


def flag(value):
    return 'Có' if value is True else 'Không' if value is False else '—'


def card(column, title, count, help_text, color):
    column.markdown(f'<div class="sp-card" style="--sp-accent:{color}">{html.escape(title)}'
                    f'<strong>{html.escape(str(count))}</strong><small>{html.escape(help_text)}</small></div>',
                    unsafe_allow_html=True)


def clear_filters():
    for key in ('sp_search', 'sp_category', 'sp_rvol', 'sp_sort', 'sp_detail'):
        st.session_state.pop(key, None)


def date_label(value):
    return date.fromisoformat(value).strftime('%d/%m/%Y') if value else 'N/A'


def local_stamp(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    local = timezone(timedelta(hours=7))
    return stamp.astimezone(local) if stamp.tzinfo else stamp.replace(tzinfo=local)


def time_label(value):
    stamp = local_stamp(value)
    return stamp.strftime('%H:%M · %d/%m/%Y (UTC+7)') if stamp else 'N/A'


def hero():
    st.html('<header class="sp-hero"><h1>StrategyPulse NEO</h1>'
            '<p>Hệ thống phát hiện và giải thích sự kiện kỹ thuật VN100</p>'
            f'<div class="sp-meta"><span>Ngày chốt nghiên cứu · {date_label(RESEARCH_END.isoformat())}</span>'
            '</div></header>')


def data_metadata(conn, scan, rows):
    scan_id, day, started, finished, status, source = scan
    basket, = conn.execute('SELECT symbols FROM scans WHERE scan_id=?', (scan_id,)).fetchone()
    total = len(json.loads(basket))
    valid = sum(r['category'] != CATEGORIES[-1] for r in rows)
    updates = [local_stamp(r['updated']) for r in rows] + [local_stamp(finished), local_stamp(started)]
    updated = max((x for x in updates if x), default=None)
    observation = {}
    if source == 'NEO_SSI' and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='neo_observations'"
    ).fetchone():
        observation = {key: json.loads(raw) for key, raw in conn.execute("""
            SELECT endpoint,normalized FROM neo_observations
            WHERE scan_id=? AND symbol='' AND endpoint IN ('marketStatus','eodVerification')
              AND json_valid(normalized) AND json_type(normalized)='object'
            """, (scan_id,))}
    evidence = observation.get('eodVerification', {})
    recovery = evidence.get('mode') == 'RECOVERY'
    if source == 'SSI_ONLY':
        method = 'SSI_ONLY · kết quả lịch sử đã lưu'
    elif evidence.get('method') == 'CROSS_SOURCE_EOD_VERIFIED':
        method = 'Đối chiếu OHLCV NEO–SSI (CROSS_SOURCE_EOD_VERIFIED)'
        if recovery:
            method += ' · Khôi phục từ snapshot đã lưu'
    elif observation.get('marketStatus', {}).get('marketStatus') == 'C':
        method = 'Trạng thái HOSE C (MARKET_CLOSED_STATUS)'
    else:
        method = 'Chưa có bằng chứng xác minh EOD trong kho'
    evaluated = 'SSI REST' if source == 'SSI_ONLY' else 'Snapshot NEO đã lưu' if recovery else 'NEO REST'
    return {
        'Ngày giao dịch': date_label(day),
        'Nguồn phiên đánh giá': f'{evaluated} · {source}',
        'Nguồn tham chiếu': 'SSI REST · cổ phiếu và VN-Index',
        'Thời điểm cập nhật': time_label(updated.isoformat() if updated else None),
        'Số mã hợp lệ P/V': f'{valid}/{total}',
        'Trạng thái dữ liệu': {'OK': 'Đã lưu', 'PARTIAL': 'Đã lưu một phần',
                              'FAILED': 'Lượt quét có lỗi'}.get(status, 'Đã lưu kết quả'),
        'Phương pháp xác minh': method,
    }


def facts_html(items):
    return '<dl class="sp-facts">' + ''.join(
        f'<div><dt>{html.escape(label)}</dt><dd>{html.escape(str(value))}</dd></div>'
        for label, value in items
    ) + '</dl>'


def data_popover(scan, metadata):
    with st.popover('Thông tin dữ liệu'):
        st.html(facts_html(metadata.items()))
        with st.expander('Thông tin kỹ thuật'):
            st.caption('Scan ID')
            st.code(scan[0], language=None)


WATCH = dict(zip(CATEGORIES, (
    'Ưu tiên phân tích vì giá vượt đỉnh và RVOL20 đạt ngưỡng.',
    'Kiểm tra thanh khoản vì giá vượt đỉnh nhưng RVOL20 chưa đạt ngưỡng.',
    'Theo dõi biến động giá vì RVOL20 đạt ngưỡng nhưng giá chưa vượt đỉnh.',
    'Chưa đạt điều kiện cảnh báo hiện tại.',
    'Chưa đủ cơ sở đánh giá.',
)))


def panel_html(title, *paragraphs):
    body = ''.join(f'<p>{html.escape(text)}</p>' for text in paragraphs)
    return f'<section class="sp-panel"><h3>{html.escape(title)}</h3>{body}</section>'


def panel(title, *paragraphs):
    st.html(panel_html(title, *paragraphs))


def saved_context(conn, scan_id, target):
    tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    def decode(raw):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) and data.get('date') == target else {}

    market = {}
    if 'pvrm_market_results' in tables:
        row = conn.execute("SELECT result FROM pvrm_market_results WHERE scan_id=? AND version='PVRM-1.0'",
                           (scan_id,)).fetchone()
        market = decode(row[0]) if row else {}
    relative = {}
    if 'pvrm_relative_results' in tables:
        for symbol, raw in conn.execute("""
                SELECT symbol,result FROM pvrm_relative_results WHERE scan_id=? AND version='PVRM-1.0'
                """, (scan_id,)):
            data = decode(raw)
            if data.get('status') == 'OK':
                try:
                    value = float(data.get('r20_pp'))
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(value):
                    relative[symbol] = {**data, "r20_pp": value}
    if 'index_daily_closes' in tables:
        market['history_count'] = conn.execute("""
            SELECT count(*) FROM index_daily_closes
            WHERE index_code='VNINDEX' AND source='SSI_REST' AND trading_date<=?
            """, (target,)).fetchone()[0]
        if not finite(market.get('close')):
            current = conn.execute("""
                SELECT close FROM index_daily_closes
                WHERE index_code='VNINDEX' AND source='SSI_REST' AND trading_date=?
                """, (target,)).fetchone()
            if current:
                market['close'] = current[0]
        previous = conn.execute("""
            SELECT close FROM index_daily_closes
            WHERE index_code='VNINDEX' AND source='SSI_REST' AND trading_date<?
            ORDER BY trading_date DESC
            """, (target,))
        market['previous_close'] = next((close for close, in previous if finite(close)), None)
    return market, relative


def signed(value, places=2):
    if value is None:
        return 'Chưa đủ dữ liệu'
    prefix = '+' if value > 0 else '−' if value < 0 else ''
    return prefix + vi(abs(value), places)


def r20_text(row):
    return signed(row.get('r20_pp')) + (' đpp' if row.get('r20_pp') is not None else '')


M_LABELS = {'POSITIVE': 'Tích cực', 'CAUTIOUS': 'Thận trọng', 'NEUTRAL': 'Trung tính'}
M_NOTES = {'POSITIVE': 'VN-Index đóng cửa trên MA20.',
           'CAUTIOUS': 'VN-Index đóng cửa dưới MA20.',
           'NEUTRAL': 'VN-Index đóng cửa bằng MA20.'}


def market_lines(market):
    state = market.get('status')
    close, ma = finite(market.get('close')), finite(market.get('ma20'))
    if state not in M_LABELS or not close or not ma:
        return ('Chưa đủ dữ liệu M cho đúng ngày quét.',)
    delta = Decimal(str(market['close'])) - Decimal(str(market['ma20']))
    return (f'{M_LABELS[state]} ({state})',
            f'Đóng cửa {vi(market["close"], 2)} · MA20 {vi(market["ma20"], 4)} điểm',
            f'Chênh lệch {signed(delta)} điểm. {M_NOTES[state]}')


def badge(category):
    return f'<span class="sp-chip sp-status-{CATEGORIES.index(category)}">{html.escape(category)}</span>'


def price_label(value):
    number = finite(value)
    return vi(value, 0 if number is not None and number.is_integer() else 2)


def event_card(row):
    status = row['category']
    st.html(f'<article class="sp-panel sp-event" style="--sp-accent:{COLOR_BY_STATUS[status]}">'
            f'<h3>{html.escape(row["symbol"])} {badge(status)}</h3>'
            f'<p>{price_label(row.get("close"))} đ/cp · RVOL20 {vi(row.get("rvol20"), 3)} lần'
            f' · R20 {html.escape(r20_text(row))}</p>'
            f'<p>{html.escape(WATCH[status])}</p></article>')


SORTS = ('Ưu tiên sự kiện', 'RVOL20 giảm dần', 'R20 giảm dần', 'Mã A–Z')


def order_rows(rows, sort=SORTS[0]):
    def descending(value):
        return -value if value is not None else math.inf

    def key(row):
        symbol = row['symbol']
        rvol = finite(row.get('rvol20')) if row['category'] != CATEGORIES[-1] else None
        if sort == SORTS[1]:
            return descending(rvol), symbol
        if sort == SORTS[2]:
            return descending(row.get('r20_pp')), symbol
        if sort == SORTS[3]:
            return (symbol,)
        return CATEGORIES.index(row['category']), descending(rvol), symbol

    return sorted(rows, key=key)


def leaderboard(rows, event_count):
    st.header('Bảng theo dõi VN100')
    st.caption(f'{len(rows)} mã có kết quả · {event_count} mã có sự kiện P hoặc V')
    a, b, c, d = st.columns(4)
    search = a.text_input('Tìm mã cổ phiếu', key='sp_search', placeholder='Nhập mã cổ phiếu').strip().upper()
    category = b.selectbox('Loại sự kiện', ('Tất cả', *CATEGORIES), key='sp_category')
    sort = c.selectbox('Sắp xếp', SORTS, key='sp_sort')
    minimum = d.number_input('RVOL20 tối thiểu', min_value=0.0, step=0.1, value=0.0, format='%.2f', key='sp_rvol')
    filtered = order_rows([r for r in rows if search in r['symbol'].upper()
                           and (category == 'Tất cả' or r['category'] == category)
                           and (minimum == 0 or r['category'] != CATEGORIES[-1]
                                and finite(r['rvol20']) >= minimum)], sort)
    if not filtered:
        st.info('Không có mã phù hợp. Xóa từ khóa hoặc chọn Tất cả để xem lại.')
        return
    st.caption(f'{len(filtered)} mã sau lọc · Thứ tự hiển thị theo cách sắp xếp đã chọn.')
    entries = []
    for position, row in enumerate(filtered, 1):
        evaluated = row['category'] != CATEGORIES[-1]
        close = price_label(row.get('close')) if evaluated else '—'
        rvol = vi(row.get('rvol20'), 3) if evaluated else '—'
        entries.append(f'<tr><td><span class="sp-rank">{position}</span></td>'
                       f'<th scope="row">{html.escape(row["symbol"])}</th><td>{badge(row["category"])}</td>'
                       f'<td>{close}</td><td>{rvol}</td><td>{html.escape(r20_text(row))}</td></tr>')
    st.html('<div class="sp-board" tabindex="0" role="region" aria-label="Bảng theo dõi VN100">'
            '<table aria-label="Kết quả theo mã VN100"><thead><tr><th scope="col">STT</th>'
            '<th scope="col">Mã</th><th scope="col">Loại sự kiện</th><th scope="col">Đóng cửa (đ/cp)</th>'
            '<th scope="col">RVOL20 (lần)</th><th scope="col">R20 (đpp)</th></tr></thead><tbody>'
            + ''.join(entries) + '</tbody></table></div>')


def histogram(rows, evaluated):
    values = [{'rvol': finite(r['rvol20']), 'status': r['category']} for r in rows if r['category'] != CATEGORIES[-1]]
    if not values:
        st.info('Lượt quét không có RVOL20 hợp lệ để vẽ.')
        return
    thresholds = {finite(r['threshold']) for r in evaluated}
    thresholds = thresholds if None not in thresholds and 0 not in thresholds else set()
    domain = [0, max([v['rvol'] for v in values] + (list(thresholds) if len(thresholds) == 1 else []))]
    if domain[1] == 0:
        domain[1] = 1
    bars = {'data': {'values': values}, 'mark': {'type': 'bar', 'stroke': 'white'}, 'encoding': {
        'x': {'field': 'rvol', 'type': 'quantitative', 'bin': {'maxbins': 16},
              'scale': {'domainMin': 0, 'domainMax': domain[1], 'nice': True}, 'title': 'RVOL20 (lần)'},
        'y': {'aggregate': 'count', 'type': 'quantitative', 'title': 'Số mã'},
        'color': {'field': 'status', 'type': 'nominal', 'title': 'Trạng thái',
                  'scale': {'domain': list(CATEGORIES[:4]), 'range': list(COLORS[:4])}},
        'tooltip': [{'field': 'rvol', 'type': 'quantitative', 'bin': {'maxbins': 16}, 'title': 'Khoảng RVOL20'},
                    {'field': 'status', 'type': 'nominal', 'title': 'Trạng thái'},
                    {'aggregate': 'count', 'type': 'quantitative', 'title': 'Số mã'}],
    }}
    layers = [bars]
    if len(thresholds) == 1:
        threshold = next(iter(thresholds))
        layers.append({'data': {'values': [{'threshold': threshold}]},
                       'mark': {'type': 'rule', 'color': '#1B2A4E', 'strokeDash': [6, 4], 'strokeWidth': 2},
                       'encoding': {'x': {'field': 'threshold', 'type': 'quantitative', 'title': 'RVOL20 (lần)'},
                                    'tooltip': [{'field': 'threshold', 'title': 'Ngưỡng V (lần)'}]}})
        st.caption(f'Đường nét đứt · Ngưỡng V của lượt quét: {vi(threshold, 3)} lần.')
    elif thresholds:
        st.caption('Lượt quét có nhiều ngưỡng V. Xem ngưỡng của từng mã trong Chi tiết mã.')
    else:
        st.caption('Chưa có ngưỡng V hợp lệ và thống nhất để vẽ đường tham chiếu.')
    st.vega_lite_chart({'height': 280, 'layer': layers}, width='stretch', theme=None)


def percent(value):
    try:
        ratio = Decimal(str(value))
        if ratio.is_finite() and abs(ratio) < Decimal('1e30'):
            return signed(ratio * 100) + '%'
    except InvalidOperation:
        pass
    return 'Chưa đủ dữ liệu'


def symbol_detail(rows, market, source):
    st.header('Chi tiết mã')
    by_symbol = {r['symbol']: r for r in rows}
    symbol = st.selectbox('Chọn mã xem chi tiết', tuple(sorted(by_symbol)), key='sp_detail')
    row = by_symbol[symbol]
    st.html(f'<div class="sp-symbol">{html.escape(symbol)} {badge(row["category"])}</div>')
    st.caption(f'Dữ liệu {row["status"]} · Tính lúc {time_label(row["updated"])} · {source}')
    close, high = finite(row.get('close')), finite(row.get('previous_20d_high'))
    gap = Decimal(str(row['close'])) - Decimal(str(row['previous_20d_high'])) if close and high else None
    r20 = row.get('r20_pp')
    comparison = ('Chưa đủ dữ liệu so với VN-Index.' if r20 is None else
                  'Vượt VN-Index.' if r20 > 0 else 'Kém VN-Index.' if r20 < 0 else 'Bằng VN-Index.')
    r = row['relative']
    st.html('<div class="sp-components">' + ''.join(panel_html(title, *lines) for title, lines in (
        ('P · Vượt đỉnh', (f'Đóng cửa {price_label(row.get("close"))} đ/cp · H20 {vi(row.get("previous_20d_high"), 2)} đ/cp',
                          f'Chênh H20: {signed(gap) + " đ/cp" if gap is not None else "Chưa đủ dữ liệu"}',
                          f'Có sự kiện P: {flag(row.get("n"))}')),
        ('V · Khối lượng tương đối', (f'RVOL20 {vi(row.get("rvol20"), 3)} lần · Ngưỡng {vi(row.get("threshold"), 3)} lần',
                                    f'Khối lượng {vi(row.get("volume"))} cp · Bình quân {vi(row.get("average_20d_volume"), 2)} cp/phiên',
                                    f'Đạt V: {flag(row.get("s"))}')),
        ('R · Hiệu suất tương đối', (f'R20: {r20_text(row)}',
                                    f'Cổ phiếu {percent(r.get("stock_return_20"))} · VN-Index {percent(r.get("index_return_20"))}',
                                    comparison)),
        ('M · Bối cảnh thị trường', market_lines(market)),
    )) + '</div>')
    panel('Diễn giải PVRM', f'{reason(row)} {WATCH[row["category"]]}',
          'Dùng kết quả để nghiên cứu tiếp. Cơ sở điều chỉnh giá NEO và SSI chưa được xác minh tương đương.')
    st.caption(f'Cửa sổ SSI P/V: {row.get("window_start") or "—"} đến {row.get("window_end") or "—"}'
               f' · Phiên tham chiếu R20: {r.get("reference_date") or "—"}')


def rate_label(value):
    return f'{vi(value * 100, 2)}%' if value is not None else 'N/A'


def market_overview(market):
    close, previous, ma = [finite(market.get(key)) for key in ('close', 'previous_close', 'ma20')]
    change = close - previous if close and previous else None
    facts = (
        ('VN-Index đóng cửa', vi(close, 2) if close else 'N/A'),
        ('Thay đổi (điểm)', signed(change) if change is not None else 'N/A'),
        ('Thay đổi (%)', signed(change / previous * 100) + '%' if change is not None else 'N/A'),
        ('MA20', vi(ma, 4) if ma else 'N/A'),
        ('So với MA20 (điểm)', signed(close - ma) if close and ma else 'N/A'),
        ('Trạng thái M', M_LABELS.get(market.get('status'), 'N/A')),
    )
    st.html('<section class="sp-panel"><h3>Bối cảnh thị trường · SSI</h3>'
            + facts_html(facts) + '</section>')


def distribution(counts, total):
    st.header('Phân bố sự kiện')
    if not total:
        st.info('Không đủ dữ liệu P/V để tính tỷ lệ.')
        return
    categories = list(CATEGORIES[:4])
    values = [{'group': c, 'count': counts[c], 'rate': counts[c] / total,
               'label': f'{counts[c]} · {rate_label(counts[c] / total)}'} for c in categories]
    encoding = {
        'y': {'field': 'group', 'type': 'nominal', 'sort': categories, 'title': None},
        'x': {'field': 'count', 'type': 'quantitative', 'title': 'Số mã đủ P/V',
              'scale': {'domain': [0, max(counts[c] for c in categories) * 1.5]},
              'axis': {'tickMinStep': 1}},
    }
    st.vega_lite_chart({
        'data': {'values': values}, 'height': 190,
        'layer': [
            {'mark': {'type': 'bar', 'cornerRadiusEnd': 7}, 'encoding': {**encoding,
             'color': {'field': 'group', 'type': 'nominal', 'legend': None,
                       'scale': {'domain': categories, 'range': list(COLORS[:4])}},
             'tooltip': [{'field': 'group', 'title': 'Nhóm'}, {'field': 'count', 'title': 'Số mã'},
                         {'field': 'rate', 'title': 'Tỷ lệ', 'format': '.2%'}]}},
            {'mark': {'type': 'text', 'align': 'left', 'dx': 5, 'color': '#2B2D42'},
             'encoding': {**encoding, 'text': {'field': 'label'}}},
        ],
    }, width='stretch', theme=None)


def overview_tab(rows, market):
    evaluated = [r for r in rows if r['category'] != CATEGORIES[-1]]
    counts = {c: sum(row['category'] == c for row in rows) for c in CATEGORIES}
    valid = len(evaluated)
    market_overview(market)
    with st.container(key='sp_kpis'):
        a, b, c, d = st.columns(4)
        card(a, 'Số mã được quét', len(rows), f'{valid} mã đủ P/V · {rate_label(ratio(valid, len(rows)))} độ phủ', '#80ED99')
        for column, title, count, color in (
            (b, 'P · Vượt đỉnh', counts[CATEGORIES[0]] + counts[CATEGORIES[1]], COLORS[1]),
            (c, 'V · Khối lượng nổi bật', counts[CATEGORIES[0]] + counts[CATEGORIES[2]], COLORS[2]),
            (d, 'P và V đồng thời', counts[CATEGORIES[0]], COLORS[0]),
        ):
            card(column, title, count, f'{rate_label(ratio(count, valid))} mã đủ P/V', color)
    if counts[CATEGORIES[-1]]:
        st.warning(f'{counts[CATEGORIES[-1]]} mã chưa đánh giá được P/V.')
    distribution(counts, valid)
    highlighted = order_rows([r for r in rows if r['category'] in CATEGORIES[:3]])
    st.header('Sự kiện nổi bật')
    if highlighted:
        st.caption(f'Hiển thị {min(4, len(highlighted))} trong {len(highlighted)} mã có P hoặc V')
        for offset in range(0, min(4, len(highlighted)), 2):
            for column, row in zip(st.columns(2), highlighted[offset:min(offset + 2, 4)]):
                with column:
                    event_card(row)
    else:
        st.info('Lượt quét chưa ghi nhận sự kiện P/V.')
    with st.container(key='sp_filters'):
        leaderboard(rows, len(highlighted))


def verification(rows, market, metadata):
    evaluated = [r for r in rows if r['category'] != CATEGORIES[-1]]
    complete = sum(r['r20_pp'] is not None for r in evaluated)
    st.header('Độ phủ dữ liệu')
    panel('Kết quả đã lưu', f'{len(rows)} mã quét · {len(evaluated)} mã đủ P/V · {complete} mã đủ P/V/R.',
          f'Phiên VN-Index đã lưu đến ngày phân tích: {market.get("history_count", "N/A")}. {market_lines(market)[0]}',
          metadata['Nguồn phiên đánh giá'], metadata['Nguồn tham chiếu'], metadata['Phương pháp xác minh'])
    st.header('Phân phối RVOL20')
    histogram(rows, evaluated)
    panel('Giới hạn kiểm chứng',
          'Cơ sở điều chỉnh giá NEO–SSI chưa được xác nhận. Khớp OHLCV giữa hai nguồn không xác nhận trạng thái chốt phiên từ nhà cung cấp.',
          'Cửa sổ 20 phiên và ngưỡng RVOL20 mặc định 1,5 là quy ước thiết kế.')


def methods_tab():
    st.header('PVRM-1.0')
    st.caption(f'Ngày chốt nghiên cứu: {date_label(RESEARCH_END.isoformat())}.')
    st.caption('NEO_SSI dùng dữ liệu NEO cho phiên đánh giá. SSI_ONLY dùng SSI cho toàn bộ cửa sổ.')
    st.caption('Lịch sử SSI_ONLY dùng rổ VN100 cố định hiệu lực 16/11/2026. Thành phần VN100 thực tế có thể khác ở các ngày trước đó.')
    st.html('<div class="sp-components">' + ''.join(panel_html(title, *lines) for title, lines in (
        ('P · Giá vượt đỉnh', ('Sự kiện giá. P đạt khi giá đóng cửa phiên đánh giá > cao nhất SSI của 20 phiên trước.',
                              'H20 dùng các phiên đã lưu trước ngày quét.')),
        ('V · Khối lượng nổi bật', ('Sự kiện khối lượng. RVOL20 = khối lượng phiên đánh giá / bình quân khối lượng SSI 20 phiên trước.',
                                 'V đạt khi RVOL20 ≥ ngưỡng lưu trong kết quả. Mặc định 1,5.')),
        ('R · Hiệu suất tương đối', ('Ngữ cảnh cổ phiếu. R20 = lợi suất cổ phiếu 20 phiên − lợi suất VN-Index 20 phiên.',
                                   'Hai chuỗi cần chung ngày đầu và cuối. Trình bày theo điểm phần trăm.')),
        ('M · Bối cảnh thị trường', ('Ngữ cảnh chung. So sánh VN-Index đóng cửa với MA20 gồm ngày quét.',
                                   'Trên MA20: tích cực. Dưới MA20: thận trọng. Bằng MA20: trung tính.')),
    )) + '</div>')
    panel('Phạm vi sử dụng', 'P và V là hai sự kiện độc lập. R và M bổ sung bối cảnh. Không cộng bốn thành phần thành điểm dự báo.',
          'Công cụ phục vụ sàng lọc và nghiên cứu, không phải khuyến nghị giao dịch.')


HISTORY_METRICS = {
    'Tỷ lệ P': ('p', COLORS[1]),
    'Tỷ lệ V': ('v', COLORS[2]),
    'Tỷ lệ P&V': ('both', COLORS[0]),
    'Tỷ lệ có ít nhất một sự kiện': ('either', '#80ED99'),
}
HISTORY_COLUMNS = {
    'Mã': 'symbol', 'Số phiên hợp lệ': 'valid', 'Số lần P': 'p', 'Số lần V': 'v',
    'Số lần P&V': 'both', **{label: f'{metric}_rate' for label, (metric, _) in HISTORY_METRICS.items()},
    'Độ phủ dữ liệu': 'coverage',
}


def file_revision(path):
    revision = []
    for candidate in (path, Path(str(path) + '-wal')):
        try:
            info = candidate.stat()
            revision.append((info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        except FileNotFoundError:
            revision.append(None)
    return tuple(revision)


@st.cache_data(ttl=60, max_entries=16, show_spinner=False)
def cached_history(path, revision, universe, period):
    with closing(open_readonly(Path(path))) as conn:
        return history_stats(conn, universe, period)


def history_rank(rows, field):
    return sorted(rows, key=lambda r: (r[field] is None,
                                       r['symbol'] if field == 'symbol' else -(r[field] or 0), r['symbol']))


def history_charts(rows):
    metric_label = st.selectbox('Chỉ tiêu Top 10', tuple(HISTORY_METRICS), key='sp_history_metric')
    metric, color = HISTORY_METRICS[metric_label]
    field = f'{metric}_rate'
    ranked = history_rank(rows, field)[:10]
    st.header('Top 10 theo tần suất sự kiện lịch sử')
    st.vega_lite_chart({
        'data': {'values': ranked}, 'height': 275, 'mark': {'type': 'bar', 'color': color, 'cornerRadiusEnd': 6},
        'encoding': {
            'y': {'field': 'symbol', 'type': 'nominal', 'sort': [r['symbol'] for r in ranked], 'title': 'Mã'},
            'x': {'field': field, 'type': 'quantitative', 'title': metric_label, 'axis': {'format': '.0%'}},
            'tooltip': [{'field': 'symbol', 'title': 'Mã'}, {'field': 'valid', 'title': 'Số phiên hợp lệ'},
                        {'field': metric, 'title': 'Số lần xuất hiện'},
                        {'field': field, 'title': metric_label, 'format': '.2%'},
                        {'field': 'coverage', 'title': 'Độ phủ quan sát', 'format': '.2%'}],
        },
    }, width='stretch', theme=None)
    st.header('Tần suất P và V trong rổ VN100')
    st.vega_lite_chart({
        'data': {'values': rows}, 'height': 310,
        'mark': {'type': 'circle', 'color': COLORS[0], 'stroke': '#2B2D42', 'size': 75, 'opacity': 0.8},
        'encoding': {
            'x': {'field': 'p_rate', 'type': 'quantitative', 'title': 'Tỷ lệ P', 'axis': {'format': '.0%'}},
            'y': {'field': 'v_rate', 'type': 'quantitative', 'title': 'Tỷ lệ V', 'axis': {'format': '.0%'}},
            'tooltip': [{'field': 'symbol', 'title': 'Mã'}, {'field': 'valid', 'title': 'Số phiên hợp lệ'},
                        *[{'field': key, 'title': title, 'format': '.2%'} for key, title in (
                            ('p_rate', 'Tỷ lệ P'), ('v_rate', 'Tỷ lệ V'),
                            ('both_rate', 'Tỷ lệ P&V'), ('coverage', 'Độ phủ quan sát'))]],
        },
    }, width='stretch', theme=None)


def history_table(rows):
    st.header('Thống kê từng mã VN100')
    a, b, c = st.columns(3)
    search = a.text_input('Tìm mã', key='sp_hist_search').strip().upper()
    sort = b.selectbox('Sắp xếp', tuple(HISTORY_COLUMNS), key='sp_hist_sort')
    coverage = c.number_input('Độ phủ tối thiểu (%)', 0, 100, 0, key='sp_hist_coverage')
    filtered = history_rank([r for r in rows if search in r['symbol']
                             and (coverage == 0 or (r['coverage'] or 0) >= coverage / 100)],
                            HISTORY_COLUMNS[sort])
    st.caption(f'{len(filtered)}/{len(rows)} mã sau lọc · STT là thứ tự hiển thị.')
    if not filtered:
        st.info('Không có mã phù hợp với bộ lọc.')
        return
    headers = ''.join(f'<th scope="col">{html.escape(label)}</th>' for label in ('STT', *HISTORY_COLUMNS))
    entries = []
    for i, row in enumerate(filtered, 1):
        cells = ''.join(f'<td>{html.escape(rate_label(row[k]) if k.endswith("_rate") or k == "coverage" else vi(row[k]))}</td>'
                        for k in tuple(HISTORY_COLUMNS.values())[1:])
        entries.append(f'<tr><td><span class="sp-rank">{i}</span></td>'
                       f'<th scope="row">{html.escape(row["symbol"])}</th>{cells}</tr>')
    st.html('<div class="sp-board sp-history-board" tabindex="0" role="region" aria-label="Thống kê lịch sử">'
            f'<table><thead><tr>{headers}</tr></thead><tbody>{"".join(entries)}</tbody></table></div>')


def history_tab(path, revision):
    period = st.selectbox('Khoảng thời gian nghiên cứu', tuple(PERIODS), key='sp_hist_period')
    universe = json.loads(Path(__file__).with_name('vn100_20261116.json').read_text(encoding='utf-8'))
    try:
        summary = cached_history(str(path), revision, universe, period)
    except (OSError, sqlite3.Error):
        st.warning('Kho hiện tại chưa cung cấp được kết quả lịch sử SSI_ONLY tương thích.')
        return
    sessions, rows = summary['sessions'], summary['rows']
    st.caption('Dữ liệu SSI_ONLY · PVRM-1.0 · RVOL20 = 1,5.')
    st.html('<section class="sp-panel"><h3>Phạm vi lịch sử · SSI_ONLY</h3>' + facts_html((
        ('Bắt đầu yêu cầu', date_label(summary['start']) if summary['start'] else 'Không giới hạn dưới'),
        ('Bắt đầu có dữ liệu', date_label(summary['first'])),
        ('Kết thúc nghiên cứu', date_label(RESEARCH_END.isoformat())),
        ('Phiên cuối có dữ liệu', date_label(summary['last'])),
        ('Số phiên quan sát', vi(sessions)),
    )) + '</section>')
    valid_rows = [r for r in rows if r['valid']]
    total = sum(r['valid'] for r in valid_rows)
    kpis = (
        ('Cổ phiếu đủ dữ liệu', vi(len(valid_rows)), 'Có ít nhất một phiên hợp lệ', '#80ED99'),
        ('Số phiên quan sát', vi(sessions), 'Phiên SSI_ONLY tương thích', COLORS[1]),
        ('Mã-lượt hợp lệ', vi(total), 'Tổng qua các phiên và mã', COLORS[0]),
        *[(label, rate_label(ratio(sum(r[key] for r in valid_rows), total)),
           'Trên tổng mã-lượt hợp lệ', color) for label, (key, color) in tuple(HISTORY_METRICS.items())[:3]],
    )
    for offset in (0, 3):
        for column, values in zip(st.columns(3), kpis[offset:offset + 3]):
            card(column, *values)
    if valid_rows:
        history_charts(valid_rows)
    else:
        st.info('Không có phiên P/V hợp lệ trong khoảng chọn.')
    history_table(rows)
    panel('Cách đọc kết quả',
          'P đo tần suất vượt đỉnh 20 phiên. V đo tần suất khối lượng tương đối đạt ngưỡng 1,5. P&V đếm hai sự kiện cùng phiên.',
          'Tỷ lệ theo mã dùng số phiên P/V hợp lệ. Độ phủ dùng số phiên SSI_ONLY quan sát được trong khoảng chọn.',
          'Rổ VN100 cố định có thể gây thiên lệch sống sót. Tần suất mô tả quá khứ và không chứng minh khả năng sinh lời.')


def select_analysis_day(latest):
    def set_selection(mode):
        st.session_state.sp_day_mode = mode
        if mode == 'date':
            st.session_state.sp_day = RESEARCH_END

    def manual_date():
        st.session_state.sp_day_mode = 'date'

    latest_mode = st.session_state.get('sp_day_mode') == 'latest' and latest is not None
    if 'sp_day' not in st.session_state:
        st.session_state.sp_day = RESEARCH_END
    if latest_mode:
        latest_day = date.fromisoformat(latest[1])
        if st.session_state.get('sp_day') != latest_day:
            st.session_state.sp_day = latest_day
    a, b, c = st.columns([2, 1.4, 1.4], vertical_alignment='bottom')
    chosen = a.date_input('Ngày phân tích', value=None, key='sp_day', format='DD/MM/YYYY',
                          min_value=date(1900, 1, 1), max_value=date(2100, 12, 31), on_change=manual_date)
    b.button('Về ngày chốt nghiên cứu', on_click=set_selection, args=('date',), width='stretch')
    c.button('Phiên mới nhất', on_click=set_selection, args=('latest',), width='stretch')
    if latest_mode:
        st.caption('Đang xem chế độ Phiên mới nhất. Dùng lịch để chọn một ngày cụ thể.')
    return chosen.isoformat() if chosen else None


def best_scan(conn, candidates):
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    def priority(scan):
        rows = results(conn, scan[0])
        valid = sum(r['category'] != CATEGORIES[-1] for r in rows)
        market, relative = saved_context(conn, scan[0], scan[1])
        complete = (valid == len(rows) == 100 and len(relative) == 100
                    and {row['symbol'] for row in rows} == set(relative)
                    and market.get('status') in M_LABELS)
        return complete, scan[5] == 'NEO_SSI' if complete else False, valid, len(rows), scan[2], scan[0]

    return max(candidates, key=priority)


@st.fragment(run_every='60s')
def latest_data(path, expected_revision, scan, updated):
    if file_revision(path) != expected_revision:
        st.rerun()
    if scan:
        stamp = local_stamp(updated or scan[3] or scan[2])
        label = date_label(scan[1])
        st.caption(f'Dữ liệu mới nhất: {label} · Cập nhật lúc {stamp:%H:%M} (UTC+7)' if stamp
                   else f'Dữ liệu mới nhất: {label}')


def main():
    st.set_page_config(page_title='StrategyPulse NEO', layout='wide')
    st.markdown(STYLE, unsafe_allow_html=True)
    hero()
    path = Path(os.getenv('STRATEGY_PULSE_DB', str(DB))).resolve()
    try:
        revision = file_revision(path)
        with closing(open_readonly(path)) as conn:
            conn.execute('BEGIN')
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='simulated_dataset'").fetchone():
                st.warning('DỮ LIỆU MÔ PHỎNG · OHLCV và chỉ số được tạo để kiểm thử chức năng, không phải dữ liệu từ NEO hoặc SSI.')
            options = snapshots(conn)
            latest = best_scan(conn, [scan for scan in options if scan[1] == options[0][1]]) if options else None
            updated = conn.execute('SELECT max(calculated_at) FROM ns_results WHERE scan_id=?',
                                   (latest[0],)).fetchone()[0] if latest else None
            latest_data(path, revision, latest, updated)
            day = select_analysis_day(latest)
            candidates = [scan for scan in options if scan[1] == day]
            scan = best_scan(conn, candidates)
            rows, market, metadata = [], {}, {}
            if scan:
                rows = results(conn, scan[0])
                market, relative = saved_context(conn, scan[0], scan[1])
                for row in rows:
                    row['relative'] = relative.get(row['symbol'], {})
                    row['r20_pp'] = row['relative'].get('r20_pp')
                metadata = data_metadata(conn, scan, rows)
    except (OSError, sqlite3.Error):
        st.error('Không đọc được kho P/V. Kiểm tra đường dẫn SQLite và bảng scans, ns_results.')
        return
    active = scan[0] if scan else None
    if st.session_state.get('sp_active_scan') != active:
        clear_filters()
    st.session_state.sp_active_scan = active
    if scan:
        st.caption(f'Đang phân tích: {date_label(day)} · {scan[5]}')
        if len(candidates) > 1:
            st.caption('Khi có nhiều lượt cùng ngày, ưu tiên lượt đủ 100 mã P/V/R/M, rồi ưu tiên NEO_SSI nếu các lượt cùng hoàn chỉnh.')
        data_popover(scan, metadata)
    else:
        st.info(f'Không có kết quả cho ngày {date_label(day)}.' if day else 'Hãy chọn ngày phân tích.')
    with st.container(key='sp_nav'):
        overview, detail, history, verify, methods = st.tabs(
            ('Tổng quan', 'Chi tiết mã', 'Phân tích lịch sử', 'Kiểm chứng', 'Phương pháp'))
    with overview:
        if rows:
            overview_tab(rows, market)
    with detail:
        if rows:
            symbol_detail(rows, market, scan[5])
    with history:
        history_tab(path, revision)
    with verify:
        if rows:
            verification(rows, market, metadata)
    with methods:
        methods_tab()


if __name__ == '__main__':
    main()
