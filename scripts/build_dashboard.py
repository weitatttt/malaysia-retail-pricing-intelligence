"""Build a historical analyst dashboard and Power BI import tables from verified outputs."""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import csv, json, hashlib, math, os, statistics, tempfile
ROOT = Path(__file__).resolve().parents[1]
PRIMARY = 'supported_only'
PRICING = {'persistent_premium', 'persistent_discount'}

def require(ok, msg):
    if not ok: raise RuntimeError(msg)
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path): return json.loads(path.read_text(encoding='utf-8'))
def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))
def write(path, data):
    require(bool(data), f'Empty export {path.name}')
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(data[0])); w.writeheader(); w.writerows(data)
def verify(folder, report):
    for name, meta in report['files'].items():
        p=folder/name
        require(p.stat().st_size == meta['bytes'] and sha(p)==meta['sha256'], f'Changed upstream artifact: {p}')
def key(p,i): return f'{int(p)}:{int(i)}'
def obs(k,d): return f'{k}:{date.fromisoformat(d).isoformat()}'
def number(x):
    if x is None or x=='': return None
    v=float(x); require(math.isfinite(v),'Non-finite value'); return v
def near(x,y): return math.isclose(x,y,rel_tol=1e-9,abs_tol=1e-8)
def unique(rs,field):
    ks={r[field] for r in rs}; require(len(ks)==len(rs),f'Duplicate {field}'); return ks

def assemble(series, daily, banner, peer, as_of):
    cases=[]; history=[]; banners=[]; peers=[]
    for r in series:
        if r['scenario']!=PRIMARY: continue
        k=key(r['premise_code'],r['item_code'])
        require(r['as_of']==as_of,'Mixed case as-of date')
        group='Pricing investigation' if r['status'] in PRICING else 'Data verification' if r['status']=='verify_extreme_gap' else 'Monitor / suppressed'
        cases.append({'case_id':k,'case_label':f"{r['premise']} | {r['item']}", 'queue':group,**r,'gap_fraction':None if number(r['gap_pct']) is None else number(r['gap_pct'])/100})
    ck=unique(cases,'case_id'); case_map={r['case_id']:r for r in cases}
    for r in daily:
        if r['scenario']!=PRIMARY: continue
        k=key(r['premise_code'],r['item_code']); d=r['day']; require(k in ck and d<=as_of,'History not linked or future dated')
        g=number(r['gap_pct']); benchmark=number(r['benchmark'])
        require((benchmark is not None)==(r['status']=='eligible') and (g is not None)==(benchmark is not None),'Inconsistent suppressed benchmark')
        history.append({'observation_id':obs(k,d),'case_id':k,**r,'gap_fraction':None if g is None else g/100})
    hk=unique(history,'observation_id'); hmap={r['observation_id']:r for r in history}
    for r in banner:
        if r['scenario']!=PRIMARY: continue
        k=key(r['target_premise_code'],r['item_code']); o=obs(k,r['date'])
        require(o in hk and r['target_banner'] and r['peer_banner']!=r['target_banner'],'Invalid banner evidence')
        banners.append({'observation_id':o,'banner_evidence_id':o+':'+r['peer_banner'],**r})
    unique(banners,'banner_evidence_id')
    for r in peer:
        if r['scenario']!=PRIMARY: continue
        k=key(r['target_premise_code'],r['item_code']); o=obs(k,r['date'])
        require(o in hk and r['target_banner'] and r['peer_banner']!=r['target_banner'] and r['peer_premise_code']!=r['target_premise_code'],'Invalid outlet evidence')
        peers.append({'observation_id':o,'peer_evidence_id':o+':'+r['peer_premise_code'],**r})
    unique(peers,'peer_evidence_id')
    bp=defaultdict(list); pp=defaultdict(list); hh=defaultdict(list)
    for r in banners: bp[r['observation_id']].append(r)
    for r in peers: pp[r['observation_id']].append(r)
    for r in history:
        o=r['observation_id']; hh[r['case_id']].append(r)
        require(len(bp[o])==int(r['banners']) and len(pp[o])==int(r['outlets']),'History peer count mismatch')
        by=defaultdict(list)
        for x in pp[o]:
            require(x['target_banner']==r['target_banner'],'Outlet target mapping mismatch')
            by[x['peer_banner']].append(number(x['peer_price']))
        require(set(by)=={x['peer_banner'] for x in bp[o]},'Missing banner evidence')
        for x in bp[o]:
            vals=by[x['peer_banner']]; require(x['target_banner']==r['target_banner'] and len(vals)==int(x['n_outlets']) and near(statistics.median(vals),number(x['banner_median'])),'Banner price evidence mismatch')
        if r['status']=='eligible':
            m=statistics.median(number(x['banner_median']) for x in bp[o]); p=number(r['price'])
            require(near(m,number(r['benchmark'])) and near(p-m,number(r['gap_rm'])) and near(100*(p-m)/m,number(r['gap_pct'])),'Benchmark evidence mismatch')
    for k,r in case_map.items():
        require(k in hh,'Case missing history'); last=max(hh[k],key=lambda x:x['day'])
        require(last['day']==r['latest_date'] and near(number(last['price']),number(r['latest_price'])),'Latest price mismatch')
        for a,b in [('benchmark_price','benchmark'),('gap_pct','gap_pct'),('gap_rm','gap_rm')]:
            x,y=number(r[a]),number(last[b]); require((x is None and y is None) or (x is not None and y is not None and near(x,y)),f'Latest {a} mismatch')
    return cases,history,banners,peers

