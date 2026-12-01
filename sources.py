"""Read-only market data transports and allowlisted payload normalization."""
import os
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import sleep

import requests
from dotenv import load_dotenv

NEO = 'https://neoapi.vpbanks.com.vn/neo-api'
NEO_AUTH = 'https://external.vpbanks.com.vn/auth/token'
SSI = 'https://api.ssi.com.vn/api/v3'
VN = timezone(timedelta(hours=7))
BOOK = tuple(f'{side}{kind}{level}' for side in ('bid', 'ask')
             for level in (1, 2, 3) for kind in ('Price', 'Vol'))
OHLCV = ('open', 'high', 'low', 'close', 'volume', 'value')


class SourceError(ValueError):
    def __init__(self, code, http=None, *, retry_after=None, detail=None, received=None, evidence=None):
        super().__init__(code)
        self.code, self.http = code, http
        self.retry_after, self.detail = retry_after, detail
        self.received, self.evidence = received, evidence


def stamp():
    return datetime.now(VN).isoformat(timespec='milliseconds')


def symbol_code(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Z0-9]{3}', value):
        raise SourceError('INVALID_SYMBOL')
    return value


def trading_date(value):
    if isinstance(value, str):
        for pattern in ('%Y-%m-%d', '%d/%m/%Y', '%Y/%m/%d', '%Y/%m/%d %H:%M:%S'):
            try:
                return datetime.strptime(value, pattern).date()
            except ValueError:
                continue
    raise SourceError('INVALID_TRADING_DATE')


def number(value, *, positive=False, whole=False):
    if type(value) not in (int, float, str) or len(str(value)) > 30:
        raise SourceError('INVALID_NUMBER')
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        raise SourceError('INVALID_NUMBER') from None
    if (not n.is_finite() or n.adjusted() > 20 or n.as_tuple().exponent < -8
            or n < 0 or (positive and not n) or (whole and n != n.to_integral_value())):
        raise SourceError('INVALID_NUMBER')
    return format(n, 'f')


def stock_rows(body):
    if (not isinstance(body, dict) or type(body.get('status')) is not int
            or body['status'] != 1 or body.get('code') != 'NEOINP000000'):
        raise SourceError('INVALID_STOCK_ENVELOPE')
    data = body.get('data')
    rows = data.get('content') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise SourceError('INVALID_STOCK_CONTENT')
    return rows


def normalize_stock(rows, symbol, market, as_of):
    matches = [row for row in rows if isinstance(row, dict)
               and row.get('symbol') == symbol and row.get('marketCode') == market]
    if len(matches) != 1:
        return {}, {}, 'MISSING_OR_DUPLICATE_STOCK'
    row = matches[0]
    raw = {'symbol': symbol, 'marketCode': market}
    # Save only scalars that have passed field-specific checks, never opaque text.
    for key in ('tradingDate', 'openPrice', 'highPrice', 'lowPrice', 'closePrice', 'totalTradingVolume', *BOOK):
        if key not in row:
            continue
        value = row[key]
        if key != 'tradingDate':
            if isinstance(value, str) and value in ('ATO', 'ATC') and key in BOOK and 'Price' in key:
                raw[key] = value
                continue
            try:
                number(value, whole='Vol' in key)
            except SourceError:
                continue
        else:
            try:
                trading_date(value)
            except SourceError:
                continue
        raw[key] = value
    try:
        day = trading_date(raw.get('tradingDate'))
        close = number(raw.get('closePrice'), positive=True)
    except SourceError as exc:
        return raw, {}, exc.code
    if day > as_of:
        return raw, {}, 'FUTURE_TRADING_DATE'
    # The reference mark is not a validated daily candle or a verified live price.
    return raw, {'date': day.isoformat(), 'close': close, **({'volume': number(raw['totalTradingVolume'], whole=True)} if 'totalTradingVolume' in raw else {})}, 'STALE_TRADING_DATE' if day < as_of else None


def normalize_status(body, market):
    if not isinstance(body, dict):
        raise SourceError('INVALID_STATUS_ENVELOPE')
    if ('status' in body and (type(body['status']) is not int or body['status'] != 1)
            or 'code' in body and body['code'] != 'NEOINP000000'):
        raise SourceError('INVALID_STATUS_ENVELOPE')
    rows = body.get('data')
    if not isinstance(rows, list):
        raise SourceError('INVALID_STATUS_CONTENT')
    matches = [row for row in rows if isinstance(row, dict) and row.get('marketCode') == market]
    value = matches[0].get('marketStatus') if len(matches) == 1 else None
    if not isinstance(value, str) or not re.fullmatch(r'[A-Z0-9]{1,12}', value):
        raise SourceError('MISSING_DUPLICATE_OR_INVALID_MARKET_STATUS')
    return {'marketCode': market, 'marketStatus': value}


