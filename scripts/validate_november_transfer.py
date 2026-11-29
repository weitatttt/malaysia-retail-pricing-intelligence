"""Frozen-rule cross-month evaluation; separate outputs, no October mutations."""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib, json, os, shutil, time, urllib.request
import build_pilot_benchmark as bm
import build_investigations as inv
import replay_investigations as replay
import profile_data_quality as dq

ROOT=Path(__file__).resolve().parents[1]
MONTH='2026-11'
START=date(2026,11,7)
END=date(2026,11,28)
URL='https://storage.data.gov.my/pricecatcher/pricecatcher_2026-11.parquet'


def require(ok,msg):
    if not ok: raise RuntimeError(msg)


def download():
    # Preserve every fetched revision by content hash; never overwrite October sources.
    with TemporaryDirectory() as tmp:
        p=Path(tmp)/'november.parquet'
        req=urllib.request.Request(URL,headers={'User-Agent':'PriceCatcher-portfolio-validation/1.0'})
        with urllib.request.urlopen(req,timeout=60) as r, p.open('wb') as f:
            meta={'url':URL,'last_modified':r.headers.get('Last-Modified'),'etag':r.headers.get('ETag')}
            shutil.copyfileobj(r,f)
        require(p.stat().st_size>8,'Empty download')
        with p.open('rb') as f:
            require(f.read(4)==b'PAR1','Not a Parquet file'); f.seek(-4,2); require(f.read()==b'PAR1','Incomplete Parquet file')
        h=inv.sha(p); dest=ROOT/'data/raw'/h/'pricecatcher_2026-11.parquet'; dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():
            stage=dest.with_suffix('.part'); shutil.copyfile(p,stage); os.replace(stage,dest)
        require(inv.sha(dest)==h,'Stored download hash mismatch')
        return dest,{**meta,'sha256':h,'bytes':dest.stat().st_size,'relative_path':dest.relative_to(ROOT).as_posix(),'retrieved_at_utc':datetime.now(timezone.utc).isoformat()}


def frozen_inputs():
    br=inv.read(ROOT/'outputs/benchmark/benchmark_report.json')
    ir=inv.read(ROOT/'outputs/investigations/investigation_report.json')
    rr=inv.read(ROOT/'outputs/validation/replay_report.json')
    fr=inv.read(ROOT/'outputs/foundation/build_report.json')
    cp=ROOT/'config/pilot_identity_review.json'; rp=ROOT/'config/investigation_rules.json'
    c=inv.read(rp); cfg=inv.read(cp)
    for p,h in [(cp,br['config_sha256']),(rp,ir['rules_sha256']),(Path(bm.__file__),br['script_sha256']),(bm.SQL,br['sql_sha256']),(Path(inv.__file__),ir['script_sha256']),(Path(replay.__file__),rr['script_sha256']),(Path(dq.__file__),fr['snapshot_manifest']['provenance']['quality_script_sha256']),(ROOT/'outputs/benchmark/benchmark_report.json',ir['benchmark_report_sha256']),(ROOT/'outputs/investigations/investigation_report.json',rr['investigation_report_sha256'])]:
        require(inv.sha(p)==h,f'Frozen input changed: {p.name}')
    require(c==ir['rules'],'Rules changed')
    sources=fr['snapshot_manifest']['sources']; lookups={}
    for key in ('raw_items','raw_premises'):
        m=sources[key]; p=ROOT/m['relative_path']; require(inv.sha(p)==m['sha256'],f'Frozen lookup changed: {key}'); lookups[key]=p
    return c,cfg,lookups,rr,br,ir


def build_groups(con):
    evidence=defaultdict(set)
    for r in bm.rows_dict(con,'SELECT scenario,date,item_code,target_premise_code,peer_banner FROM banner_evidence'):
        evidence[(r['scenario'],r['target_premise_code'],r['item_code'],r['date'])].add(r['peer_banner'])
    groups=defaultdict(list)
    for r in bm.rows_dict(con,'SELECT * FROM daily_benchmark'):
        k=(r['scenario'],r['premise_code'],r['item_code']); peers=evidence[k+(r['date'],)]
        require(len(peers)==r['n_external_banners'],'Evidence cardinality mismatch')
        groups[k].append({'scenario':k[0],'premise_code':k[1],'item_code':k[2],'day':r['date'],'district':r['district'],'target_banner':r['target_banner'] or '', 'price':r['price'],'benchmark':r['benchmark_price'],'gap_rm':r['gap_rm'],'gap_pct':r['gap_pct'],'status':r['evidence_status'],'banners':r['n_external_banners'],'outlets':r['n_external_outlets'],'peer_set':peers})
    return groups


