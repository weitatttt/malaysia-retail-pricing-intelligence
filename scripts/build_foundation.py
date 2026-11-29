"""Versioned monthly analytical snapshot. Reuses discovery quality contract.
Run from project root; rerun unchanged inputs to verify and reuse output.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import calendar
import hashlib
import json
import os
import shutil
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import profile_data_quality as dq

ROOT = dq.ROOT
TABLES = {
    'fact_price': '''SELECT date,premise_code,item_code,candidate_price AS price,raw_n AS source_row_count
                     FROM classified WHERE disposition='retained' ''',
    'dim_item': '''SELECT DISTINCT item_code,item,unit,item_group,item_category FROM valid_prices''',
    'dim_premise': '''SELECT DISTINCT premise_code,premise,address,premise_type,state,district FROM valid_prices''',
    'dim_date': '''SELECT c.date, (v.date IS NOT NULL) AS has_retained_observations
                    FROM month_calendar c LEFT JOIN (SELECT DISTINCT date FROM valid_prices) v USING(date)''',
    'quarantine': '''SELECT e.date,e.premise_code,e.item_code,e.price,e.n AS source_row_count,
                     c.disposition,c.item_status,c.premise_status
                     FROM exact_groups e JOIN classified c ON e.date IS NOT DISTINCT FROM c.date
                     AND e.premise_code IS NOT DISTINCT FROM c.premise_code
                     AND e.item_code IS NOT DISTINCT FROM c.item_code
                     WHERE c.disposition<>'retained' ''',
}

def require(ok, message):
    if not ok: raise RuntimeError(message)


def now(): return datetime.now(timezone.utc).isoformat()


def dump(path, payload):
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def count(con, sql): return con.execute(sql).fetchone()[0]


def difference(con, a, b):
    return count(con, f'SELECT count(*) FROM (({a}) EXCEPT ALL ({b})) AS differences')


def make_calendar(con, month):
    year, mon = map(int, month.split('-'))
    days = calendar.monthrange(year, mon)[1]
    con.execute('CREATE TEMP TABLE month_calendar(date DATE)')
    con.executemany('INSERT INTO month_calendar VALUES (?)', [(date(year,mon,d),) for d in range(1,days+1)])
    return days


def read_query(path): return f'SELECT * FROM read_parquet({dq.lit(path.as_posix())})'


def export_tables(con, folder, month, rec):
    days = make_calendar(con, month)
    metrics = {}
    for name, sql in TABLES.items():
        p = folder / f'{name}.parquet'
        con.execute(f'COPY ({sql}) TO {dq.lit(p.as_posix())} (FORMAT PARQUET, COMPRESSION ZSTD)')
        actual = read_query(p)
        schema = con.execute(f'DESCRIBE {actual}').fetchall()
        expected = con.execute(f'DESCRIBE {sql}').fetchall()
        require([x[:2] for x in schema]==[x[:2] for x in expected], f'{name}: schema roundtrip mismatch')
        require(difference(con,sql,actual)==0 and difference(con,actual,sql)==0, f'{name}: parquet roundtrip mismatch')
        con.execute(f'CREATE TEMP VIEW snap_{name} AS {actual}')
        metrics[name] = {'rows':count(con,f'SELECT count(*) FROM snap_{name}'),'bytes':p.stat().st_size,
                         'sha256':dq.sha256_file(p),'schema':{x[0]:x[1] for x in schema}}
    require(metrics['fact_price']['rows']==rec['retained_keys'],'Fact count mismatch')
    require(metrics['dim_date']['rows']==days,'Calendar count mismatch')
    for name,key in [('dim_item','item_code'),('dim_premise','premise_code'),('dim_date','date')]:
        require(count(con,f'SELECT count(DISTINCT {key}) FROM snap_{name}')==metrics[name]['rows'],f'{name}: invalid dimension grain')
    require(count(con,'SELECT count(*) FROM (SELECT DISTINCT date,premise_code,item_code FROM snap_fact_price)')==rec['retained_keys'],'Fact grain mismatch')
    require(count(con,'SELECT coalesce(sum(source_row_count-1),0) FROM snap_fact_price')==rec['duplicates_removed'],'Duplicate accounting mismatch')
    require(count(con,'SELECT coalesce(sum(source_row_count),0) FROM snap_quarantine')==rec['quarantined_rows'],'Quarantine accounting mismatch')
    reconstructed = '''SELECT f.date,f.premise_code,f.item_code,f.price,i.item,i.unit,i.item_group,i.item_category,
                            p.premise,p.address,p.premise_type,p.state,p.district
                       FROM snap_fact_price f JOIN snap_dim_item i USING(item_code)
                       JOIN snap_dim_premise p USING(premise_code) JOIN snap_dim_date d ON f.date=d.date'''
    require(difference(con,'SELECT * FROM valid_prices',reconstructed)==0 and difference(con,reconstructed,'SELECT * FROM valid_prices')==0,'Star schema reconstruction mismatch')
    require(count(con,'SELECT coalesce(sum(source_row_count),0) FROM snap_fact_price')+count(con,'SELECT coalesce(sum(source_row_count),0) FROM snap_quarantine')==rec['source_rows'],'Persisted source-row reconciliation failed')
    # Explicitly verify lossless reconstruction of all source observation multiplicities.
    raw_grouped='SELECT date,premise_code,item_code,price,count(*) AS n FROM raw_prices GROUP BY ALL'
    persisted='''SELECT date,premise_code,item_code,price,source_row_count AS n FROM snap_fact_price
                 UNION ALL SELECT date,premise_code,item_code,price,source_row_count AS n FROM snap_quarantine'''
    require(difference(con,raw_grouped,persisted)==0 and difference(con,persisted,raw_grouped)==0,'Raw multiplicity reconstruction mismatch')
    return metrics


def fixture():
    with tempfile.TemporaryDirectory() as d, duckdb.connect() as con:
        con.execute('CREATE TABLE raw_prices(date DATE,premise_code BIGINT,item_code BIGINT,price DOUBLE)')
        con.execute('CREATE TABLE raw_items(item_code BIGINT,item VARCHAR,unit VARCHAR,item_group VARCHAR,item_category VARCHAR)')
        con.execute('CREATE TABLE raw_premises(premise_code BIGINT,premise VARCHAR,address VARCHAR,premise_type VARCHAR,state VARCHAR,district VARCHAR)')
        con.execute("INSERT INTO raw_items VALUES (1,'Chicken','1kg','Fresh','Meat')")
        con.execute("INSERT INTO raw_premises VALUES (1,'A','A','Supermarket','S','D'),(2,'B','B','Supermarket','S','D')")
        con.execute("""INSERT INTO raw_prices VALUES ('2026-10-10',1,1,10),('2026-10-10',1,1,10),
            ('2026-10-11',2,1,12),('2026-10-12',1,99,7),('2026-10-13',2,1,0),
            ('2026-10-14',2,1,9),('2026-10-14',2,1,11),(NULL,2,1,NULL)""")
        dq.build_quality_tables(con,'2026-10')
        rec=dq.reconciliation(con,'2026-10')
        require((rec['source_rows'],rec['retained_keys'],rec['duplicates_removed'],rec['quarantined_rows'])==(8,2,1,5),'Fixture disposition mismatch')
        metrics=export_tables(con,Path(d),'2026-10',rec)
        require(metrics['fact_price']['rows']==2 and metrics['quarantine']['rows']==5 and metrics['dim_date']['rows']==31,'Fixture output count mismatch')
        require(count(con,'SELECT count(*) FROM snap_dim_date WHERE has_retained_observations')==2,'Fixture calendar flag mismatch')
    return {'passed':True,'source_rows':8,'retained_keys':2,'duplicates_removed':1,'quarantined_rows':5,'calendar_days':31}


def verify_cached(folder, key, provenance):
    manifest_path=folder/'snapshot_manifest.json'
    require(manifest_path.is_file(),f'Incomplete snapshot: {folder}; do not reuse')
    payload=json.loads(manifest_path.read_text(encoding='utf-8'))
    require(payload['snapshot_id']==key and payload['provenance']==provenance,'Cached snapshot provenance mismatch')
    require(payload['checks_passed'] and set(payload['tables'])==set(TABLES),'Cached snapshot contract mismatch')
    for name, meta in payload['tables'].items():
        p=folder/f'{name}.parquet'
        require(p.is_file() and p.stat().st_size==meta['bytes'] and dq.sha256_file(p)==meta['sha256'],f'Cached file missing or changed: {p}; stop and investigate')
    return payload


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--manifest',type=Path,default=dq.OUT/'source_manifest.json',help='Saved monthly source manifest; raw paths relative to project root')
    parser.add_argument('--fixture-only',action='store_true')
    args=parser.parse_args()
    start=time.perf_counter()
    tests=fixture(); print('PASS: foundation fixture')
    if args.fixture_only: return
    manifest_path=args.manifest.resolve(); manifest=json.loads(manifest_path.read_text(encoding='utf-8')); month=manifest['month']
    require(date.fromisoformat(month+'-01').strftime('%Y-%m')==month,'Invalid month')
    provenance={'month':month,'source_hashes':sorted((Path(s['relative_path']).name,s['sha256']) for s in manifest['sources']),
                'quality_script_sha256':dq.sha256_file(Path(dq.__file__)),
                'foundation_script_sha256':dq.sha256_file(Path(__file__)), 'duckdb_version':duckdb.__version__}
    # JSON-normalise tuples before comparing saved provenance.
    provenance=json.loads(json.dumps(provenance))
    key=hashlib.sha256(json.dumps(provenance,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    parent=ROOT/'data'/'curated'/month; parent.mkdir(parents=True,exist_ok=True); folder=parent/key
    with closing(duckdb.connect()) as con:
        con.execute('SET threads=2'); con.execute("SET memory_limit='1GB'")
        sources=dq.verify_and_load(con,manifest)
        if folder.exists():
            payload=verify_cached(folder,key,provenance); action='reused_verified_snapshot'
        else:
            dq.build_quality_tables(con,month); rec=dq.reconciliation(con,month)
            # Reconcile the exact reviewed discovery input to its recorded counts, where applicable.
            qpath=dq.OUT/'data_quality_profile.json'
            if qpath.is_file():
                quality=json.loads(qpath.read_text(encoding='utf-8'))
                if quality['source_manifest_sha256']==dq.sha256_file(manifest_path):
                    require(quality['script_sha256']==provenance['quality_script_sha256'],'Reviewed quality code changed')
                    for field in ('source_rows','retained_keys','duplicates_removed','quarantined_rows'):
                        require(rec[field]==quality['results']['reconciliation'][field],f'Discovery count mismatch: {field}')
            stage=Path(tempfile.mkdtemp(prefix='.staging-',dir=parent))
            try:
                tables=export_tables(con,stage,month,rec)
                payload={'snapshot_id':key,'provenance':provenance,'source_manifest_sha256':dq.sha256_file(manifest_path),
                         'sources':sources,'created_at_utc':now(),'checks_passed':True,'fixture':tests,
                         'reconciliation':rec,'tables':tables,'build_elapsed_seconds':round(time.perf_counter()-start,3)}
                dump(stage/'snapshot_manifest.json',payload)
                verify_cached(stage,key,provenance)
                # Release DuckDB file handles before publishing on Windows.
                for name in TABLES: con.execute(f'DROP VIEW snap_{name}')
                con.close()
                stage.rename(folder)
            finally:
                if stage.exists(): shutil.rmtree(stage)
            action='built_new_snapshot'
    output=ROOT/'outputs'/'foundation'; output.mkdir(parents=True,exist_ok=True)
    result={'action':action,'checked_at_utc':now(),'elapsed_seconds':round(time.perf_counter()-start,3),
            'snapshot_relative_path':folder.relative_to(ROOT).as_posix(), 'snapshot_manifest_sha256':dq.sha256_file(folder/'snapshot_manifest.json'),
            'snapshot_manifest':payload,'raw_inputs_reverified':True,'output_hashes_verified':True,
            'limitations':['Single monthly revision per invocation; no multi-month historical dimension joins implemented.',
                           'Lookup metadata represents the fetched snapshot, not proven historical truth.',
                           'Cache reuse verifies exact file hashes against the original validated manifest; does not recompute transforms.',
                           'Single-writer local workflow; scheduled automation and backfill orchestration not implemented.']}
    target=output/('build_report.json' if action=='built_new_snapshot' else 'reuse_report.json')
    tmp=target.with_suffix('.json.part'); dump(tmp,result); os.replace(tmp,target)
    print(f'PASS: {action}; {payload["reconciliation"]["retained_keys"]:,} retained keys; snapshot {key[:12]}')
    print('Report:',target.relative_to(ROOT))

if __name__=='__main__': main()
