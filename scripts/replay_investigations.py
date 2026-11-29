"""Observation-time replay of frozen pilot rules; no live availability or business outcome claims."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import math, json, os, tempfile, time
import build_investigations as inv

ROOT = Path(__file__).resolve().parents[1]
HORIZON = 3
MIN_FUTURE = 2


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def ident(r):
    return (r['premise_code'], r['item_code'], r['status'])


def followup(rows, origin, end, direction, c):
    """Measure observed gap persistence, not true business outcomes."""
    stop = origin + timedelta(days=HORIZON)
    recent = [r for r in rows if origin < r['day'] <= stop]
    valid = [r for r in recent if r['status'] == 'eligible' and r['banners'] >= c['min_banners']]
    extreme = sum(abs(r['gap_pct']) + inv.EPS >= c['extreme_gap_pct'] for r in valid)
    same = sum(direction*r['gap_pct'] + inv.EPS >= c['gap_pct'] and
               direction*r['gap_rm'] + inv.EPS >= c['gap_rm'] for r in valid)
    share = same/len(valid) if valid else None
    if stop > end:
        outcome = 'right_censored'
    elif extreme:
        outcome = 'future_extreme_requires_verification'
    elif len(valid) < MIN_FUTURE or len(valid) + inv.EPS < c['min_coverage'] * len(recent):
        outcome = 'insufficient_future_evidence'
    elif share + inv.EPS >= c['persistence']:
        outcome = 'observed_gap_persists'
    else:
        outcome = 'observed_gap_not_persistent'
    return {'followup_end': stop.isoformat(), 'future_observed_days': len(recent),
            'future_eligible_days': len(valid), 'future_material_same_direction_days': same,
            'future_persistence': share, 'future_extreme_days': extreme, 'followup_status': outcome}


def fixture(c):
    d = date(2026,10,25)
    def row(offset, pct=20, status='eligible'):
        return {'day':d+timedelta(days=offset),'gap_pct':pct if status=='eligible' else None,
                'gap_rm':pct/10 if status=='eligible' else None,'status':status,'banners':4 if status=='eligible' else 2}
    end=d+timedelta(days=3)
    cases=[([row(0,-90),row(1),row(2),row(4,-90)],end,1,'observed_gap_persists'),
           ([row(1),row(2,-20),row(3,0)],end,1,'observed_gap_not_persistent'),
           ([row(1)],end,1,'insufficient_future_evidence'),
           ([row(1),row(2),row(3,status='insufficient_external_banners')],end,1,'insufficient_future_evidence'),
           ([row(1,55),row(2)],end,1,'future_extreme_requires_verification'),
           ([row(1),row(2)],d+timedelta(days=2),1,'right_censored'),
           ([row(1,-20),row(3,-20)],end,-1,'observed_gap_persists')]
    for rs, finish, direction, expected in cases:
        require(followup(rs,d,finish,direction,c)['followup_status']==expected, f'Follow-up fixture failed: {expected}')
    check=followup(cases[0][0],d,end,1,c)
    require(check['future_observed_days']==2 and check['future_persistence']==1, 'Forward window boundaries failed')
    return {'passed':True,'cases':len(cases)+1}


def same_value(actual, stored):
    if actual is None:
        return stored == ''
    if isinstance(actual, (int,float)):
        return math.isclose(actual,float(stored),rel_tol=1e-9,abs_tol=1e-9)
    return str(actual)==stored


def check_final(rows, old_rows, queue, verification, report):
    old={inv.key(r):r for r in old_rows}
    require(len(old)==len(old_rows)==len(rows),'Final series grain mismatch')
    for r in rows:
        k=tuple(str(x) for x in inv.key(r)); prior=old[k]
        for name,value in r.items():
            require(same_value(value,prior[name]),f'Final replay differs: {k} {name}')
    for s in inv.SCENARIOS:
        require(dict(Counter(r['status'] for r in rows if r['scenario']==s))==report['counts'][s], 'Final status totals differ')
    base=[r for r in rows if r['scenario']=='supported_only']
    expected=inv.ranked(base)
    require([tuple(str(x) for x in ident(r)) for r in expected]==[ident(r) for r in queue], 'Final ranking differs')
    require(all(int(r['rank'])==i for i,r in enumerate(queue,1)), 'Invalid published ranks')
    verified=[r for r in base if r['status']=='verify_extreme_gap']
    require({tuple(str(x) for x in ident(r)) for r in verified}=={ident(r) for r in verification},'Final verification membership differs')
    require(len(verified)==len(verification)==report['verification_queue_count'] and len(queue)==report['pricing_queue_count'],'Final queue count differs')
    require(not ({(r['premise_code'],r['item_code']) for r in queue}&{(r['premise_code'],r['item_code']) for r in verification}),'Queues overlap')
    return len(rows)


def replay(groups, start, end, c):
    decisions=[]; followups=[]; summaries=[]; previous=None; previous_top=None
    checks=0; prefix_checks=0; seen_alerts=set()
    first=start+timedelta(days=c['lookback_calendar_days']-1)
    require(first<=end,'Not enough calendar span for full lookback')
    for n in range((end-first).days+1):
        origin=first+timedelta(days=n)
        prefix={k:[r for r in rs if r['day']<=origin] for k,rs in groups.items()}
        all_rows=[]
        for s in inv.SCENARIOS:
            rs=inv.evaluate(groups,origin,c,s)
            require(rs==inv.evaluate(prefix,origin,c,s),f'Future row dependence: {origin} {s}')
            prefix_checks+=len(rs)
            checks+=inv.independent_check(groups,origin,c,rs)
            all_rows+=rs
        base=[r for r in all_rows if r['scenario']=='supported_only']
        ranked=inv.ranked(base); rank={ident(r):i for i,r in enumerate(ranked,1)}
        keys=set(rank); top=set(ident(r) for r in ranked[:c['max_priority_items']])
        summary={'as_of':origin.isoformat(),'series':len(base),'pricing_queue':len(keys),
                 'verification_queue':sum(r['status']=='verify_extreme_gap' for r in base),
                 'new_to_previous_day':None if previous is None else len(keys-previous),
                 'removed_from_previous_day':None if previous is None else len(previous-keys),
                 'first_seen_in_replay':len(keys-seen_alerts),
                 'queue_jaccard_previous_day':None if previous is None or not(keys|previous) else len(keys&previous)/len(keys|previous),
                 'top_k_overlap_previous_day':None if previous_top is None else len(top&previous_top),
                 'counts':dict(Counter(r['status'] for r in base))}
        require(sum(summary['counts'].values())==len(base),'Daily reconciliation failed')
        summaries.append(summary); seen_alerts|=keys; previous=keys; previous_top=top
        for r in all_rows:
            decisions.append({**r,'rank':rank.get(ident(r)) if r['scenario']=='supported_only' else None})
        # Comparator is the exact same rule with persistence alone switched off; not an outcome label.
        candidate=inv.ranked(inv.evaluate(groups,origin,{**c,'persistence':0},'supported_only'))
        require(keys <= {ident(r) for r in candidate}, 'Persistence filter not nested')
        for r in candidate:
            is_alert=ident(r) in keys
            direction=1 if r['status']=='persistent_premium' else -1
            f=followup(groups[inv.key(r)],origin,end,direction,c)
            followups.append({'as_of':origin.isoformat(),'premise_code':r['premise_code'],'item_code':r['item_code'],
                              'district':r['district'],'direction':'premium' if direction==1 else 'discount',
                              'cohort':'persistence_gate_pass' if is_alert else 'persistence_gate_fail',
                              'rank':rank.get(ident(r)), 'origin_gap_pct':r['gap_pct'],
                              'origin_persistence':r['persistence'],**f})
    cohorts={}
    for cohort in ('persistence_gate_pass','persistence_gate_fail'):
        rs=[r for r in followups if r['cohort']==cohort]; counts=Counter(r['followup_status'] for r in rs)
        adequate=counts['observed_gap_persists']+counts['observed_gap_not_persistent']
        cohorts[cohort]={'candidate_occurrences':len(rs),'distinct_outlet_item_pairs':len({(r['premise_code'],r['item_code']) for r in rs}),
                         'outcomes':dict(counts),'fully_evaluable_occurrences':adequate,
                         'observed_persistence_rate_among_evaluable':counts['observed_gap_persists']/adequate if adequate else None}
    require(sum(sum(v['outcomes'].values()) for v in cohorts.values())==len(followups),'Follow-up count mismatch')
    return decisions,followups,summaries,cohorts,checks,prefix_checks,len(seen_alerts)


def main():
    t=time.perf_counter(); cp=ROOT/'config/investigation_rules.json'; c=inv.read(cp)
    brp=ROOT/'outputs/benchmark/benchmark_report.json'; br=inv.read(brp)
    ip=ROOT/'outputs/investigations/investigation_report.json'; ir=inv.read(ip)
    require(inv.sha(brp)==ir['benchmark_report_sha256'] and inv.sha(cp)==ir['rules_sha256'] and c==ir['rules'], 'Upstream rules/report changed')
    require(inv.sha(Path(inv.__file__))==ir['script_sha256'],'Investigation implementation changed')
    require(ir['fixture']['passed'] and ir['independent_series_checks']==sum(ir['series_total'].values()),'Upstream checks incomplete')
    for name,meta in ir['files'].items():
        p=ip.parent/name; require(p.stat().st_size==meta['bytes'] and inv.sha(p)==meta['sha256'],f'Changed investigation output: {name}')
    identity=ROOT/'config/pilot_identity_review.json'; require(inv.sha(identity)==br['config_sha256'],'Changed identity mapping')
    tests=fixture(c); print('PASS: forward evaluation fixtures')
    groups=inv.load_data(br,brp.parent)
    start=min(r['day'] for rs in groups.values() for r in rs); end=max(r['day'] for rs in groups.values() for r in rs)
    require(end.isoformat()==ir['as_of'],'As-of mismatch')
    decisions,followups,days,cohorts,checks,prefix_checks,unique=replay(groups,start,end,c)
    final=[{k:v for k,v in r.items() if k!='rank'} for r in decisions if r['as_of']==end.isoformat()]
    final_checks=check_final(final,inv.csvrows(ip.parent/'all_series.csv'),inv.csvrows(ip.parent/'pricing_queue.csv'),inv.csvrows(ip.parent/'verification_queue.csv'),ir)
    # Explain a non-monotonic threshold result rather than claiming tighter gates always shrink the queue.
    base=[r for r in final if r['scenario']=='supported_only']; alt=inv.evaluate(groups,end,{**c,'min_banners':4},'supported_only')
    old={(r['premise_code'],r['item_code']):r for r in base}; added=[]
    for r in inv.ranked(alt):
        b=old[(r['premise_code'],r['item_code'])]
        if b['status'] not in inv.PRICING or b['status']!=r['status']:
            added.append({'premise_code':r['premise_code'],'item_code':r['item_code'],
                          'before':{k:b[k] for k in ('status','eligible_days','same_direction_material_days','persistence','eligible_share_of_observed')},
                          'after':{k:r[k] for k in ('status','eligible_days','same_direction_material_days','persistence','eligible_share_of_observed')}})
    out=ROOT/'outputs/validation'; out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.replay-',dir=out) as temp:
        stage=Path(temp); inv.write_csv(stage/'replay_decisions.csv',decisions); inv.write_csv(stage/'forward_followup.csv',followups)
        inv.write_csv(stage/'daily_workload.csv',[{k:v for k,v in r.items() if k!='counts'} for r in days])
        payload={'phase':'5 observation-time historical replay','generated_at_utc':datetime.now(timezone.utc).isoformat(),
                 'snapshot_id':ir['snapshot_id'],'investigation_report_sha256':inv.sha(ip),'benchmark_report_sha256':inv.sha(brp),
                 'rules_sha256':inv.sha(cp),'script_sha256':inv.sha(Path(__file__)),'fixture':tests,
                 'observed_date_range':[start.isoformat(),end.isoformat()],'replay_dates':[r['as_of'] for r in days],
                 'full_horizon_origins':sum(date.fromisoformat(r['as_of'])+timedelta(days=HORIZON)<=end for r in days),
                 'followup_calendar_days':HORIZON,'min_future_eligible_days':MIN_FUTURE,
                 'independent_queue_membership_checks':checks,'prefix_invariance_checks':prefix_checks,'final_reconciled_series':final_checks,
                 'distinct_directional_alerts':unique,'pricing_alert_occurrences':sum(r['pricing_queue'] for r in days),
                 'daily_workload':days,'followup_cohorts':cohorts,'min_4_banner_added_cases':added,
                 'files':{p.name:{'bytes':p.stat().st_size,'sha256':inv.sha(p)} for p in stage.glob('*.csv')},
                 'elapsed_seconds':round(time.perf_counter()-t,3),
                 'limitations':['Same October snapshot, retrospective rules and metadata; no independent month or publication-time availability. Full calendar window does not imply complete survey observations.','Three-day forward gap persistence is a proxy diagnostic, not business impact or true alert accuracy. Future extreme gaps and insufficient evidence are distinct from negative outcomes.','Overlapping windows and repeated outlet-item pairs are dependent; cohort rates are descriptive only, not a causal or statistically independent comparison. No tuning on these results.','Observed price gaps may reflect grade, promotions, sampling, or ownership differences. No repricing recommendations.']}
        p=stage/'replay_report.json'; p.write_text(json.dumps(payload,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
        for f in stage.glob('*.csv'): os.replace(f,out/f.name)
        os.replace(p,out/p.name)
    print(f'PASS: {checks} independent membership checks, {prefix_checks} future-row invariance checks, {final_checks} final series reconciled')
    print(f'Replayed {len(days)} dates; {unique} distinct directional alerts; {len(followups)} follow-up candidates')
    print('Report: outputs/validation/replay_report.json')

if __name__=='__main__': main()
