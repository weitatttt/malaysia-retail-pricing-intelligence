"""Historical category-level pricing benchmark; primary and sensitivity scenarios."""
from __future__ import annotations
import argparse
from collections import defaultdict, Counter
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
import tempfile
import time
import shutil
import os

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT/'sql/pilot_benchmark.sql'
SCENARIOS = ('supported_only','including_secondary')

def require(ok, msg):
    if not ok: raise RuntimeError(msg)

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def lit(p): return "'"+str(p).replace("'","''")+"'"
def equal(a,b):
    if a is None or b is None: return a is b
    return math.isclose(a,b,rel_tol=1e-10,abs_tol=1e-9)
def rows_dict(con,query):
    cur=con.execute(query); names=[c[0] for c in cur.description]
    return [dict(zip(names,r)) for r in cur.fetchall()]

def mapping_tables(con,mapping):
    con.execute('CREATE TEMP TABLE scenario_mapping(scenario VARCHAR,premise_code BIGINT,banner_id VARCHAR,PRIMARY KEY(scenario,premise_code))')
    values=[(s,c,b) for s,mp in mapping.items() for c,b in mp.items()]
    require(all(mapping[s] for s in SCENARIOS),'Empty scenario')
    con.executemany('INSERT INTO scenario_mapping VALUES (?,?,?)',values)

def reference(rows,mapping):
    # Independent Python implementation; not derived from SQL peer evidence.
    groups=defaultdict(list)
    for r in rows: groups[r[:5]].append(r)
    out={}; peers={}; banners={}
    for scenario,mp in mapping.items():
        for group in groups.values():
            for r in group:
                day,state,district,fmt,item,code,price=r
                k=(scenario,day,item,code); own=mp.get(code)
                by_banner=defaultdict(list)
                if own is not None:
                    for other in group:
                        pc,pp=other[-2:]; pb=mp.get(pc)
                        if pc!=code and pb is not None and pb!=own:
                            by_banner[pb].append(pp); peers[k+(pc,)]=(pb,pp)
                medians={b:statistics.median(v) for b,v in by_banner.items()}
                for b,m in medians.items(): banners[k+(b,)]=(len(by_banner[b]),m)
                n=len(medians); nout=sum(map(len,by_banner.values()))
                eligible=n>=3 and own is not None
                bench=statistics.median(medians.values()) if eligible else None
                status='eligible' if eligible else 'unmapped_target' if own is None else 'insufficient_external_banners'
                out[k]=(own,n,nout,status,bench,min(medians.values()) if eligible else None,max(medians.values()) if eligible else None,price-bench if eligible else None,100*(price-bench)/bench if eligible else None)
    return out,peers,banners

def verify(con,rows,mapping):
    expected,ep,eb=reference(rows,mapping)
    actual=con.execute('''SELECT scenario,date,item_code,premise_code,target_banner,n_external_banners,n_external_outlets,evidence_status,benchmark_price,min_banner_median,max_banner_median,gap_rm,gap_pct FROM daily_benchmark''').fetchall()
    require(len(actual)==len(expected)==len(rows)*2,'Target reconciliation failed')
    seen=set()
    for r in actual:
        k=r[:4]; require(k in expected and k not in seen,f'Target key mismatch: {k}'); seen.add(k)
        v=expected[k]; require(r[4:8]==v[:4] and all(equal(a,b) for a,b in zip(r[8:],v[4:])),f'Benchmark differs from independent Python result: {k}')
    actual_peers=con.execute('SELECT scenario,date,item_code,target_premise_code,peer_premise_code,peer_banner,peer_price FROM peer_evidence').fetchall()
    require(len(actual_peers)==len(ep) and len({r[:5] for r in actual_peers})==len(ep),'Peer evidence cardinality mismatch')
    for r in actual_peers: require(ep.get(r[:5])==r[5:],f'Peer evidence mismatch: {r[:5]}')
    actual_banners=con.execute('SELECT scenario,date,item_code,target_premise_code,peer_banner,n_outlets,banner_median FROM banner_evidence').fetchall()
    require(len(actual_banners)==len(eb) and len({r[:5] for r in actual_banners})==len(eb),'Banner evidence cardinality mismatch')
    for r in actual_banners:
        v=eb.get(r[:5]); require(v is not None and r[5]==v[0] and equal(r[6],v[1]),f'Banner evidence mismatch: {r[:5]}')
    return {'passed':True,'target_scenario_rows':len(actual),'peer_evidence_rows':len(ep),'banner_evidence_rows':len(eb)}

