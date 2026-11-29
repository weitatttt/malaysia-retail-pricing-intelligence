"""Export source-linked candidates for a manual chain and product identity audit.
No identity inference, no source mutations, no new packages or network access.
"""
from __future__ import annotations
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
import duckdb
import profile_data_quality as dq

MARKETS = ('Petaling', 'Petaling Jaya')
FORMAT = 'Pasar Raya / Supermarket'


def build_pilot(con):
    con.execute('''CREATE TEMP TABLE pilot AS
        SELECT *, count(*) OVER (PARTITION BY date,item_code,state,district,premise_type)-1 AS n_peers
        FROM valid_prices WHERE state='Selangor' AND district IN ('Petaling','Petaling Jaya')
        AND premise_type='Pasar Raya / Supermarket' ''')


def summarize(con):
    metrics = '''count(*) AS target_rows, count(DISTINCT date) AS observed_days,
       count(*) FILTER (WHERE n_peers>=3) AS ge_3,
       count(*) FILTER (WHERE n_peers>=5) AS ge_5'''
    markets = dq.query(con, f'''SELECT district, {metrics}, count(DISTINCT premise_code) AS outlets,
       count(DISTINCT item_code) AS items FROM pilot GROUP BY district ORDER BY district''')
    outlets = dq.query(con, f'''SELECT district,premise_code,premise,address, {metrics},
       count(DISTINCT item_code) AS items,min(date) AS first_date,max(date) AS last_date
       FROM pilot GROUP BY district,premise_code,premise,address ORDER BY district,premise_code''')
    items = dq.query(con, f'''SELECT district,item_code,item,unit,item_group,item_category, {metrics},
       count(DISTINCT premise_code) AS outlets,
       count(DISTINCT date) FILTER (WHERE n_peers>=3) AS days_ge_3,
       count(DISTINCT date) FILTER (WHERE n_peers>=5) AS days_ge_5
       FROM pilot GROUP BY district,item_code,item,unit,item_group,item_category
       ORDER BY item_code,district''')
    for market in markets:
        district = market['district']
        for group in (outlets, items):
            rows = [x for x in group if x['district']==district]
            for key in ('target_rows','ge_3','ge_5'):
                dq.require(sum(x[key] for x in rows)==market[key], f'{district} {key} not reconciled')
        dq.require(sum(x['district']==district for x in outlets)==market['outlets'], 'Outlet grain mismatch')
        dq.require(sum(x['district']==district for x in items)==market['items'], 'Item grain mismatch')
    return markets,outlets,items


def shortlist(items):
    # Coverage only, not price gaps or inferred consumer popularity. No forced selections.
    grouped = {}
    for row in items:
        grouped.setdefault(row['item_code'], []).append(row)
    candidates = []
    for code, rows in grouped.items():
        if {x['district'] for x in rows} != set(MARKETS) or len(rows)!=2:
            continue
        if min(x['days_ge_3'] for x in rows)<3:
            continue
        candidates.append({'item_code':code,'item':rows[0]['item'],'unit':rows[0]['unit'],
            'item_category':rows[0]['item_category'], 'min_days_ge_3':min(x['days_ge_3'] for x in rows),
            'total_ge_3':sum(x['ge_3'] for x in rows), 'market_details':rows})
    candidates.sort(key=lambda x:(-x['min_days_ge_3'],-x['total_ge_3'],x['item_code']))
    return candidates[:30],len(candidates)


def fixture():
    with duckdb.connect() as con:
        con.execute('''CREATE TABLE valid_prices(date DATE,premise_code BIGINT,item_code BIGINT,price DOUBLE,
        state VARCHAR,district VARCHAR,premise_type VARCHAR,premise VARCHAR,address VARCHAR,
        item VARCHAR,unit VARCHAR,item_group VARCHAR,item_category VARCHAR)''')
        rows=[]
        for day in ('2026-10-10','2026-10-11','2026-10-12'):
            for district,base in [('Petaling',10),('Petaling Jaya',20)]:
                for i in range(4):
                    rows.append((day,base+i,1,10.,'Selangor',district,FORMAT,f'Outlet {base+i}','Test address','Product A','1kg','Group','Category'))
        rows += [('2026-10-10',99,1,10.,'Selangor','Petaling','Pasar Mini','Excluded','Test','Product A','1kg','Group','Category'),
                 ('2026-10-10',98,1,10.,'Johor','Petaling',FORMAT,'Excluded','Test','Product A','1kg','Group','Category'),
                 ('2026-10-10',10,2,10.,'Selangor','Petaling',FORMAT,'Outlet 10','Test address','Product B','1kg','Group','Category')]
        con.executemany('INSERT INTO valid_prices VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',rows)
        build_pilot(con)
        m,o,i=summarize(con)
        s,n=shortlist(i)
        dq.require(sum(x['target_rows'] for x in m)==25,'Pilot filter fixture failed')
        dq.require(sum(x['ge_3'] for x in m)==24 and sum(x['ge_5'] for x in m)==0,'Peer fixture failed')
        dq.require(len(o)==8 and len(i)==3,'Identity grain fixture failed')
        dq.require(n==1 and s[0]['item_code']==1 and s[0]['min_days_ge_3']==3,'Shortlist fixture failed')
    return {'passed':True,'fixture_input_rows':27,'expected_pilot_rows':25,'expected_ge_3':24,'expected_ge_5':0,'expected_outlets':8,'expected_shortlisted_items':1}