def fixture():
    d='2026-10-31'; s={'scenario':PRIMARY,'premise_code':'1','item_code':'2','as_of':d,'status':'persistent_premium','premise':'Test','item':'Item','latest_date':d,'latest_price':'12','benchmark_price':'10','gap_rm':'2','gap_pct':'20'}
    h={'scenario':PRIMARY,'premise_code':'1','item_code':'2','day':d,'status':'eligible','price':'12','benchmark':'10','gap_rm':'2','gap_pct':'20','banners':'3','outlets':'3','target_banner':'A'}
    bs=[]; ps=[]
    for n,(name,p) in enumerate(zip('BCD',[8,10,12]),3):
        base={'scenario':PRIMARY,'target_premise_code':'1','item_code':'2','date':d,'target_banner':'A','peer_banner':name}
        bs.append({**base,'n_outlets':'1','banner_median':str(p)}); ps.append({**base,'peer_premise_code':str(n),'peer_price':str(p)})
    out=assemble([s],[h],bs,ps,d); require([len(x) for x in out]==[1,1,3,3] and out[0][0]['gap_fraction']==.2,'Fixture output mismatch')
    for bad in ([h,h],[{**h,'benchmark':'9'}]):
        try: assemble([s],bad,bs,ps,d)
        except RuntimeError: continue
        raise RuntimeError('Fixture failed to reject corrupt data')
    return {'passed':True,'cases':3}

