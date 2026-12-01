"""Read-only aggregation of saved SSI_ONLY PVRM-1.0 results."""

import json
from datetime import date

RESEARCH_END = date(2026, 11, 26)
PERIODS = {'1 năm': 1, '3 năm': 3, '5 năm': 5, 'Toàn bộ lịch sử': None}

# Require evidence of PVRM-1.0 for the scan and the saved 1.5 threshold for each row.
# Select one basket-wide scan per day before counting any symbol.
HISTORY_SQL = """
WITH basket AS (SELECT value AS symbol FROM json_each(:basket)),
eligible AS (
    SELECT s.target_date AS day, s.scan_id, s.started_at,
           count(*) AS compatible,
           sum(CASE WHEN json_extract(n.result,'$.status')='OK'
                     AND json_type(n.result,'$.n') IN ('true','false')
                     AND json_type(n.result,'$.s') IN ('true','false')
                    THEN 1 ELSE 0 END) AS valid
    FROM historical_scans h JOIN scans s USING(scan_id)
    JOIN pvrm_market_results m ON m.scan_id=s.scan_id AND m.version='PVRM-1.0'
    JOIN ns_results n ON n.scan_id=s.scan_id AND rtrim(n.threshold, '0') = '1.5'
    JOIN basket b ON b.symbol=n.symbol
    WHERE h.source='SSI_ONLY' AND h.universe_effective_date=:effective
      AND s.target_date BETWEEN :start AND :end
      AND json_valid(n.result) AND json_type(n.result)='object'
      AND NOT EXISTS (
          SELECT 1 FROM ns_results x WHERE x.scan_id=s.scan_id
            AND rtrim(x.threshold, '0') <> '1.5'
      )
    GROUP BY s.scan_id
), ranked AS (
    SELECT *, row_number() OVER (
       PARTITION BY day ORDER BY compatible DESC, valid DESC, started_at DESC, scan_id DESC
    ) AS priority FROM eligible
), days AS (
    SELECT scan_id,day FROM ranked WHERE priority=1
), outcomes AS (
    SELECT n.symbol, count(*) AS valid,
           sum(json_extract(n.result,'$.n')) AS p,
           sum(json_extract(n.result,'$.s')) AS v,
           sum(json_extract(n.result,'$.n') AND json_extract(n.result,'$.s')) AS both
    FROM days JOIN ns_results n USING(scan_id) JOIN basket b USING(symbol)
    WHERE json_valid(n.result) AND json_extract(n.result,'$.status')='OK'
      AND json_type(n.result,'$.n') IN ('true','false')
      AND json_type(n.result,'$.s') IN ('true','false')
    GROUP BY n.symbol
), bounds AS (SELECT count(*) AS sessions, min(day) AS first, max(day) AS last FROM days)
SELECT b.symbol, coalesce(o.valid,0), coalesce(o.p,0), coalesce(o.v,0), coalesce(o.both,0),
       sessions, first, last
FROM basket b LEFT JOIN outcomes o USING(symbol) CROSS JOIN bounds ORDER BY b.symbol
"""


def ratio(count, total):
    return count / total if total else None


def history_stats(conn, universe, period):
    years = PERIODS[period]
    start = RESEARCH_END.replace(year=RESEARCH_END.year - years) if years else None
    params = dict(start=start.isoformat() if start else '0001-01-01', end=RESEARCH_END.isoformat(),
                  basket=json.dumps(universe['symbols']), effective=universe['effective_date'])
    rows = conn.execute(HISTORY_SQL, params).fetchall()
    sessions, first, last = rows[0][5:]
    stats = []
    for symbol, valid, p, v, both, *_ in rows:
        either = p + v - both
        stats.append(dict(symbol=symbol, valid=valid, p=p, v=v, both=both, either=either,
                          p_rate=ratio(p, valid), v_rate=ratio(v, valid), both_rate=ratio(both, valid),
                          either_rate=ratio(either, valid), coverage=ratio(valid, sessions) if valid else None))
    return dict(start=start.isoformat() if start else None, first=first, last=last,
                sessions=sessions, rows=stats)