def main():
    start=time.perf_counter()
    print('Running hand-labelled identity audit fixture...',flush=True)
    tests=fixture()
    print('  PASS',flush=True)
    mp,qp,fp=(dq.OUT/n for n in ('source_manifest.json','data_quality_profile.json','market_feasibility.json'))
    manifest,quality,feasibility=(json.loads(p.read_text(encoding='utf-8')) for p in (mp,qp,fp))
    month=manifest['month']
    dq.require(month==quality['month']==feasibility['month']=='2026-10','Unexpected discovery month')
    dq.require(dq.sha256_file(mp)==quality['source_manifest_sha256']==feasibility['source_manifest_sha256'],'Source manifest changed')
    dq.require(dq.sha256_file(qp)==feasibility['quality_profile_sha256'],'Quality report changed')
    dq.require(dq.sha256_file(Path(dq.__file__))==quality['script_sha256']==feasibility['quality_script_sha256'],'Quality script changed')
    dq.require(quality['synthetic_checks']['passed'] and feasibility['synthetic_checks']['passed'] and feasibility['independent_sample_checks']['passed'] and feasibility['reconciliation']['checks_passed'],'Prior checks failed')
    with duckdb.connect() as con:
        con.execute('SET threads=2')
        con.execute("SET memory_limit='1GB'")
        print('Verifying source snapshots and extracting pilot evidence...',flush=True)
        sources=dq.verify_and_load(con,manifest)
        dq.build_quality_tables(con,month)
        rec=dq.reconciliation(con,month)
        for k in ('source_rows','retained_keys','duplicates_removed','quarantined_rows'):
            dq.require(rec[k]==feasibility['reconciliation'][k],f'Reconciliation changed: {k}')
        build_pilot(con)
        markets,outlets,items=summarize(con)
        expected={x['district']:x for x in feasibility['coverage_breakdowns']['by_market_type'] if x['state']=='Selangor' and x['district'] in MARKETS and x['premise_type']==FORMAT}
        dq.require(set(expected)==set(MARKETS)=={x['district'] for x in markets},'Market set changed')
        for row in markets:
            for key in ('target_rows','outlets','items','ge_3','ge_5'):
                dq.require(row[key]==expected[row['district']][key],f'Pilot mismatch: {row["district"]} {key}')
        candidates,n=shortlist(items)
    for row in outlets:
        row['chain_verification_status']='unreviewed'
        row['chain_id']=None
    for row in candidates:
        row['product_verification_status']='unreviewed'
    report={'phase':'identity audit preparation','month':month,'generated_at_utc':datetime.now(timezone.utc).isoformat(),
        'elapsed_seconds':round(time.perf_counter()-start,3),'source_manifest_sha256':dq.sha256_file(mp),
        'quality_profile_sha256':dq.sha256_file(qp),'market_feasibility_sha256':dq.sha256_file(fp),
        'script_sha256':dq.sha256_file(Path(__file__)),'sources':sources,'synthetic_checks':tests,
        'reconciliation_passed':True,'market_reconciliation_passed':True,
        'method_notes':['Pilot markets are distinct recorded district labels, not verified trade areas.',
        'Outlet peer counts do not exclude chains; affiliations are unreviewed.',
        'Shortlist requires >=3 calendar dates with >=3 other outlets in each pilot district, then sorts by weaker market day count and total eligible observations; cap 30. These are market-level eligible dates, not individual outlet persistence.',
        'Same item code and source description are not proof of physical equivalence. No price gaps or commercial priority used in selection.'],
        'markets':markets,'outlet_candidates':outlets,'item_market_coverage':items,
        'shortlist_qualifying_count':n,'product_candidates':candidates}
    target=dq.OUT/'identity_audit_candidates.json'
    temp=target.with_suffix('.json.part')
    temp.write_text(json.dumps(dq.clean_json(report),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    os.replace(temp,target)
    print(f'PASS: {len(outlets)} outlet candidates; {len(candidates)} shortlisted product codes of {n} qualifying.')
    print(f'Saved: {target.relative_to(dq.ROOT)}')

if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(f'AUDIT FAILED: {exc}. Send this error; do not treat old outputs as new.',file=sys.stderr)
        raise