def fixture_rows():
    d=date(2026,10,10); other=date(2026,10,11)
    rows=[(d,'S','D','F',1,i,float(p)) for i,p in [(1,12),(2,99),(3,2),(4,4),(5,100),(6,10),(7,20),(8,1),(9,6)]]
    rows += [(other,'S','D','F',1,6,99.),(d,'S','X','F',1,6,99.),(d,'S','D','G',1,6,99.),(d,'S','D','F',2,6,99.),(d,'T','D','F',1,6,99.)]
    # Fixture can reuse same outlet code across market/format; unique fact key enforced on real data.
    # Avoid artificial target key collisions in fixture using distinct premise codes.
    rows=[r if i<9 else r[:5]+(20+i,r[-1]) for i,r in enumerate(rows)]
    primary={1:'A',2:'A',3:'B',4:'B',5:'B',6:'C',7:'D'}
    for i in range(9,14): primary[20+i]='C'
    return rows,{'supported_only':primary,'including_secondary':{**primary,9:'E'}}

def check_hand(expected):
    k=('supported_only',date(2026,10,10),1,1)
    v=expected[k]; require(v[:4]==('A',3,5,'eligible') and equal(v[4],10) and equal(v[7],2) and equal(v[8],20),'Hand-computed primary mismatch')
    v=expected[('including_secondary',*k[1:])]; require(v[:4]==('A',4,6,'eligible') and equal(v[4],8),'Hand-computed sensitivity mismatch')
    v=expected[('supported_only',k[1],1,8)]; require(v[:4]==(None,0,0,'unmapped_target') and v[4] is None,'Unknown target leakage')
    require(expected[('supported_only',date(2026,10,11),1,29)][3]=='insufficient_external_banners','Date leakage')