def main():
    import duckdb
    t=time.perf_counter(); c,cfg,lookups,october,br,ir=frozen_inputs()
    tests={'benchmark':bm.fixture(duckdb),'investigation':inv.fixture(c),'followup':replay.fixture(c)}
    p,source=download()
    print('PASS: frozen inputs and fixtures; November source downloaded')
    outlets={r['premise_code']:r for r in cfg['outlets']}; products={r['item_code']:r for r in cfg['products'] if r['review_class']=='specified_category_candidate'}
    require(len(outlets)==17 and len(products)==9,'Frozen scope mismatch')
    mapping={s:{k:r['banner_id'] for k,r in outlets.items() if r['status']=='supported' or (s=='including_secondary' and r['status']=='secondary')} for s in inv.SCENARIOS}
    with duckdb.connect() as con:
        con.execute('SET threads=2'); con.execute("SET memory_limit='1GB'")
        for name,path in {'raw_prices':p,**lookups}.items():
            con.execute(f'CREATE TEMP VIEW {name} AS SELECT * FROM read_parquet({bm.lit(path.as_posix())})')
        for name,expected in dq.SCHEMAS.items():
            actual={r[0]:r[1] for r in con.execute(f'DESCRIBE {name}').fetchall()}
            require(actual==expected,f'Source schema changed: {name}: {actual}')
        raw_dates=con.execute('SELECT min(date),max(date),count(DISTINCT date) FROM raw_prices').fetchone()
        require(raw_dates[0] is not None and raw_dates[0]<=START and raw_dates[1]>=END,'Source does not span fixed comparison window')
        dq.build_quality_tables(con,MONTH); rec=dq.reconciliation(con,MONTH)
        ids=','.join(str(int(k)) for k in products)
        con.execute(f'''CREATE TEMP TABLE pilot_prices AS SELECT date,state,district,premise_type,item_code,premise_code,price FROM valid_prices
            WHERE state='Selangor' AND district IN ('Petaling','Petaling Jaya') AND premise_type='Pasar Raya / Supermarket' AND item_code IN ({ids}) AND date BETWEEN DATE '{START}' AND DATE '{END}' ''')
        rows=con.execute('SELECT date,state,district,premise_type,item_code,premise_code,price FROM pilot_prices').fetchall()
        require(bool(rows),'No eligible pilot observations in fixed window')
        bm.mapping_tables(con,mapping); con.execute(bm.SQL.read_text(encoding='utf-8')); checks=bm.verify(con,rows,mapping)
        groups=build_groups(con)
        observed={r[0] for r in rows}; seen_outlets={r[5] for r in rows}; seen_items={r[4] for r in rows}
    decisions,followups,days,cohorts,ncheck,pcheck,unique=replay.replay(groups,START,END,c)
    primary=[r for k,rs in groups.items() if k[0]=='supported_only' for r in rs]
    final=[r for r in decisions if r['scenario']=='supported_only' and r['as_of']==END.isoformat()]
    # Count coverage against all retained pilot targets, including unknown banners.
    eligible=sum(r['status']=='eligible' for r in primary); mapped=sum(r['status']!='unmapped_target' for r in primary)
    out=ROOT/'outputs/transfer_validation'; out.mkdir(parents=True,exist_ok=True)
    run_id=source['sha256'][:16]; dest=out/run_id; dest.mkdir(exist_ok=True)
    inv.write_csv(dest/'replay_decisions.csv',decisions); inv.write_csv(dest/'forward_followup.csv',followups)
    inv.write_csv(dest/'daily_workload.csv',[{k:v for k,v in r.items() if k!='counts'} for r in days])
    report={'phase':'cross-month frozen-rule transfer (partial November)','window':[START.isoformat(),END.isoformat()], 'source':source,
        'frozen_hashes':{'identity':br['config_sha256'],'rules':ir['rules_sha256'],'benchmark_sql':br['sql_sha256'],'investigations':ir['script_sha256'],'replay':october['script_sha256'],'transfer_script':inv.sha(Path(__file__))},
        'raw_source_date_range':[raw_dates[0].isoformat(),raw_dates[1].isoformat()],'raw_observed_dates':raw_dates[2], 'quality_reconciliation':rec,'fixtures':tests,'benchmark_independent_check':checks,
        'pilot':{'observed_dates':len(observed),'missing_calendar_dates':[(START+timedelta(days=i)).isoformat() for i in range(22) if START+timedelta(days=i) not in observed], 'targets':len(primary),'mapped_targets':mapped,'eligible_targets':eligible,'eligible_share_all':eligible/len(primary),'eligible_share_mapped':eligible/mapped if mapped else None,'outlet_count':len(seen_outlets),'new_outlet_codes_unmapped':sorted(seen_outlets-set(outlets)),'absent_reviewed_outlet_codes':sorted(set(outlets)-seen_outlets),'absent_product_codes':sorted(set(products)-seen_items)},
        'queue_membership_checks':ncheck,'prefix_invariance_checks':pcheck,'distinct_directional_alerts':unique,'daily_workload':days,'final_status_counts':dict(Counter(r['status'] for r in final)), 'followup_cohorts':cohorts,'october_reference_followup_cohorts':october['followup_cohorts'],
        'files':{f.name:{'bytes':f.stat().st_size,'sha256':inv.sha(f)} for f in dest.glob('*.csv')},'elapsed_seconds':round(time.perf_counter()-t,3),
        'limitations':['Partial November snapshot; fixed Nov 7–28 window mirrors October 10–31 calendar length. Source revisions after cutoff possible; observation dates are not publication dates.','Same frozen lookup snapshot and provisional banner mappings; no verification of November changes or historical ownership. New outlets with known frozen lookup remain unmapped; unmatched lookup codes quarantined.','Rules and scope developed before this transfer test but not prospectively preregistered before November observation dates. Descriptive retrospective transfer, not a live or independent statistical accuracy test.','Overlapping origins and repeated pairs are dependent; rates exclude censored, insufficient and extreme cases. No threshold tuning or commercial outcome claims.']}
    temp=out/'transfer_report.tmp'; temp.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8'); os.replace(temp,out/'transfer_report.json')
    print('PASS: cross-month evaluation executed; upload outputs/transfer_validation/transfer_report.json')

if __name__=='__main__': main()
