"""Offline reproduction of the reviewed October pipeline and November transfer.

Uses a fresh temporary workspace; never overwrites dashboard or original inputs.
Run with the project virtual environment.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import csv
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
REPORTS = {
    'foundation': 'build_report.json',
    'benchmark': 'benchmark_report.json',
    'investigations': 'investigation_report.json',
    'validation': 'replay_report.json',
    'dashboard': 'dashboard_report.json',
    'transfer_validation': 'transfer_report.json',
}

BASELINE_HASHES = {'outputs/foundation/build_report.json': '130a40daf354ef849466989dd6a7a469cf8e674770e5d5a525ad2867f4855e66', 'outputs/benchmark/benchmark_report.json': 'e81baf77e6b4dbf7f434ea7dce90768c3164abb6b02a4336a73fadf3b222c088', 'outputs/investigations/investigation_report.json': '3a50566fcef4930ac59d79b5019535338bde82202ba2bb70892751af986cbf3d', 'outputs/validation/replay_report.json': '0e377ec6d0f4d9442c2cb62e49551cbf7c494bf3930cfba0071562e20af04cb2', 'outputs/dashboard/dashboard_report.json': 'ffaf12c601529c0c7dd19730628859adb333992787c47c3b3b7bd3c72d3961ad', 'outputs/transfer_validation/transfer_report.json': '2410cb084a1408b9efbaf58f79ce1dc8f53234ad475d0404d32caf0f9b92dd7a', 'outputs/foundation/reuse_report.json': '556aa1fbaf5e442b3911138391049ffcd98cbb05a8ead8ac6a5c507b1f37d023', 'outputs/discovery/data_quality_profile.json': '867430592bf7bb2849d12065568336029870fadf296ee806abb0272fd00e09e5'}

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')
    temp.replace(path)

def checked(root, rel, expected=None, size=None):
    path = (root / rel).resolve()
    require(path.is_relative_to(root.resolve()) and path.is_file(), f'Missing or unsafe file: {rel}')
    if size is not None:
        require(path.stat().st_size == size, f'Size mismatch: {rel}')
    if expected is not None:
        require(sha(path) == expected, f'Hash mismatch: {rel}')
    return path

def copy_checked(root, stage, rel, expected=None, size=None):
    source = checked(root, rel, expected, size)
    target = stage / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    require(sha(source) == sha(target), f'Copy failed: {rel}')

def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        it = csv.reader(f)
        header = next(it)
        require(len(header)==len(set(header)), f'Duplicate columns: {path.name}')
        rows = Counter()
        for row in it:
            require(len(row)==len(header), f'Bad row width: {path.name}')
            rows[tuple(row)] += 1
        return header, rows

def compare_csv(a,b):
    ah, ar = csv_rows(a)
    bh, br = csv_rows(b)
    require(ah==bh, f'CSV columns differ: {a.name}')
    require(ar==br, f'CSV rows differ: {a.name}, removed={sum((ar-br).values())}, added={sum((br-ar).values())}')
    return {'rows':sum(ar.values()),'exact_row_multiset_match':True,'byte_identical':sha(a)==sha(b)}

def comparable(a,b,at='root'):
    # Numeric reports may differ by insignificant floating-point reduction order.
    if isinstance(a,dict) and isinstance(b,dict):
        require(a.keys()==b.keys(),f'Different keys: {at}')
        for k in a: comparable(a[k],b[k],f'{at}.{k}')
    elif isinstance(a,list) and isinstance(b,list):
        require(len(a)==len(b),f'Different list lengths: {at}')
        for i,(x,y) in enumerate(zip(a,b)): comparable(x,y,f'{at}[{i}]')
    elif isinstance(a,float) or isinstance(b,float):
        require(type(a) in (int,float) and type(b) in (int,float) and math.isclose(a,b,rel_tol=1e-10,abs_tol=1e-10),f'Numeric mismatch: {at}')
    else:
        require(type(a)==type(b) and a==b,f'Mismatch: {at}: {a!r} != {b!r}')

def run(stage, args, name, logdir, report):
    start = time.perf_counter()
    print(f'Running {name} ...', flush=True)
    proc = subprocess.run([sys.executable,*args],cwd=stage,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=900, encoding='utf-8', errors='replace')
    (logdir/f'{name}.log').write_text(proc.stdout,encoding='utf-8')
    report['steps'].append({'name':name,'exit_code':proc.returncode,'elapsed_seconds':round(time.perf_counter()-start,3)})
    require(proc.returncode==0,f'{name} failed; see {logdir/f"{name}.log"}')

def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        a,b=Path(tmp)/'a.csv',Path(tmp)/'b.csv'
        a.write_text('id,price\n1,2.5\n2,3\n1,2.5\n',encoding='utf-8')
        b.write_text('id,price\n2,3\n1,2.5\n1,2.5\n',encoding='utf-8')
        require(compare_csv(a,b)['rows']==3,'CSV fixture failed')
        b.write_text('id,price\n2,3\n1,2.5\n',encoding='utf-8')
        try: compare_csv(a,b)
        except RuntimeError: pass
        else: raise RuntimeError('Duplicate-sensitive comparison failed')
        try: checked(Path(tmp),'../not_allowed')
        except RuntimeError: pass
        else: raise RuntimeError('Path traversal fixture failed')
        comparable({'a':[1,1.00000000001]},{'a':[1,1.0]})
        try: comparable({'a':1},{'a':2})
        except RuntimeError: pass
        else: raise RuntimeError('Report comparison fixture failed')
    return {'passed':True,'checks':5}

def execute(stage, logdir, report):
    import duckdb
    for rel,digest in BASELINE_HASHES.items(): checked(ROOT,rel,digest)
    base={d:read(checked(ROOT,f'outputs/{d}/{n}')) for d,n in REPORTS.items()}
    f=base['foundation']; m=f['snapshot_manifest']; prov=m['provenance']
    b=base['benchmark']; i=base['investigations']; v=base['validation']; d=base['dashboard']; t=base['transfer_validation']
    reuse=read(checked(ROOT,'outputs/foundation/reuse_report.json'))
    require(f['action']=='built_new_snapshot' and reuse['action']=='reused_verified_snapshot' and
            f['snapshot_manifest']==reuse['snapshot_manifest'] and f['snapshot_manifest_sha256']==reuse['snapshot_manifest_sha256'],
            'Original build/reuse gate failed')
    require(duckdb.__version__==prov['duckdb_version'],'Use the original DuckDB version: '+prov['duckdb_version'])
    require(m['checks_passed'] and b['independent_full_pilot_check']['passed'] and d['checks_passed']
            and t['quality_reconciliation']['checks_passed'] and t['benchmark_independent_check']['passed'],
            'Original validation gate failed')
    for key in ('benchmark','investigation','replay'):
        directory={'benchmark':'benchmark','investigation':'investigations','replay':'validation'}[key]
        checked(ROOT,f'outputs/{directory}/{REPORTS[directory]}',d['upstream_sha256'][key])
    # All baseline payloads must still match the reports, including the HTML.
    for directory in ('benchmark','investigations','validation','dashboard','transfer_validation'):
        report_dir=f'outputs/{directory}'
        if directory=='transfer_validation':
            report_dir+=f'/{t["source"]["sha256"][:16]}'
        for name,meta in base[directory]['files'].items():
            checked(ROOT,f'{report_dir}/{name}',meta['sha256'],meta['bytes'])
    snapshot=Path(f['snapshot_relative_path'])
    checked(ROOT,snapshot/'snapshot_manifest.json',f['snapshot_manifest_sha256'])
    for name,meta in m['tables'].items():
        checked(ROOT,snapshot/f'{name}.parquet',meta['sha256'],meta['bytes'])
    frozen={
        'scripts/profile_data_quality.py':prov['quality_script_sha256'],
        'scripts/build_foundation.py':prov['foundation_script_sha256'],
        'scripts/build_pilot_benchmark.py':b['script_sha256'],
        'scripts/build_investigations.py':i['script_sha256'],
        'scripts/replay_investigations.py':v['script_sha256'],
        'scripts/build_dashboard.py':d['script_sha256'],
        'scripts/validate_november_transfer.py':t['frozen_hashes']['transfer_script'],
        'sql/pilot_benchmark.sql':b['sql_sha256'],
        'config/pilot_identity_review.json':b['config_sha256'],
        'config/investigation_rules.json':i['rules_sha256'],
        'dashboard/investigation_centre.template.html':d['template_sha256'],
        'outputs/discovery/source_manifest.json':m['source_manifest_sha256'],
        'outputs/discovery/banner_feasibility.json':b['prior_feasibility_sha256'],
    }
    for rel,h in frozen.items(): copy_checked(ROOT,stage,rel,h)
    copy_checked(ROOT,stage,'outputs/discovery/data_quality_profile.json',BASELINE_HASHES['outputs/discovery/data_quality_profile.json'])
    # Frozen raw sources, rather than today's mutable public URLs.
    for meta in [*m['sources'].values(),t['source']]:
        copy_checked(ROOT,stage,meta['relative_path'],meta['sha256'],meta['bytes'])
    report['baseline_report_hashes']=BASELINE_HASHES
    report['source_hashes']={Path(x['relative_path']).name:x['sha256'] for x in [*m['sources'].values(),t['source']]}
    report['frozen_input_hashes']=frozen
    report['duckdb_version']=duckdb.__version__
    # No curated/analytical output has been copied into the fresh workspace.
    for name,filename in [('foundation_build','build_foundation.py'),('foundation_reuse','build_foundation.py'),
                          ('benchmark','build_pilot_benchmark.py'),('investigations','build_investigations.py'),
                          ('historical_replay','replay_investigations.py'),('dashboard','build_dashboard.py')]:
        run(stage,[f'scripts/{filename}'],name,logdir,report)
    # Run the same frozen November code; substitute only its network acquisition with the
    # original verified bytes and metadata. The original script is not edited.
    write(stage/'frozen_transfer_source.json',t['source'])
    code=("import sys,json; from pathlib import Path; "
          "sys.path.insert(0,'scripts'); import validate_november_transfer as t; "
          "s=json.loads(Path('frozen_transfer_source.json').read_text(encoding='utf-8')); "
          "t.download=lambda:(t.ROOT/s['relative_path'],s); t.main()")
    run(stage,['-c',code],'november_frozen_replay',logdir,report)
    rebuilt={folder:read(stage/'outputs'/folder/name) for folder,name in REPORTS.items()}
    ff=rebuilt['foundation']; mm=ff['snapshot_manifest']; rr=read(stage/'outputs/foundation/reuse_report.json')
    require(ff['action']=='built_new_snapshot' and rr['action']=='reused_verified_snapshot' and
            ff['snapshot_manifest']==rr['snapshot_manifest'] and ff['snapshot_manifest_sha256']==rr['snapshot_manifest_sha256'],
            'Fresh build/reuse gate failed')
    comparable(m['reconciliation'],mm['reconciliation'],'foundation.reconciliation')
    require(m['snapshot_id']==mm['snapshot_id'],'Rebuilt snapshot identity differs')
    # Compare actual Parquet rows in both directions, not compression bytes or row order.
    report['parquet_comparisons']={}
    with duckdb.connect() as con:
        con.execute("SET memory_limit='1GB'")
        con.execute('SET threads=2')
        for name,meta in m['tables'].items():
            a=checked(ROOT,snapshot/f'{name}.parquet',meta['sha256'],meta['bytes'])
            z=mm['tables'][name]
            c=checked(stage,Path(ff['snapshot_relative_path'])/f'{name}.parquet',z['sha256'],z['bytes'])
            comparable(meta['schema'],z['schema'],name+'.schema')
            require(meta['rows']==z['rows'],f'Parquet row count mismatch: {name}')
            counts=[]
            for x,y in ((a,c),(c,a)):
                counts.append(con.execute('SELECT count(*) FROM (SELECT * FROM read_parquet(?) EXCEPT ALL SELECT * FROM read_parquet(?))',[str(x),str(y)]).fetchone()[0])
            require(counts==[0,0],f'Parquet rows differ: {name}: {counts}')
            report['parquet_comparisons'][name]={'rows':meta['rows'],'exact_multiset_match':True}
    # Compare core reports independently of timestamps, elapsed time and report lineage hashes.
    fields={
        'benchmark':['fixture','independent_full_pilot_check','prior_feasibility_reconciled','metrics'],
        'investigations':['fixture','independent_series_checks','counts','series_total','pricing_queue_count','verification_queue_count','sensitivity'],
        'validation':['fixture','replay_dates','full_horizon_origins','independent_queue_membership_checks','prefix_invariance_checks','final_reconciled_series','daily_workload','followup_cohorts','min_4_banner_added_cases'],
        'dashboard':['fixture','checks_passed','table_rows','queue_counts','benchmark_reconciled','all_evidence_reconciled'],
        'transfer_validation':['window','source','frozen_hashes','quality_reconciliation','fixtures','benchmark_independent_check','pilot','queue_membership_checks','prefix_invariance_checks','distinct_directional_alerts','daily_workload','final_status_counts','followup_cohorts','october_reference_followup_cohorts'],
    }
    report['report_comparisons']={}
    report['csv_comparisons']={}
    for directory,keys in fields.items():
        for key in keys: comparable(base[directory][key],rebuilt[directory][key],f'{directory}.{key}')
        report['report_comparisons'][directory]={'matched_fields':keys}
        rel=Path('outputs')/directory
        if directory=='transfer_validation': rel/=t['source']['sha256'][:16]
        require(base[directory]['files'].keys()==rebuilt[directory]['files'].keys(),f'Output list mismatch: {directory}')
        for name,meta in base[directory]['files'].items():
            fresh=rebuilt[directory]['files'][name]
            a=checked(ROOT,rel/name,meta['sha256'],meta['bytes'])
            c=checked(stage,rel/name,fresh['sha256'],fresh['bytes'])
            if name.endswith('.csv'):
                report['csv_comparisons'][str(rel/name).replace('\\','/')]=compare_csv(a,c)
            else:
                # HTML contains presentation; row equality tested on its data exports.
                report['html_integrity_verified']=True
                report['html_byte_identical']=sha(a)==sha(c)
    report['october_snapshot_id']=mm['snapshot_id']
    report['october_pricing_queue']=rebuilt['investigations']['pricing_queue_count']
    report['november_pricing_queue']=sum(rebuilt['transfer_validation']['final_status_counts'].get(k,0) for k in ('persistent_premium','persistent_discount'))
    report['original_dashboard_modified']=False
    report['passed']=True

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test',action='store_true')
    args=parser.parse_args()
    fixture=self_test()
    if args.self_test:
        print('PASS: offline automation helper fixtures')
        return 0
    start=time.perf_counter()
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out=ROOT/'outputs/automation'; logdir=out/'runs'/run_id
    logdir.mkdir(parents=True,exist_ok=False)
    report={'phase':'8 offline reproducibility automation','run_id':run_id,'passed':False,'fixture':fixture,'steps':[],
            'limitations':['Requires the original frozen sources and discovery evidence. Not a live data refresh or general monthly scheduler.',
            'The November acquisition function alone is substituted with verified cached bytes; all analytical logic is unchanged.',
            'Exact CSV row multisets are required. JSON floating values use a small numerical tolerance; Parquet comparisons are exact.',
            'HTML integrity is checked, not interactive browser or native Power BI rendering. No remote CI or scheduled automation executed.']}
    stage=Path(tempfile.mkdtemp(prefix='pricecatcher-reproduce-'))
    try:
        execute(stage,logdir,report)
    except Exception as exc:
        report['error']=f'{type(exc).__name__}: {exc}'
        print('FAILED:',report['error'],file=sys.stderr)
    finally:
        shutil.rmtree(stage,ignore_errors=True)
        report['temporary_workspace_removed']=not stage.exists()
        report['elapsed_seconds']=round(time.perf_counter()-start,3)
        write(logdir/'automation_report.json',report)
        write(out/'automation_report.json',report)
    print('Report: outputs/automation/automation_report.json')
    return 0 if report['passed'] else 1

if __name__=='__main__':
    sys.exit(main())