def neo_response_timestamp(body):
    """Project a provider timestamp without copying arbitrary response text."""
    value = body.get('timestamp') if isinstance(body, dict) else None
    if isinstance(value, str) and re.fullmatch(
        r'[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}'
        r'(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})?', value
    ):
        return value
    return None


def candle_evidence(row, rule):
    safe = {}
    for field in ('symbol', 'tradingDate', *OHLCV):
        value = row.get(field)
        pattern = r'[A-Z0-9]{1,12}' if field == 'symbol' else r'[0-9TtZz ./+:eE-]{1,40}'
        if type(value) in (int, float) or isinstance(value, str) and re.fullmatch(pattern, value):
            safe[field] = value
        else:
            safe[field] = {'type': type(value).__name__}
    return {'rule': rule, 'provider_fields': safe}


def normalize_candles(rows, symbol, start, cutoff):
    indexed = {}
    if not isinstance(rows, list):
        raise SourceError('INVALID_SSI_CONTENT')
    for row in rows:
        if not isinstance(row, dict) or row.get('symbol') != symbol:
            raise SourceError('INVALID_SSI_SYMBOL')
        day = trading_date(row.get('tradingDate'))
        if day < start or day > cutoff or day.weekday() >= 5:
            continue
        bar = {}
        for key in OHLCV:
            try:
                bar[key] = number(row.get(key), positive=key in OHLCV[:4], whole=key == 'volume')
            except SourceError as exc:
                exc.evidence = candle_evidence(row, f'INVALID_{key.upper()}')
                raise
        o, h, low, c = (Decimal(bar[key]) for key in OHLCV[:4])
        rules = []
        if h < low:
            rules.append('HIGH_LT_LOW')
        if h < max(o, c):
            rules.append('HIGH_LT_OPEN_OR_CLOSE')
        if low > min(o, c):
            rules.append('LOW_GT_OPEN_OR_CLOSE')
        if rules:
            raise SourceError('INVALID_OHLC_RANGE', evidence=candle_evidence(row, rules))
        bar['date'] = day.isoformat()
        if day in indexed and any(Decimal(indexed[day][key]) != Decimal(bar[key]) for key in OHLCV):
            raise SourceError('CONFLICTING_SSI_DATE')
        indexed[day] = bar
    return [indexed[day] for day in sorted(indexed)]


def get_json(session, url, *, method='get', **kwargs):
    try:
        with getattr(session, method)(url, timeout=15, allow_redirects=False, **kwargs) as response:
            if response.status_code != 200:
                wait = response.headers.get('Retry-After', '') if response.status_code == 429 else ''
                reset = response.headers.get('X-RATELIMIT-RESET', '') if response.status_code == 429 else ''
                delay = int(wait) if wait.isascii() and wait.isdecimal() and len(wait) <= 10 else None
                if delay is None and reset.isascii() and reset.isdecimal() and len(reset) <= 13:
                    epoch = int(reset) / (1000 if len(reset) == 13 else 1)
                    delay = max(0, epoch - datetime.now(timezone.utc).timestamp() + 1)
                raise SourceError('HTTP_ERROR', response.status_code, retry_after=delay)
            try:
                return response.json()
            except ValueError:
                raise SourceError('INVALID_JSON', 200) from None
    except requests.exceptions.ProxyError as exc:
        # Inspect locally and emit only a fixed label, never proxy URLs or exception text.
        message = str(exc).lower()
        detail = ('CONNECTION_REFUSED' if '10061' in message or 'connection refused' in message else
                  'PROXY_AUTH_REQUIRED' if '407' in message else
                  'PROXY_CONNECT_FAILED')
        raise SourceError('PROXY_ERROR', detail=detail) from None
    except requests.exceptions.SSLError:
        raise SourceError('TLS_ERROR') from None
    except requests.exceptions.Timeout:
        raise SourceError('TIMEOUT') from None
    except requests.RequestException:
        raise SourceError('TRANSPORT_ERROR') from None


