"""Capture and compare NEO and SSI daily observations without opening SQLite."""
import argparse
import json
from collections import Counter
from datetime import date
from time import sleep
from uuid import uuid4

import requests

from src.data.paths import ROOT
from src.analytics.historical_scan import compare_observation
from src.data.scan import load_vn100
from src.neo_api.sources import (NEO, SourceError, candle_evidence, get_json, neo_headers, neo_response_timestamp, number,
                     ssi_headers, ssi_history, stamp, stock_rows, trading_date)

FIELDS = dict(open="openPrice", high="highPrice", low="lowPrice",
              close="closePrice", volume="totalTradingVolume")
STOP_ERRORS = {"PROXY_ERROR", "TLS_ERROR"}


def append(path, record):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\n")


def error_fields(exc):
    return dict(error=exc.code, http_status=exc.http, detail=exc.detail)


def capture_neo(session, target, symbols, path):
    captured = {}
    try:
        headers = neo_headers(session)
    except SourceError as exc:
        append(path, dict(stage="auth", queried_at=stamp(), **error_fields(exc)))
        return captured
    for offset in range(0, len(symbols), 10):
        batch = symbols[offset:offset + 10]
        sleep(.25)
        queried_at = stamp()
        timestamp = None
        http_status = None
        try:
            body = get_json(session, NEO + "/stock/stockDetail", headers=headers, params={
                "marketCode": "HOSE", "symbols": ",".join(batch), "stockType": "ST",
                "pageNo": 1, "pageSize": len(batch),
            })
            http_status = 200
            timestamp = neo_response_timestamp(body)
            rows = stock_rows(body)
        except SourceError as exc:
            error = error_fields(exc)
            if http_status is not None:
                error["http_status"] = http_status
            append(path, dict(symbols=batch, queried_at=queried_at, response_timestamp=timestamp, **error))
            if exc.code in STOP_ERRORS or exc.http in (401, 403, 429):
                break
            continue
        for symbol in batch:
            matches = [row for row in rows if isinstance(row, dict)
                       and row.get("symbol") == symbol and row.get("marketCode") == "HOSE"]
            record = dict(symbol=symbol, marketCode="HOSE", queried_at=queried_at,
                          response_timestamp=timestamp, http_status=200, matching_rows=len(matches))
            if len(matches) == 1:
                row = matches[0]
                try:
                    record["tradingDate"] = trading_date(row.get("tradingDate")).isoformat()
                except SourceError as exc:
                    record["error"] = exc.code
                else:
                    if record["tradingDate"] != target.isoformat():
                        record["error"] = "WRONG_TRADING_DATE"
                fields = record["fields"] = {}
                issues = record["field_errors"] = {}
                for key, provider_key in FIELDS.items():
                    if row.get(provider_key) is None:
                        issues[key] = "MISSING_FIELD"
                        continue
                    try:
                        fields[provider_key] = number(row[provider_key],
                                                      positive=key != "volume", whole=key == "volume")
                    except SourceError as exc:
                        issues[key] = exc.code
            else:
                record["error"] = "MISSING_OR_DUPLICATE_STOCK"
            append(path, record)
            captured[symbol] = record
    return captured


def capture_ssi(session, target, symbols, path):
    captured = {}
    try:
        headers = ssi_headers(session)
    except SourceError as exc:
        append(path, dict(stage="auth", queried_at=stamp(), **error_fields(exc)))
        return captured
    for symbol in ("VNINDEX", *symbols):
        provider_rows = []
        record = dict(symbol=symbol, queried_at=stamp(), provider_rows=provider_rows)
        try:
            bars = ssi_history(
                session, symbol, target, target, headers=headers,
                observe_rows=lambda rows: provider_rows.extend(
                    candle_evidence(row, None)["provider_fields"] for row in rows if isinstance(row, dict)
                ),
            )
            record["bar"] = bars[0] if bars else None
            if not bars:
                record["error"] = "TARGET_DAILY_BAR_MISSING"
        except SourceError as exc:
            record.update(error_fields(exc))
        append(path, record)
        captured[symbol] = record
        if record.get("error") in STOP_ERRORS or record.get("http_status") in (401, 403, 429):
            break
    return captured


def compare_symbol(symbol, target, neo, ssi):
    row = dict(symbol=symbol, status="INCOMPLETE", fields={})
    bar = ssi.get("bar") or {}
    row.update(neo_date=neo.get("tradingDate"), ssi_date=bar.get("date"),
               neo_error=neo.get("error"), ssi_error=ssi.get("error"),
               neo_field_errors=neo.get("field_errors", {}))
    if row["neo_date"] != target or row["ssi_date"] != target:
        return row
    for key, provider_key in FIELDS.items():
        left, right = neo.get("fields", {}).get(provider_key), bar.get(key)
        if left is None or right is None:
            row["fields"][key] = dict(neo=left, ssi=right, status="MISSING")
            continue
        left, right, delta = compare_observation(left, right, integral=key == "volume")
        row["fields"][key] = dict(neo=str(left), ssi=str(right), delta=str(delta),
                                  neo_to_ssi_ratio=str(left / right) if right else None,
                                  status="MATCH" if not delta else "DIFFERENT")
    statuses = {value["status"] for value in row["fields"].values()}
    if "DIFFERENT" in statuses:
        row["status"] = "DIFFERENT"
    elif statuses == {"MATCH"}:
        row["status"] = "MATCH"
    return row


def audit(session, target, symbols, folder):
    day = target.isoformat()
    neo = capture_neo(session, target, symbols, folder / "neo_stock_detail.jsonl")
    ssi = capture_ssi(session, target, symbols, folder / "ssi_daily_ohlcv.jsonl")
    rows = [compare_symbol(symbol, day, neo.get(symbol, {}), ssi.get(symbol, {}))
            for symbol in symbols]
    counts = Counter(row["status"] for row in rows)
    report = dict(target_date=day, completed_at=stamp(), expected_symbols=len(symbols),
                  comparison_basis="Exact provider values; units, adjustment basis and volume scope unverified",
                  neo_target_date=sum(record.get("tradingDate") == day for record in neo.values()),
                  ssi_target_date=sum((ssi.get(symbol, {}).get("bar") or {}).get("date") == day
                                      for symbol in symbols),
                  exact_matches=counts["MATCH"], discrepancies=counts["DIFFERENT"],
                  incomplete=counts["INCOMPLETE"],
                  fields={key: dict(Counter(row["fields"].get(key, {}).get("status", "MISSING")
                                            for row in rows)) for key in FIELDS},
                  vnindex=ssi.get("VNINDEX"), rows=rows)
    (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return {key: value for key, value in report.items() if key != "rows"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    target = parser.parse_args().date
    symbols = load_vn100(target)
    folder = ROOT / "reports" / f"neo_ssi_audit_{target}_{uuid4().hex[:12]}"
    folder.mkdir()
    print(json.dumps({"audit_directory": str(folder)}), flush=True)
    with requests.Session() as session:
        print(json.dumps(audit(session, target, symbols, folder), indent=2))


if __name__ == "__main__":
    main()
