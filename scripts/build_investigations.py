"""Historical investigation queue, with no repricing advice or outcome claims."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import csv, hashlib, json, math, os, statistics, tempfile, time

ROOT=Path(__file__).resolve().parents[1]
SCENARIOS=('supported_only','including_secondary')
EPS=1e-9
PRICING={'persistent_premium','persistent_discount'}

def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def csvrows(p):
    with p.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def close(a,b): return math.isclose(a,b,rel_tol=1e-9,abs_tol=EPS)
def number(x):
    n=float(x); require(math.isfinite(n),'Nonfinite number'); return n
def optional(x): return None if x=='' else number(x)
def key(r): return (r['scenario'],r['premise_code'],r['item_code'])
def sign_gap(r,c):
    if r['status']!='eligible' or r['banners']<c['min_banners']: return 0
    if abs(r['gap_pct'])+EPS<c['gap_pct'] or abs(r['gap_rm'])+EPS<c['gap_rm']: return 0
    return 1 if r['gap_pct']>0 else -1

def classify(rows,as_of,c):
    # Latest observation, never latest eligible observation: no hiding newer missing peers.
    past=sorted((r for r in rows if r['day']<=as_of),key=lambda r:r['day'])
    if not past: return None
    start=as_of-timedelta(days=c['lookback_calendar_days']-1)
    window=[r for r in past if r['day']>=start]; latest=past[-1]
    eligible=[r for r in window if r['status']=='eligible' and r['banners']>=c['min_banners']]
    n=len(eligible); coverage=n/len(window) if window else 0.0
    age=(as_of-latest['day']).days; direction=sign_gap(latest,c)
    extreme=[r for r in window if r['status']=='eligible' and abs(r['gap_pct'])+EPS>=c['extreme_gap_pct']]
    same=sum(sign_gap(r,c)==direction for r in eligible) if direction else 0
    persistence=same/n if n else 0.0
    sets=[r['peer_set'] for r in eligible]
    overlap=[len(a&b)/len(a|b) for a,b in zip(sets,sets[1:]) if a|b]
    median_overlap=statistics.median(overlap) if overlap else None
    if latest['status']=='unmapped_target': status='unmapped_target'
    elif age>c['max_age_days']: status='stale_observation'
    elif latest['status']!='eligible' or latest['banners']<c['min_banners']: status='latest_insufficient_peers'
    elif extreme: status='verify_extreme_gap'
    elif n<c['min_eligible_days']: status='insufficient_history'
    elif coverage+EPS<c['min_coverage']: status='insufficient_coverage'
    elif not direction: status='below_gap_threshold'
    elif persistence+EPS<c['persistence']: status='not_persistent'
    else: status='persistent_premium' if direction>0 else 'persistent_discount'
    actions={
      'unmapped_target':'Resolve retailer banner affiliation before comparing.',
      'stale_observation':'Collect a fresh price observation before interpretation.',
      'latest_insufficient_peers':'Collect comparable external-banner prices; do not reuse an older benchmark.',
      'verify_extreme_gap':'Verify source price, unit, grade, product equivalence and promotion; do not infer a pricing opportunity.',
      'insufficient_history':'Collect more comparable observation dates.',
      'insufficient_coverage':'Investigate missing benchmark coverage.',
      'below_gap_threshold':'Monitor; latest gap does not pass both materiality thresholds.',
      'not_persistent':'Monitor and check promotions or changes in peer composition.',
      'persistent_premium':'Verify product equivalence, peer promotions and internal pricing strategy, costs and demand.',
      'persistent_discount':'Verify promotions, unit and grade; review margin and pricing strategy with internal data.'}
    # Evidence is described, not a calibrated probability. Separate from rank.
    evidence='not_eligible'
    if latest['status']=='eligible' and latest['banners']>=c['min_banners']:
        evidence='limited_history_or_freshness'
        if age<=c['max_age_days'] and n>=c['min_eligible_days'] and coverage+EPS>=c['min_coverage']:
            evidence='broader_peer_support' if latest['banners']>=4 else 'minimum_peer_support'
    return {'as_of':as_of.isoformat(),'window_start':start.isoformat(),'scenario':latest['scenario'],
      'premise_code':latest['premise_code'],'item_code':latest['item_code'],'district':latest['district'],
      'target_banner':latest['target_banner'],'latest_date':latest['day'].isoformat(),'age_days':age,
      'latest_price':latest['price'],'benchmark_price':latest['benchmark'],'gap_rm':latest['gap_rm'],'gap_pct':latest['gap_pct'],
      'external_banners':latest['banners'],'external_outlets':latest['outlets'],
      'observed_days':len(window),'eligible_days':n,'eligible_share_of_observed':coverage,
      'calendar_days_in_window':c['lookback_calendar_days'],'same_direction_material_days':same,
      'persistence':persistence,'median_adjacent_eligible_peer_jaccard':median_overlap,
      'extreme_days':len(extreme),'extreme_dates':';'.join(r['day'].isoformat() for r in extreme),
      'evidence_tier':evidence,'status':status,'recommended_action':actions[status]}

def ranked(rows):
    # Persistence, then absolute latest gap %, then RM; no invented profit weighting.
    return sorted((r for r in rows if r['status'] in PRICING),key=lambda r:(-r['persistence'],-abs(r['gap_pct']),-abs(r['gap_rm']),r['premise_code'],r['item_code']))

def evaluate(groups,as_of,c,scenario):
    return [v for k,rows in sorted(groups.items()) if k[0]==scenario and (v:=classify(rows,as_of,c)) is not None]

def fixture(c):
    d=date(2026,10,31)
    def row(day,gap=20,status='eligible',banners=4,price=12):
        return {'scenario':'supported_only','premise_code':1,'item_code':1,'district':'D','target_banner':'A','day':day,'price':price,'benchmark':10 if status=='eligible' else None,'gap_rm':gap/10 if status=='eligible' else None,'gap_pct':gap if status=='eligible' else None,'status':status,'banners':banners,'outlets':banners,'peer_set':set('BCDE'[:banners])}
    base=[row(d-timedelta(days=i)) for i in range(5)]
    cases=[('premium',base,'persistent_premium'),('discount',[row(d-timedelta(days=i),-20) for i in range(5)],'persistent_discount'),('history',base[:4],'insufficient_history'),('latest ineligible',base+[row(d+timedelta(days=1),status='insufficient_external_banners',banners=2)],'persistent_premium'),('extreme',base+[row(d-timedelta(days=5),-90)],'verify_extreme_gap'),('nonpersistent',[row(d-timedelta(days=i),20 if i<3 else 0) for i in range(5)],'not_persistent'),('latest suppressed',base[1:]+[row(d,status='insufficient_external_banners',banners=2)],'latest_insufficient_peers'),('stale',[row(d-timedelta(days=i+3)) for i in range(5)],'stale_observation'),('coverage',base+[row(d-timedelta(days=i),status='insufficient_external_banners',banners=2) for i in (5,6,7)],'insufficient_coverage'),('below threshold',[row(d-timedelta(days=i),4) for i in range(5)],'below_gap_threshold'),('unknown',[row(d,status='unmapped_target',banners=0)],'unmapped_target'),('sparse calendar',[row(d-timedelta(days=i)) for i in (0,2,4,6,13)],'persistent_premium'),('boundary',[row(d-timedelta(days=i),10) for i in range(5)],'persistent_premium')]
    for name,rs,expected in cases:
        v=classify(rs,d,c); require(v['status']==expected,f'Fixture {name}: {v["status"]} != {expected}')
    v=classify(base,d,c); require(v['eligible_days']==5 and v['persistence']==1 and v['median_adjacent_eligible_peer_jaccard']==1,'Hand-calculated evidence mismatch')
    require(classify([row(d+timedelta(days=1))],d,c) is None,'Future leakage')
    # Materiality: 20% of RM1 is only RM0.20, below absolute threshold.
    small=[{**r,'price':1.2,'benchmark':1,'gap_rm':0.2,'gap_pct':20} for r in base]
    require(classify(small,d,c)['status']=='below_gap_threshold','Absolute materiality not enforced')
    require(classify(base+[row(d-timedelta(days=14),-90)],d,c)['status']=='persistent_premium','Window boundary leakage')
    return {'passed':True,'classification_cases':len(cases)+3,'hand_calculated_metrics':True}

def load_data(report,folder):
    require(report['fixture']['passed'] and report['independent_full_pilot_check']['passed'] and report['prior_feasibility_reconciled'],'Benchmark gate failed')
    for name in ('daily_benchmark.csv','banner_evidence.csv','peer_evidence.csv'):
        p=folder/name; m=report['files'][name]; require(p.stat().st_size==m['bytes'] and sha(p)==m['sha256'],f'Benchmark artifact changed: {name}')
    evidence=defaultdict(set); bcounts=defaultdict(int)
    for r in csvrows(folder/'banner_evidence.csv'):
        k=(r['scenario'],int(r['target_premise_code']),int(r['item_code']),date.fromisoformat(r['date']))
        require(r['peer_banner'] and r['peer_banner']!=r['target_banner'] and r['peer_banner'] not in evidence[k],'Invalid banner evidence')
        evidence[k].add(r['peer_banner']); bcounts[k]+=int(r['n_outlets'])
    groups=defaultdict(list); seen=set()
    for r in csvrows(folder/'daily_benchmark.csv'):
        v={'scenario':r['scenario'],'premise_code':int(r['premise_code']),'item_code':int(r['item_code']),'day':date.fromisoformat(r['date']),'district':r['district'],'target_banner':r['target_banner'],'price':number(r['price']),'benchmark':optional(r['benchmark_price']),'gap_rm':optional(r['gap_rm']),'gap_pct':optional(r['gap_pct']),'status':r['evidence_status'],'banners':int(r['n_external_banners']),'outlets':int(r['n_external_outlets'])}
        k=key(v)+(v['day'],); require(k not in seen and v['scenario'] in SCENARIOS and v['price']>0,'Invalid benchmark grain'); seen.add(k)
        v['peer_set']=evidence.get(k,set()); require(len(v['peer_set'])==v['banners'] and bcounts.get(k,0)==v['outlets'],'Peer counts differ from evidence')
        if v['status']=='eligible':
            require(v['benchmark'] is not None and v['benchmark']>0 and v['banners']>=3 and close(v['gap_rm'],v['price']-v['benchmark']) and close(v['gap_pct'],100*(v['price']-v['benchmark'])/v['benchmark']),'Gap formula mismatch')
        else: require(v['benchmark'] is None and v['gap_rm'] is None and v['gap_pct'] is None,'Suppression failure')
        groups[key(v)].append(v)
    require(set(evidence)<=seen and len(seen)==report['independent_full_pilot_check']['target_scenario_rows'],'Benchmark count mismatch')
    for s in SCENARIOS:
        rs=[r for k,vs in groups.items() if k[0]==s for r in vs]; m=report['metrics'][s]
        require(len(rs)==m['all_targets'] and sum(r['status']=='eligible' for r in rs)==m['eligible_targets'],'Scenario count mismatch')
    return groups

def independent_check(groups,as_of,c,rows):
    # Separate direct calculation of the baseline rule, no call to classify or sign_gap.
    for v in rows:
        source=[r for r in groups[key(v)] if r['day']<=as_of]; last=max(source,key=lambda r:r['day'])
        recent=[r for r in source if 0<=(as_of-r['day']).days<c['lookback_calendar_days']]
        valid=[r for r in recent if r['status']=='eligible' and r['banners']>=c['min_banners']]
        direction=1 if (last['gap_pct'] or 0)>0 else -1
        def material(r): return r['gap_pct'] is not None and direction*r['gap_pct']+EPS>=c['gap_pct'] and direction*r['gap_rm']+EPS>=c['gap_rm']
        extreme=any(r['status']=='eligible' and abs(r['gap_pct'])+EPS>=c['extreme_gap_pct'] for r in recent)
        passes=(last['status']=='eligible' and last['banners']>=c['min_banners'] and (as_of-last['day']).days<=c['max_age_days'] and not extreme and len(valid)>=c['min_eligible_days'] and len(valid)+EPS>=len(recent)*c['min_coverage'] and material(last) and sum(map(material,valid))+EPS>=len(valid)*c['persistence'])
        require(passes==(v['status'] in PRICING),'Independent queue membership mismatch')
        if passes: require(v['status']==('persistent_premium' if direction==1 else 'persistent_discount'),'Independent direction mismatch')
        require(v['eligible_days']==len(valid) and v['observed_days']==len(recent) and v['latest_date']==last['day'].isoformat(),'Independent evidence mismatch')
    return len(rows)

def ids(rows): return {(r['premise_code'],r['item_code'],r['status']) for r in rows}
def compare(base,other,k):
    a,b=ids(ranked(base)),ids(ranked(other)); ta,tb=ids(ranked(base)[:k]),ids(ranked(other)[:k]); shared=a&b
    return {'base_queue':len(a),'alternative_queue':len(b),'shared_same_direction':len(shared),'added':len(b-a),'removed':len(a-b),'queue_jaccard':len(shared)/len(a|b) if a|b else None,'top_k_overlap':len(ta&tb),'base_top_k_size':len(ta),'alternative_top_k_size':len(tb)}

def write_csv(p,rows,fields=None):
    if fields is None: fields=list(rows[0]) if rows else []
    with p.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)

def main():
    t=time.perf_counter(); cp=ROOT/'config/investigation_rules.json'; c=read(cp); tests=fixture(c); print('PASS: hand-labelled investigation fixtures')
    as_of=date.fromisoformat(c['as_of']); folder=ROOT/'outputs/benchmark'; rp=folder/'benchmark_report.json'; report=read(rp)
    configp=ROOT/'config/pilot_identity_review.json'; require(sha(configp)==report['config_sha256'],'Identity review changed since benchmark')
    config=read(configp); products={r['item_code']:r for r in config['products']}; outlets={r['premise_code']:r for r in config['outlets']}
    groups=load_data(report,folder); require(max(r['day'] for vs in groups.values() for r in vs)==as_of,'As-of date differs from latest pilot observation')
    base=evaluate(groups,as_of,c,SCENARIOS[0]); secondary=evaluate(groups,as_of,c,SCENARIOS[1]); independent=independent_check(groups,as_of,c,base+secondary)
    require({(r['premise_code'],r['item_code']) for r in base}=={(r['premise_code'],r['item_code']) for r in secondary},'Scenario series mismatch')
    alts={'gap_5pct':{'gap_pct':5},'gap_15pct':{'gap_pct':15},'persistence_60pct':{'persistence':.6},'persistence_80pct':{'persistence':.8},'min_4_banners':{'min_banners':4},'min_7_days':{'min_eligible_days':7},'gap_rm_1':{'gap_rm':1.0}}
    sensitivity={name:compare(base,evaluate(groups,as_of,{**c,**over},SCENARIOS[0]),c['max_priority_items']) for name,over in alts.items()}
    sensitivity['include_secondary_mapping']=compare(base,secondary,c['max_priority_items'])
    primary_ranked=ranked(base); ranks={(r['premise_code'],r['item_code']):i for i,r in enumerate(primary_ranked,1)}
    def enrich(r):
        return {**r,'premise':outlets[r['premise_code']]['premise'],'item':products[r['item_code']]['item'],'unit':products[r['item_code']]['unit'],'identity_status':outlets[r['premise_code']]['status'],'rank':ranks.get((r['premise_code'],r['item_code'])) if r['scenario']==SCENARIOS[0] else None}
    all_rows=[enrich(r) for r in base+secondary]; queue=[enrich(r) for r in primary_ranked]; verification=[enrich(r) for r in base if r['status']=='verify_extreme_gap']; verification.sort(key=lambda r:(-r['extreme_days'],r['premise_code'],r['item_code']))
    # Exact source keys allow navigation from queue into the benchmark and peer evidence CSVs.
    histories=[]
    for k,vs in sorted(groups.items()):
        if k[0]!=SCENARIOS[0]: continue
        for r in sorted(vs,key=lambda x:x['day']):
            if r['day']>as_of: continue
            h={x:y for x,y in r.items() if x!='peer_set'}; h['day']=r['day'].isoformat(); h['external_banner_ids']=';'.join(sorted(r['peer_set'])); h['in_window']=0<=(as_of-r['day']).days<c['lookback_calendar_days']; histories.append(h)
    out=ROOT/'outputs/investigations'; out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.investigations-',dir=out) as temp:
        stage=Path(temp); fields=list(all_rows[0]); write_csv(stage/'all_series.csv',all_rows,fields); write_csv(stage/'pricing_queue.csv',queue,fields); write_csv(stage/'verification_queue.csv',verification,fields); write_csv(stage/'daily_history.csv',histories)
        payload={'phase':'4 pricing investigation pilot','generated_at_utc':datetime.now(timezone.utc).isoformat(),'as_of':as_of.isoformat(),'snapshot_id':report['snapshot_id'],'benchmark_report_sha256':sha(rp),'rules_sha256':sha(cp),'script_sha256':sha(Path(__file__)),'rules':c,'fixture':tests,'independent_series_checks':independent,'counts':{s:dict(Counter(r['status'] for r in rs)) for s,rs in [(SCENARIOS[0],base),(SCENARIOS[1],secondary)]},'series_total':{'supported_only':len(base),'including_secondary':len(secondary)},'pricing_queue_count':len(queue),'verification_queue_count':len(verification),'sensitivity':sensitivity,'sample_pricing_queue':queue[:10],'sample_verification_queue':verification[:5],'files':{p.name:{'sha256':sha(p),'bytes':p.stat().st_size} for p in stage.glob('*.csv')},'elapsed_seconds':round(time.perf_counter()-t,3),'limitations':['As-of is historical observation date, not live data; publication lag unknown. Banner mapping and category equivalence provisional. Thresholds are trial operating rules, not statistically calibrated. Evidence tier describes peer support, not probability or commercial impact. Persistence denominator is eligible observation dates, not calendar days. Extreme gaps route to verification, not proven errors. Sensitivity is same-period, not holdout validation. No demand, cost, margin or promotion outcomes; no actual price changes recommended.']}
        p=stage/'investigation_report.json'; p.write_text(json.dumps(payload,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8');
        for f in stage.glob('*.csv'): os.replace(f,out/f.name)
        os.replace(p,out/p.name)
    print(f'PASS: {independent} independent series checks; {len(queue)} pricing investigations and {len(verification)} verification cases')
    print('Report: outputs/investigations/investigation_report.json')

if __name__=='__main__': main()