def fixture(duckdb):
    rows,mapping=fixture_rows(); expected,_,_=reference(rows,mapping); check_hand(expected)
    with duckdb.connect() as con:
        con.execute('CREATE TEMP TABLE pilot_prices(date DATE,state VARCHAR,district VARCHAR,premise_type VARCHAR,item_code BIGINT,premise_code BIGINT,price DOUBLE)')
        con.executemany('INSERT INTO pilot_prices VALUES (?,?,?,?,?,?,?)',rows)
        mapping_tables(con,mapping); con.execute(SQL.read_text(encoding='utf-8')); result=verify(con,rows,mapping)
    return result

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--reference-only',action='store_true'); args=parser.parse_args()
    rows,mapping=fixture_rows(); check_hand(reference(rows,mapping)[0]); print('PASS: hand-calculated Python reference')
    if args.reference_only: return
    import duckdb
    start=time.perf_counter(); tests=fixture(duckdb); print('PASS: SQL fixture and independent reference')
    reports=ROOT/'outputs/foundation'; build=read(reports/'build_report.json'); reuse=read(reports/'reuse_report.json')
    require(build['action']=='built_new_snapshot' and reuse['action']=='reused_verified_snapshot','Foundation build/reuse evidence missing')
    require(build['snapshot_manifest']==reuse['snapshot_manifest'] and build['snapshot_manifest_sha256']==reuse['snapshot_manifest_sha256'] and build['snapshot_relative_path']==reuse['snapshot_relative_path'],'Foundation snapshots differ')
    for r in (build,reuse): require(r['raw_inputs_reverified'] and r['output_hashes_verified'] and r['snapshot_manifest']['checks_passed'],'Foundation gate failed')
    folder=(ROOT/build['snapshot_relative_path']).resolve(); require(folder.is_relative_to(ROOT/'data/curated'),'Invalid snapshot path')
    mp=folder/'snapshot_manifest.json'; require(sha(mp)==build['snapshot_manifest_sha256'],'Snapshot manifest changed'); manifest=read(mp); require(manifest==build['snapshot_manifest'],'Manifest content mismatch')
    require(manifest['provenance']['month']=='2026-10','Only reviewed October 2026 pilot supported')
    for n,meta in manifest['tables'].items():
        p=folder/f'{n}.parquet'; require(p.stat().st_size==meta['bytes'] and sha(p)==meta['sha256'],f'Snapshot data changed: {n}')
    configp=ROOT/'config/pilot_identity_review.json'; config=read(configp)
    priorp=ROOT/'outputs/discovery/banner_feasibility.json'; prior=read(priorp)
    require(prior['fixture']['passed'] and prior['reconciliation_passed'] and prior['month']=='2026-10','Prior gate failed')
    require(sha(configp)==prior['config_sha256'],'Identity mapping changed')
    require(prior['sources']==manifest['sources'],'Prior source metadata differs from foundation')
    outlets={r['premise_code']:r for r in config['outlets']}; products={r['item_code']:r for r in config['products'] if r['review_class']=='specified_category_candidate'}
    require(len(outlets)==len(config['outlets'])==17 and len(products)==9,'Pilot review scope changed')
    for r in outlets.values(): require(r['status'] in ('supported','secondary','unresolved') and bool(r['banner_id'])==(r['status']!='unresolved'),'Invalid identity mapping')
    mapping={SCENARIOS[0]:{c:r['banner_id'] for c,r in outlets.items() if r['status']=='supported'},SCENARIOS[1]:{c:r['banner_id'] for c,r in outlets.items() if r['status'] in ('supported','secondary')}}
    out=ROOT/'outputs/benchmark'; out.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.benchmark-',dir=out))
    try:
        with duckdb.connect() as con:
            con.execute('SET threads=2'); con.execute("SET memory_limit='1GB'")
            for n in ('fact_price','dim_item','dim_premise'):
                con.execute(f'CREATE TEMP VIEW {n} AS SELECT * FROM read_parquet({lit((folder/f"{n}.parquet").as_posix())})')
            for c,r in outlets.items():
                got=con.execute('SELECT premise,address,district,state,premise_type FROM dim_premise WHERE premise_code=?',[c]).fetchall()
                require(got==[(r['premise'],r['address'],r['district'],'Selangor','Pasar Raya / Supermarket')],f'Outlet metadata mismatch: {c}')
            for c,r in products.items(): require(con.execute('SELECT item,unit FROM dim_item WHERE item_code=?',[c]).fetchall()==[(r['item'],r['unit'])],f'Product metadata mismatch: {c}')
            ids=','.join(str(int(c)) for c in products)
            con.execute(f'''CREATE TEMP TABLE pilot_prices AS SELECT f.date,p.state,p.district,p.premise_type,f.item_code,f.premise_code,f.price
              FROM fact_price f JOIN dim_premise p USING(premise_code) WHERE p.state='Selangor' AND p.district IN ('Petaling','Petaling Jaya') AND p.premise_type='Pasar Raya / Supermarket' AND f.item_code IN ({ids})''')
            rows=con.execute('SELECT date,state,district,premise_type,item_code,premise_code,price FROM pilot_prices').fetchall()
            require(set(r[5] for r in rows)==set(outlets),'Pilot outlet coverage changed')
            require(len({(r[0],r[4],r[5]) for r in rows})==len(rows) and all(math.isfinite(r[-1]) and r[-1]>0 for r in rows),'Invalid fact grain/price')
            mapping_tables(con,mapping); con.execute(SQL.read_text(encoding='utf-8')); checks=verify(con,rows,mapping)
            metrics={}
            for s,old in zip(SCENARIOS,('supported_evidence','including_secondary_evidence')):
                expected=prior['results'][old]['scopes']['specified_category_candidates']['overall']
                result=rows_dict(con, f'''SELECT count(*) AS all_targets,count(target_banner) AS mapped_targets,
                  count(*) FILTER(WHERE evidence_status='eligible') AS eligible_targets,
                  count(*) FILTER(WHERE evidence_status='unmapped_target') AS unmapped_targets,
                  count(*) FILTER(WHERE evidence_status='insufficient_external_banners') AS insufficient_targets,
                  count(*) FILTER(WHERE n_external_banners>=4) AS ge4_external_banners,
                  count(*) FILTER(WHERE n_external_banners>=3 AND n_external_outlets>=5) AS ge3_banners_ge5_outlets,
                  median(gap_pct) AS median_gap_pct, min(gap_pct) AS min_gap_pct,max(gap_pct) AS max_gap_pct,
                  count(*) FILTER(WHERE gap_pct>=10) AS illustrative_premium_ge10,
                  count(*) FILTER(WHERE gap_pct<=-10) AS illustrative_discount_ge10
                  FROM daily_benchmark WHERE scenario={lit(s)}''')[0]
                for a,b in [('all_targets','all_targets'),('mapped_targets','mapped_targets'),('eligible_targets','external_banners_ge3'),('unmapped_targets','unmapped_targets'),('ge4_external_banners','external_banners_ge4'),('ge3_banners_ge5_outlets','external_banners_ge3_and_outlets_ge5')]: require(result[a]==expected[b],f'Prior feasibility count mismatch {s}: {a}')
                series=rows_dict(con,f'''SELECT count(*) FILTER(WHERE n>=5) AS series_ge5_days FROM (SELECT premise_code,item_code,count(*) AS n FROM daily_benchmark WHERE scenario={lit(s)} AND evidence_status='eligible' GROUP BY ALL)''')[0]
                require(series['series_ge5_days']==expected['outlet_item_series_ge3_external_banners_on_at_least_5_days'],'Prior series count mismatch')
                metrics[s]={**result,**series}
            sample=rows_dict(con,"SELECT scenario,CAST(date AS VARCHAR) AS date,district,item_code,premise_code,target_banner,price,n_external_banners,n_external_outlets,benchmark_price,gap_rm,gap_pct FROM daily_benchmark WHERE scenario='supported_only' AND evidence_status='eligible' ORDER BY date,item_code,premise_code LIMIT 12")
            for name,order in [('daily_benchmark','scenario,date,item_code,premise_code'),('peer_evidence','scenario,date,item_code,target_premise_code,peer_premise_code'),('banner_evidence','scenario,date,item_code,target_premise_code,peer_banner')]:
                p=stage/f'{name}.csv'; con.execute(f'COPY (SELECT * FROM {name} ORDER BY {order}) TO {lit(p.as_posix())} (HEADER, FORMAT CSV)')
        payload={'phase':'3 pilot benchmark','generated_at_utc':datetime.now(timezone.utc).isoformat(),'snapshot_id':manifest['snapshot_id'],'snapshot_manifest_sha256':sha(mp),'config_sha256':sha(configp),'script_sha256':sha(Path(__file__)),'sql_sha256':sha(SQL),'prior_feasibility_sha256':sha(priorp),'duckdb_version':duckdb.__version__,'fixture':tests,'independent_full_pilot_check':checks,'prior_feasibility_reconciled':True,'metrics':metrics,'sample_daily_benchmarks':sample,'files':{p.name:{'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(stage.glob('*.csv'))},'elapsed_seconds':round(time.perf_counter()-start,3),'limitations':['Historical October pilot only; not current prices. Banner affiliations are provisional, not ownership verification. Category-level exact code and unit, not physical SKU equivalence. Recorded district is not verified trade area. Missing observations are not imputed. Threshold of three external banners is a design choice, not statistically proven reliability. Illustrative +/-10% counts are not investigations or commercial impact.']}
        report=stage/'benchmark_report.json'; report.write_text(json.dumps(payload,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
        # Report published last; consumers verify file hashes before use.
        for p in sorted(stage.glob('*.csv')): os.replace(p,out/p.name)
        os.replace(report,out/report.name)
        print('PASS: full pilot independently reconciled; prior coverage matched')
        for s,m in metrics.items(): print(s,m['eligible_targets'],'eligible of',m['all_targets'])
        print('Report: outputs/benchmark/benchmark_report.json')
    finally: shutil.rmtree(stage,ignore_errors=True)

if __name__=='__main__': main()
