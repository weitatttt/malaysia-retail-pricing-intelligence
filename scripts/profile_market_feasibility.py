r"""Phase 1.3: same-day outlet comparison feasibility, not a pricing engine.
Run: .venv\Scripts\python.exe scripts\profile_market_feasibility.py
Requires the unchanged Phase 1.2 script, source manifest and completed profile.
No new downloads, packages, or source writes. Output: outputs/discovery/market_feasibility.json.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from collections import Counter
from pathlib import Path

import duckdb
import profile_data_quality as dq

ROOT, OUT = dq.ROOT, dq.OUT
THRESHOLDS = (2, 3, 5)
MARKET = 'date, item_code, state, district, premise_type'


def build_peers(con):
    # Each retained row is one outlet/item/day. No large pairwise self-join.
    # Name normalization is ONLY a diagnostic proxy, never a chain identifier.
    con.execute(f'''CREATE TEMP TABLE peer_counts AS
      WITH keyed AS (
        SELECT date, premise_code, item_code, price, state, district, premise_type,
          item_group, item_category, lower(regexp_replace(trim(premise), '\\s+', ' ', 'g')) AS name_key
        FROM valid_prices
      )
      SELECT *, count(*) OVER (PARTITION BY {MARKET})-1 AS n_peers,
        count(*) OVER (PARTITION BY {MARKET})-
        count(*) OVER (PARTITION BY {MARKET}, name_key) AS n_peers_different_name
      FROM keyed''')


def add_rates(row):
    n = row['target_rows']
    for key in ('zero_peers', 'ge_2', 'ge_3', 'ge_5', 'different_name_ge_3'):
        row[key + '_pct'] = round(100 * row[key] / n, 4) if n else None
    return row


def coverage(con, dimensions=()):
    dims = ', '.join(dimensions)
    prefix = dims + ', ' if dims else ''
    group = ' GROUP BY ' + dims + ' ORDER BY ' + dims if dims else ''
    sql = f'''SELECT {prefix}count(*) AS target_rows,
        count(*) FILTER (WHERE n_peers=0) AS zero_peers,
        count(*) FILTER (WHERE n_peers>=2) AS ge_2,
        count(*) FILTER (WHERE n_peers>=3) AS ge_3,
        count(*) FILTER (WHERE n_peers>=5) AS ge_5,
        count(*) FILTER (WHERE n_peers_different_name>=3) AS different_name_ge_3,
        count(DISTINCT premise_code) AS outlets,
        count(DISTINCT item_code) AS items
      FROM peer_counts{group}'''
    rows = [add_rates(x) for x in dq.query(con, sql)]
    for x in rows:
        dq.require(x['target_rows'] >= x['ge_2'] >= x['ge_3'] >= x['ge_5'] >= 0, 'Coverage nesting failed')
        dq.require(x['different_name_ge_3'] <= x['ge_3'], 'Name exclusion increased coverage')
        dq.require(x['zero_peers'] + x['ge_2'] <= x['target_rows'], 'Peer buckets overlap')
    return rows if dims else rows[0]


def persistence(con):
    # Counts comparability opportunities, not persistence of price gaps.
    con.execute('''CREATE TEMP TABLE series_coverage AS SELECT premise_code, item_code,
        count(*) AS observed_days,
        count(*) FILTER (WHERE n_peers>=2) AS eligible_2,
        count(*) FILTER (WHERE n_peers>=3) AS eligible_3,
        count(*) FILTER (WHERE n_peers>=5) AS eligible_5
        FROM peer_counts GROUP BY premise_code,item_code''')
    out = {'observed_series': dq.one(con, 'SELECT count(*) AS n_series, sum(observed_days)::BIGINT AS rows FROM series_coverage'),
           'by_observed_days': dq.query(con, 'SELECT observed_days,count(*) AS n_series FROM series_coverage GROUP BY observed_days ORDER BY observed_days')}
    out['by_threshold'] = []
    for k in THRESHOLDS:
        c = f'eligible_{k}'
        out['by_threshold'].append({'minimum_peers': k, **dq.one(con, f'''SELECT count(*) AS denominator_series,
            count(*) FILTER (WHERE {c}>=1) AS at_least_one_eligible_day,
            count(*) FILTER (WHERE {c}>=2) AS at_least_two_eligible_days,
            count(*) FILTER (WHERE {c}>=3) AS at_least_three_eligible_days,
            count(*) FILTER (WHERE {c}>=7) AS at_least_seven_eligible_days,
            count(*) FILTER (WHERE {c}>=14) AS at_least_fourteen_eligible_days,
            sum({c})::BIGINT AS eligible_observations FROM series_coverage'''),
            'eligible_day_distribution': dq.query(con, f'SELECT {c} AS eligible_days,count(*) AS n_series FROM series_coverage GROUP BY {c} ORDER BY {c}')})
    return out


def composition(con, daily, month):
    # Jaccard of outlet-item sets on pairs of calendar days. Exact unique keys.
    # Missing coverage is explicit; no interpolation, no inferred price change.
    counts = {date.fromisoformat(x['date']):x['valid_rows'] for x in daily}
    output = {}
    for lag in (1, 7):
        rows = dq.query(con, '''SELECT a.date AS current_date, count(*) AS intersection_n
            FROM peer_counts a JOIN peer_counts b ON a.premise_code=b.premise_code
              AND a.item_code=b.item_code AND b.date=a.date-CAST(? AS INTEGER)
            GROUP BY a.date ORDER BY a.date''', [lag])
        intersections = {x['current_date']: x['intersection_n'] for x in rows}
        result = []
        for current in sorted(counts):
            previous = current-timedelta(days=lag)
            if previous not in counts:
                continue
            a,b = counts[previous],counts[current]
            shared = intersections.get(current,0)
            union = a+b-shared
            dq.require(0<=shared<=min(a,b),'Panel overlap invalid')
            result.append({'previous_date':previous,'current_date':current,'previous_rows':a,'current_rows':b,
              'shared_outlet_item_pairs':shared,'union_pairs':union,
              'both_days_observed':bool(a and b),
              'jaccard': round(shared/union,6) if a and b else None,
              'previous_panel_retained_pct':round(100*shared/a,4) if a and b else None,
              'current_panel_also_previous_pct':round(100*shared/b,4) if a and b else None})
        output[f'lag_{lag}_calendar_days'] = result
    return output


def independent_check(con, limit=120):
    # Deterministic bounded real-data sample, covering zero and nonzero peer counts
    # as well as varying coverage. Python computes direct sets independently of SQL windows.
    sampled = dq.query(con, '''WITH ranked AS (
        SELECT *, row_number() OVER (PARTITION BY CASE WHEN n_peers=0 THEN 0 WHEN n_peers=1 THEN 1
          WHEN n_peers<=4 THEN 2 ELSE 3 END ORDER BY date,item_code,state,district,premise_type,premise_code) AS rn
        FROM peer_counts)
        SELECT date,premise_code,item_code,state,district,premise_type,price,name_key,n_peers,n_peers_different_name
        FROM ranked WHERE rn<=? ORDER BY date,item_code,premise_code''',[limit//4])
    dq.require(bool(sampled),'No targets sampled')
    strata=Counter()
    for t in sampled:
        peers = dq.query(con, '''SELECT premise_code,premise,price FROM valid_prices WHERE date=? AND item_code=?
            AND state=? AND district=? AND premise_type=? AND premise_code<>?''',
            [t['date'],t['item_code'],t['state'],t['district'],t['premise_type'],t['premise_code']])
        # The independent check uses Python whitespace normalization. Python and SQL
        # may disagree on Unicode whitespace; fail visibly rather than hide mismatch.
        norm=lambda s:' '.join(s.strip().lower().split())
        ids={p['premise_code'] for p in peers}
        diff={p['premise_code'] for p in peers if norm(p['premise'])!=norm(t['name_key'])}
        dq.require(t['premise_code'] not in ids and len(ids)==len(peers),'Self or duplicate peer')
        dq.require(len(ids)==t['n_peers'],'Independent peer-count mismatch')
        dq.require(len(diff)==t['n_peers_different_name'],'Independent name diagnostic mismatch; inspect whitespace/Unicode')
        strata['0' if len(ids)==0 else '1' if len(ids)==1 else '2-4' if len(ids)<=4 else '5+']+=1
    return {'passed':True,'sampled_targets':len(sampled),'peer_count_strata':dict(strata),
            'method':'Direct filtered valid_prices query + distinct Python sets; deterministic sample, not random.'}


def fixture():
    with duckdb.connect() as con:
        con.execute('''CREATE TABLE valid_prices(date DATE,premise_code BIGINT,item_code BIGINT,price DOUBLE,
           premise VARCHAR,state VARCHAR,district VARCHAR,premise_type VARCHAR,item_group VARCHAR,item_category VARCHAR)''')
        con.execute("""INSERT INTO valid_prices VALUES
          ('2026-10-10',1,1,12,'Chain A','S','D','Supermarket','G','C'),
          ('2026-10-10',2,1,9,' chain  A ','S','D','Supermarket','G','C'),
          ('2026-10-10',3,1,10,'B','S','D','Supermarket','G','C'),
          ('2026-10-10',4,1,11,'C','S','D','Supermarket','G','C'),
          ('2026-10-10',5,1,4,'Other type','S','D','Wet Market','G','C'),
          ('2026-10-10',6,1,4,'Other state','S2','D','Supermarket','G','C'),
          ('2026-10-10',7,1,4,'Other district','S','D2','Supermarket','G','C'),
          ('2026-10-10',2,2,2,' chain  A ','S','D','Supermarket','G','C'),
          ('2026-10-11',1,1,12,'Chain A','S','D','Supermarket','G','C'),
          ('2026-10-11',3,1,10,'B','S','D','Supermarket','G','C')""")
        build_peers(con)
        v=coverage(con)
        dq.require((v['target_rows'],v['zero_peers'],v['ge_2'],v['ge_3'],v['ge_5'],v['different_name_ge_3'])==(10,4,4,4,0,2),'Fixture coverage mismatch')
        target=dq.one(con,"SELECT n_peers,n_peers_different_name FROM peer_counts WHERE date='2026-10-10' AND premise_code=1 AND item_code=1")
        dq.require(target=={'n_peers':3,'n_peers_different_name':2},'Fixture self/name exclusion mismatch')
        # Median is checked on the hand-labelled fixture only; real benchmark values are not yet built.
        prices=[p[0] for p in con.execute("""SELECT price FROM valid_prices WHERE date='2026-10-10' AND item_code=1
            AND state='S' AND district='D' AND premise_type='Supermarket' AND premise_code<>1""").fetchall()]
        median=statistics.median(prices)
        dq.require(median==10 and math.isclose((12-median)/median,0.2),'Fixture median example mismatch')
        ps=persistence(con)
        dq.require(ps['observed_series']['n_series']==8 and ps['by_threshold'][1]['at_least_one_eligible_day']==4
                   and ps['by_threshold'][1]['at_least_two_eligible_days']==0,'Fixture series counts mismatch')
        daily=[{'date':'2026-10-09','valid_rows':0},{'date':'2026-10-10','valid_rows':8},{'date':'2026-10-11','valid_rows':2}]
        overlap=composition(con,daily,'2026-10')['lag_1_calendar_days']
        dq.require(overlap[0]['jaccard'] is None and overlap[1]['shared_outlet_item_pairs']==2 and overlap[1]['jaccard']==0.25,'Fixture panel overlap mismatch')
        independent_check(con)
    return {'passed':True,'fixture_rows':10,'expected_zero_peer_targets':4,'expected_targets_with_at_least_3_peers':4,
            'hand_calculated_median':10,'hand_calculated_gap_pct':20,'checks':['exact item/day/state/district/type matching','self exclusion','same-name diagnostic','zero-peer denominator','persistence opportunity counts','calendar panel overlap','independent direct counts']}


def quarantine_breakdown(con):
    return {dim:dq.query(con,f'''SELECT {dim},sum(raw_n)::BIGINT AS raw_rows,
          coalesce(sum(raw_n) FILTER (WHERE disposition<>'retained'),0)::BIGINT AS quarantined_rows,
          round(100.0*coalesce(sum(raw_n) FILTER (WHERE disposition<>'retained'),0)/sum(raw_n),4) AS quarantine_pct
          FROM classified GROUP BY {dim} ORDER BY {dim}''')
          for dim in ('date','state','premise_type')}


def main():
    started=time.perf_counter()
    print('Running hand-labelled matched-market fixture...',flush=True)
    synthetic=fixture()
    print('  PASS',flush=True)
    mp,qp=OUT/'source_manifest.json',OUT/'data_quality_profile.json'
    manifest=json.loads(mp.read_text(encoding='utf-8'))
    prior=json.loads(qp.read_text(encoding='utf-8'))
    month=manifest['month']
    dq.require(prior['month']==month and prior['source_manifest_sha256']==dq.sha256_file(mp),'Manifest differs from reviewed quality profile')
    dq.require(prior['script_sha256']==dq.sha256_file(Path(dq.__file__)),'Quality script changed; rerun Phase 1.2 before continuing')
    dq.require(prior['synthetic_checks']['passed'] and prior['results']['reconciliation']['checks_passed'],'Prior quality gate did not pass')
    with duckdb.connect() as con:
        con.execute('SET threads=2')
        con.execute("SET memory_limit='1GB'")
        print('Verifying source snapshots and rebuilding retained observations...',flush=True)
        sources=dq.verify_and_load(con,manifest)
        dq.build_quality_tables(con,month)
        rec=dq.reconciliation(con,month)
        for key in ('source_rows','retained_keys','duplicates_removed','quarantined_rows'):
            dq.require(rec[key]==prior['results']['reconciliation'][key],f'Quality reconciliation changed: {key}')
        print('Building same-day outlet peer counts...',flush=True)
        build_peers(con)
        total=coverage(con)
        dq.require(total['target_rows']==rec['retained_keys'],'Coverage denominator differs from retained rows')
        hist=dq.query(con,'SELECT n_peers,count(*) AS target_rows FROM peer_counts GROUP BY n_peers ORDER BY n_peers')
        dq.require(sum(x['target_rows'] for x in hist)==total['target_rows'],'Peer histogram reconciliation failed')
        for k in THRESHOLDS:
            dq.require(sum(x['target_rows'] for x in hist if x['n_peers']>=k)==total[f'ge_{k}'],'Peer histogram threshold mismatch')
        groups={name:coverage(con,dims) for name,dims in [('by_market',('state','district')),('by_premise_type',('premise_type',)),('by_market_type',('state','district','premise_type')),('by_category',('item_group','item_category')),('by_item',('item_code',)),('by_date',('date',))]}
        for name,rows in groups.items():
            for key in ('target_rows','zero_peers','ge_2','ge_3','ge_5','different_name_ge_3'):
                dq.require(sum(x[key] for x in rows)==total[key],f'{name} fails {key} reconciliation')
        print('Measuring repeat comparability and sample composition...',flush=True)
        series=persistence(con)
        dq.require(series['observed_series']['rows']==total['target_rows'],'Series denominator mismatch')
        for x in series['by_threshold']:
            dq.require(x['eligible_observations']==total[f"ge_{x['minimum_peers']}"],'Series threshold reconciliation failed')
            dq.require(sum(y['n_series'] for y in x['eligible_day_distribution'])==series['observed_series']['n_series'],'Series distribution mismatch')
        panels=composition(con,prior['results']['daily_coverage'],month)
        quarantine=quarantine_breakdown(con)
        for dim, rows in quarantine.items():
            dq.require(sum(x['raw_rows'] for x in rows)==rec['source_rows'] and sum(x['quarantined_rows'] for x in rows)==rec['quarantined_rows'],f'Quarantine {dim} reconciliation failed')
        # Item descriptions and units are retained without merging item codes.
        items=dq.query(con,'''SELECT item_code,any_value(item) AS item,any_value(unit) AS unit,
          any_value(item_group) AS item_group,any_value(item_category) AS item_category
          FROM valid_prices GROUP BY item_code ORDER BY item_code''')
        lookup={x['item_code']:x for x in items}
        for x in groups['by_item']:
            x.update(lookup[x['item_code']])
        print('Independently checking a bounded sample of real target comparisons...',flush=True)
        sample=independent_check(con)
        print('  PASS',flush=True)
    report={'phase':'1.3 same-day outlet-level feasibility probe','month':month,
      'generated_at_utc':datetime.now(timezone.utc).isoformat(),'source_manifest_sha256':dq.sha256_file(mp),
      'quality_profile_sha256':dq.sha256_file(qp),'quality_script_sha256':dq.sha256_file(Path(dq.__file__)),
      'script_sha256':dq.sha256_file(Path(__file__)),'duckdb_version':duckdb.__version__,'python_version':sys.version,
      'elapsed_seconds_including_tests':round(time.perf_counter()-started,3),
      'runtime_settings':{'threads':2,'memory_limit':'1GB (DuckDB setting, not measured peak memory)'},
      'definitions':[
        'Target denominator: all retained outlet-item-day observations, including those without peers. Same exact item code, date, state, district and premise type. Exclude target outlet; no chain identities verified.',
        'At least 2/3/5 distinct other outlets are illustrative coverage thresholds, not final acceptance criteria. Outlet peers are not necessarily independent competitors.',
        'Different-name diagnostic excludes all peers sharing normalized premise name; this is NOT external-chain exclusion and cannot certify competitor independence.',
        'One observation per outlet/item/day; no pooled cross-day averages. Persistence measures repeat eligibility, not persistent price gaps.',
        'Panel overlap compares outlet-item sets at calendar lags 1 and 7; missing days have null overlap ratios. It measures sample composition, not sampling probabilities.',
        'Quarantine rates by date/state/type use raw rows, not items or outlets. Unknown product codes cannot be assigned categories reliably.',
        'Same item code is a necessary matching condition, not proof of physical equivalence. No final benchmarks, forecast, pricing recommendations or commercial effects established.',
        'Prior-only window feasibility, chain verification, and basket feasibility are not measured here; decide whether to run them after reviewing same-day evidence.'
      ],'sources':sources,'synthetic_checks':synthetic,'independent_sample_checks':sample,'reconciliation':rec,
      'overall':total,'peer_count_histogram':hist,'coverage_breakdowns':groups,'repeat_comparability':series,
      'panel_overlap':panels,'quarantine_breakdown':quarantine}
    OUT.mkdir(parents=True,exist_ok=True)
    target=OUT/'market_feasibility.json'
    tmp=target.with_suffix('.json.part')
    tmp.write_text(json.dumps(dq.clean_json(report),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    os.replace(tmp,target)
    print(f"Targets: {total['target_rows']:,} | No peers: {total['zero_peers']:,}")
    for k in THRESHOLDS:
        print(f"At least {k} peers: {total[f'ge_{k}']:,} ({total[f'ge_{k}_pct']:.2f}%)")
    print(f'Saved: {target.relative_to(ROOT)}')
    print('Next: review evidence before defining final methodology.')


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(f'FEASIBILITY FAILED: {type(exc).__name__}: {exc}',file=sys.stderr)
        print('No new completed report published. Send the error; do not use a previous report as fresh.',file=sys.stderr)
        raise