def neo_headers(session):
    load_dotenv(Path(__file__).resolve().with_name('.env'))
    headers = {'x-device': os.getenv('NEO_DEVICE', 'pier-vscode-test'),
               'x-devicetype': os.getenv('NEO_DEVICETYPE', 'chrome')}
    token = os.getenv('NEO_ACCESS_TOKEN', '').strip()
    if not token:
        user, password = os.getenv('NEO_USERNAME'), os.getenv('NEO_PASSWORD')
        if not user or not password:
            raise SourceError('MISSING_NEO_CONFIGURATION')
        payload = get_json(session, NEO_AUTH, method='post', headers=headers,
                           json={'username': user, 'password': password})
        data = payload.get('data', payload) if isinstance(payload, dict) else None
        token = (data.get('access_token') or data.get('accessToken')) if isinstance(data, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise SourceError('INVALID_NEO_TOKEN_RESPONSE', 200)
        sleep(.25)
    return {**headers, 'Authorization': f'Bearer {token}'}


def ssi_headers(session):
    load_dotenv(Path(__file__).resolve().with_name('.env'))
    key, secret = os.getenv('SSI_API_KEY'), os.getenv('SSI_API_SECRET')
    if not key or not secret:
        raise SourceError('MISSING_SSI_CONFIGURATION')
    response = get_json(session, SSI + '/auth/token', method='post',
                        json={'apiKey': key, 'apiSecret': secret})
    inner = response.get('data') if isinstance(response, dict) else None
    token = response.get('accessToken') if isinstance(response, dict) else None
    token = token or (inner.get('accessToken') if isinstance(inner, dict) else None)
    if not isinstance(token, str) or not token.strip():
        raise SourceError('INVALID_SSI_TOKEN_RESPONSE', 200)
    return {'Authorization': f'Bearer {token}'}


def ssi_page(session, headers, params, attempts):
    for attempt in range(attempts):
        try:
            return get_json(session, SSI + '/data/ohlc', headers=headers, params=params)
        except SourceError as exc:
            retryable = exc.code in ('TIMEOUT', 'TRANSPORT_ERROR') or (
                exc.http is not None and (exc.http == 429 or 500 <= exc.http <= 599))
            if not retryable or attempt + 1 == attempts or (exc.retry_after or 0) > 120:
                raise
            sleep(max(2 ** attempt, exc.retry_after or 0))


def ssi_history(session, symbol, start, cutoff, *, page_limit=20, headers=None, attempts=1,
                observe_rows=None):
    if headers is None:
        headers = ssi_headers(session)
    rows, previous = [], set()
    for page in range(1, page_limit + 1):
        sleep(.40)
        body = ssi_page(session, headers, {'symbol': symbol, 'from': start.strftime('%Y/%m/%d 00:00:00'),
                                'to': cutoff.strftime('%Y/%m/%d 23:59:59'), 'timeFrame': '1d',
                                'pageIndex': page, 'pageSize': 50}, attempts)
        items = body.get('data') if isinstance(body, dict) else None
        evidence = {'page': page, 'body_type': type(body).__name__,
                    'data_type': type(items).__name__,
                    'data_present': isinstance(body, dict) and 'data' in body}
        code = body.get('code') if isinstance(body, dict) else None
        if type(code) is int or isinstance(code, str) and re.fullmatch(r'[0-9]{1,9}', code):
            evidence['provider_code'] = code
        received = len(rows) + (len(items) if isinstance(items, list) else 0)
        # SSI documents code 204 as an empty list for Market Data.
        # At the end of pagination it does not invalidate earlier pages.
        if code in (204, '204') and (items is None or items == []):
            items = []
        elif code in (204, '204'):
            raise SourceError('INVALID_SSI_CONTENT', 200, received=received, evidence=evidence)
        if type(code) in (int, str) and str(code).isdigit() and int(code) >= 400:
            raise SourceError('SSI_BUSINESS_ERROR', 200, received=received, evidence=evidence)
        if not isinstance(items, list) or len(items) > 50:
            raise SourceError('INVALID_SSI_CONTENT', 200, received=received, evidence=evidence)
        if observe_rows is not None:
            observe_rows(items)
        try:
            signature = frozenset(trading_date(x.get('tradingDate')) for x in items if isinstance(x, dict))
            if signature and signature in previous:
                raise SourceError('REPEATED_SSI_PAGE')
            previous.add(signature)
            rows.extend(items)
            if len(items) < 50:
                return normalize_candles(rows, symbol, start, cutoff)
        except SourceError as exc:
            exc.http, exc.received = 200, received
            exc.evidence = {**evidence, **(exc.evidence or {})}
            raise
    raise SourceError('SSI_PAGE_LIMIT', 200, received=len(rows), evidence=evidence)
