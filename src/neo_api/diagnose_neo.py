"""Read-only NEO REST snapshot diagnostics."""
import argparse
import json
import re
from datetime import date

import requests

from src.data.scan import load_vn100
from src.neo_api.sources import (NEO, SourceError, get_json, neo_headers, neo_response_timestamp,
                     normalize_status, stamp, stock_rows, trading_date)


def market_status(body, market, report):
    data = body.get("data") if isinstance(body, dict) else None
    rows = data if isinstance(data, list) else []
    codes = [row.get("marketStatus") for row in rows
             if isinstance(row, dict) and row.get("marketCode") == market]
    report["hose_raw"] = [
        code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9 \t]{1,16}", code)
        else None for code in codes
    ]
    return normalize_status(body, market)


def stock_date(body, market, symbol):
    rows = [row for row in stock_rows(body) if isinstance(row, dict)
            and row.get("marketCode") == market and row.get("symbol") == symbol]
    if len(rows) != 1:
        raise SourceError("MISSING_OR_DUPLICATE_STOCK")
    return {"tradingDate": trading_date(rows[0].get("tradingDate")).isoformat()}


def probe(session, headers, path, params, parse):
    report = {"queried_at": stamp(), "http_status": None, "response_timestamp": None}
    try:
        body = get_json(session, NEO + path, headers=headers, params=params)
        report["http_status"] = 200
        report["response_timestamp"] = neo_response_timestamp(body)
        report["parser"] = parse(body, report)
    except SourceError as exc:
        if report["http_status"] is None:
            report["http_status"] = exc.http
        report["error"] = exc.code
        if exc.detail:
            report["detail"] = exc.detail
    report["completed_at"] = stamp()
    return report


def diagnose(session, target, symbol):
    market = "HOSE"
    result = {"target_date": target.isoformat(), "symbol": symbol, "queried_at": stamp()}
    try:
        headers = neo_headers(session)
    except SourceError as exc:
        result["auth"] = {"error": exc.code, "http_status": exc.http, "detail": exc.detail}
        return result

    status = result["marketStatus"] = probe(
        session, headers, "/market/marketStatus", {"marketCode": market},
        lambda body, report: market_status(body, market, report),
    )
    if status["http_status"] is not None and status["http_status"] not in (401, 403, 429):
        stock = result["stockDetail"] = probe(
            session, headers, "/stock/stockDetail",
            {"marketCode": market, "symbols": symbol, "stockType": "ST", "pageNo": 1, "pageSize": 1},
            lambda body, _: stock_date(body, market, symbol),
        )
        if "parser" in stock:
            stock["matches_target_date"] = stock["parser"]["tradingDate"] == target.isoformat()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    with requests.Session() as session:
        result = diagnose(session, args.date, load_vn100(args.date)[0])
    print(json.dumps(result, indent=2))