def main():
    tests=fixture(); print('PASS: dashboard data model fixtures')
    ib=ROOT/'outputs/investigations'; bb=ROOT/'outputs/benchmark'; vb=ROOT/'outputs/validation'
    ip=ib/'investigation_report.json'; bp=bb/'benchmark_report.json'; vp=vb/'replay_report.json'
    ir,br,vr=map(read,[ip,bp,vp]); require(vr['snapshot_id']==ir['snapshot_id']==br['snapshot_id'] and sha(ip)==vr['investigation_report_sha256'] and sha(bp)==vr['benchmark_report_sha256']==ir['benchmark_report_sha256'],'Report lineage mismatch')
    require(vr['fixture']['passed'] and vr['prefix_invariance_checks']==vr['independent_queue_membership_checks'] and vr['final_reconciled_series']==sum(ir['series_total'].values()),'Replay validation gate failed')
    for folder, report in [(ib,ir),(bb,br),(vb,vr)]: verify(folder,report)
    tables=assemble(rows(ib/'all_series.csv'),rows(ib/'daily_history.csv'),rows(bb/'banner_evidence.csv'),rows(bb/'peer_evidence.csv'),ir['as_of'])
    cases,history,banners,peers=tables
    require(Counter(r['status'] for r in cases)==ir['counts'][PRIMARY],'Case count mismatch')
    require(len(history)==br['metrics'][PRIMARY]['all_targets'] and sum(r['status']=='eligible' for r in history)==br['metrics'][PRIMARY]['eligible_targets'],'History reconciliation failed')
    for name,queue in [('pricing_queue.csv','Pricing investigation'),('verification_queue.csv','Data verification')]:
        expected={key(r['premise_code'],r['item_code']) for r in rows(ib/name)}
        require(expected=={r['case_id'] for r in cases if r['queue']==queue},'Published queue membership mismatch')
    workload=rows(vb/'daily_workload.csv'); require([r['as_of'] for r in workload]==vr['replay_dates'] and sum(int(r['pricing_queue']) for r in workload)==vr['pricing_alert_occurrences'],'Replay workload mismatch')
    for x,y in zip(workload,vr['daily_workload']):
        require(all(int(x[k])==y[k] for k in ('series','pricing_queue','verification_queue')),'Replay daily count mismatch')
    follow=rows(vb/'forward_followup.csv')
    for k,v in vr['followup_cohorts'].items():
        require(Counter(r['followup_status'] for r in follow if r['cohort']==k)==v['outcomes'],'Followup count mismatch')
    sensitivity=[{'alternative':k,**v} for k,v in ir['sensitivity'].items()]
    outcomes=[{'cohort':k,'outcome':o,'occurrences':n} for k,v in vr['followup_cohorts'].items() for o,n in v['outcomes'].items()]
    exports=dict(zip(['Cases','History','BannerEvidence','OutletEvidence'],tables)); exports.update({'ReplayWorkload':workload,'FollowupOutcomes':outcomes,'Sensitivity':sensitivity})
    payload={'as_of':ir['as_of'],'snapshot_id':ir['snapshot_id'],'cases':cases,'history':history,'banners':banners,'peers':peers,'workload':workload,'sensitivity':sensitivity,'cohorts':vr['followup_cohorts']}
    template=ROOT/'dashboard/investigation_centre.template.html'; html=template.read_text(encoding='utf-8'); require(html.count('__DATA_PAYLOAD__')==1,'Invalid dashboard template')
    html=html.replace('__DATA_PAYLOAD__',json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026'))
    out=ROOT/'outputs/dashboard'; out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.dashboard-',dir=out) as tmp:
        stage=Path(tmp)
        for name,data in exports.items(): write(stage/(name+'.csv'),data)
        (stage/'investigation_centre.html').write_text(html,encoding='utf-8')
        report={'phase':'6 dashboard export and browser preview','generated_at_utc':datetime.now(timezone.utc).isoformat(),'as_of':ir['as_of'],'snapshot_id':ir['snapshot_id'],'upstream_sha256':{'investigation':sha(ip),'benchmark':sha(bp),'replay':sha(vp)},'script_sha256':sha(Path(__file__)),'template_sha256':sha(template),'fixture':tests,'checks_passed':True,'table_rows':{k:len(v) for k,v in exports.items()},'queue_counts':dict(Counter(r['queue'] for r in cases)),'benchmark_reconciled':True,'all_evidence_reconciled':True,'limitations':['Browser report generated; Power BI Desktop authoring and rendering not yet validated. Historical pilot only. No live prices, verified historical ownership, physical SKU equivalence or causal business outcomes.'],'files':{x.name:{'sha256':sha(x),'bytes':x.stat().st_size} for x in stage.iterdir()}}
        (stage/'dashboard_report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        for x in sorted(stage.iterdir(),key=lambda x:x.name=='dashboard_report.json'): os.replace(x,out/x.name)
    print('PASS: case, history, peer, banner and replay reconciliation')
    print(report['table_rows']); print('Open outputs/dashboard/investigation_centre.html; upload dashboard_report.json')
if __name__=='__main__': main()
