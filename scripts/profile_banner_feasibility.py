"""Small historical pilot: banner-exclusion feasibility, not certified ownership."""
from collections import defaultdict, Counter
from pathlib import Path
import hashlib, json, time, os, sys
from datetime import datetime, timezone


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def assess(rows, banners):
    groups=defaultdict(list)
    for date, district, item, outlet in rows:
        groups[(date,district,item)].append(outlet)
    result=[]
    for (date,district,item),outlets in sorted(groups.items()):
        check(len(set(outlets))==len(outlets),'Duplicate pilot grain')
        counts=Counter(banners[o] for o in outlets if o in banners)
        for outlet in outlets:
            banner=banners.get(outlet)
            external_outlets=sum(counts.values())-counts[banner] if banner else 0
            external_banners=len(counts)-1 if banner else 0
            result.append((date,district,item,outlet,banner,len(outlets)-1,external_outlets,external_banners))
    return result


def fixture():
    rows=[('2026-10-10','A',1,i) for i in range(1,7)] + [('2026-10-10','B',1,7),('2026-10-11','A',1,7),('2026-10-10','A',2,7)]
    mapping={1:'a',2:'a',3:'b',4:'b',5:'c',7:'d'}
    result=assess(rows,mapping)
    indexed={r[:4]:r[4:] for r in result}
    check(indexed[rows[0]]==('a',5,3,2),'Same banner or unknown exclusion failed')
    check(indexed[rows[4]]==('c',5,4,2),'Multiple outlets per banner miscounted')
    check(indexed[rows[5]]==(None,5,0,0),'Unknown target incorrectly qualified')
    check(all(indexed[r][1:]==(0,0,0) for r in rows[-3:]),'Market/date/item separation failed')
    return {'passed':True,'fixture_rows':len(rows)}


def summarize(result):
    observed=len(result); known=sum(r[4] is not None for r in result)
    def count(f): return sum(f(r) for r in result)
    metrics={'all_targets':observed,'mapped_targets':known,'unmapped_targets':observed-known,
        'outlet_only_ge3':count(lambda r:r[5]>=3),
        'external_outlets_ge3':count(lambda r:r[6]>=3),
        'external_banners_ge2':count(lambda r:r[7]>=2),
        'external_banners_ge3':count(lambda r:r[7]>=3),
        'external_banners_ge4':count(lambda r:r[7]>=4),
        'external_banners_ge3_and_outlets_ge5':count(lambda r:r[7]>=3 and r[6]>=5)}
    metrics['external_banners_ge3_pct_all']=round(100*metrics['external_banners_ge3']/observed,4) if observed else None
    metrics['external_banners_ge3_pct_mapped']=round(100*metrics['external_banners_ge3']/known,4) if known else None
    eligible=[r for r in result if r[7]>=3]
    series=Counter((r[1],r[2],r[3]) for r in eligible)
    metrics['outlet_item_series_ge3_external_banners_on_at_least_3_days']=sum(n>=3 for n in series.values())
    metrics['outlet_item_series_ge3_external_banners_on_at_least_5_days']=sum(n>=5 for n in series.values())
    return metrics


def run_checks(rows,result,mapping):
    # Independent direct enumeration, deterministic spaced sample, including unknowns.
    by_key={r[:4]:r for r in result}
    check(len(by_key)==len(rows)==len(result),'Target reconciliation failed')
    sample=sorted(rows)[::max(1,len(rows)//100)]
    for row in sample:
        day,district,item,outlet=row
        peers={p[3] for p in rows if p[:3]==row[:3] and p[3]!=outlet}
        ext={p for p in peers if outlet in mapping and p in mapping and mapping[p]!=mapping[outlet]}
        check(by_key[row][5:]==(len(peers),len(ext),len({mapping[p] for p in ext})),f'Independent check failed: {row}')
    return len(sample)


def main():
    import duckdb
    import profile_data_quality as dq
    start=time.perf_counter(); tests=fixture(); print('PASS: hand-labelled banner exclusion fixture')
    root=dq.ROOT; out=dq.OUT
    paths={name:out/name for name in ('source_manifest.json','data_quality_profile.json','market_feasibility.json','identity_audit_candidates.json')}
    manifest,quality,feas,identity=[json.loads(p.read_text(encoding='utf-8')) for p in paths.values()]
    config_path=root/'config/pilot_identity_review.json'; config=json.loads(config_path.read_text(encoding='utf-8'))
    check(manifest['month']==quality['month']==feas['month']==identity['month']=='2026-10','Snapshot mismatch')
    check(sha(paths['identity_audit_candidates.json'])==config['identity_audit_sha256'],'Identity report changed from reviewed snapshot')
    for name,field in [('source_manifest.json','source_manifest_sha256'),('data_quality_profile.json','quality_profile_sha256'),('market_feasibility.json','market_feasibility_sha256')]:
        check(sha(paths[name])==identity[field],f'{name} changed')
    check(sha(Path(dq.__file__))==quality['script_sha256'],'Quality script changed')
    check(identity['synthetic_checks']['passed'] and identity['reconciliation_passed'] and identity['market_reconciliation_passed'],'Identity gate failed')
    source_outlets={r['premise_code']:r for r in identity['outlet_candidates']}
    review={r['premise_code']:r for r in config['outlets']}
    check(len(review)==len(config['outlets'])==len(source_outlets) and review.keys()==source_outlets.keys(),'Outlet review incomplete')
    for code,r in review.items():
        check(all(r[k]==source_outlets[code][k] for k in ('premise','address','district')),'Source outlet metadata changed')
        check(r['status'] in ('supported','secondary','unresolved'),'Invalid status')
        check(bool(r['banner_id'])==(r['status']!='unresolved'),'Unresolved mapping must stay null')
        if r['banner_id']: check(bool(r['evidence_url']),'Missing evidence URL')
    products={r['item_code']:r for r in config['products']}; original={r['item_code']:r for r in identity['product_candidates']}
    check(products.keys()==original.keys() and len(products)==len(config['products']),'Product review incomplete')
    for code,r in products.items():
        check(all(r[k]==original[code][k] for k in ('item','unit')),'Product metadata changed')
    focused={code for code,r in products.items() if r['review_class']=='specified_category_candidate'}
    with duckdb.connect() as con:
        con.execute('SET threads=2'); con.execute("SET memory_limit='1GB'")
        sources=dq.verify_and_load(con,manifest); dq.build_quality_tables(con,manifest['month']); rec=dq.reconciliation(con,manifest['month'])
        for key in ('source_rows','retained_keys','duplicates_removed','quarantined_rows'):
            check(rec[key]==feas['reconciliation'][key],'Quality reconciliation changed')
        rows=con.execute("SELECT date,district,item_code,premise_code FROM valid_prices WHERE state='Selangor' AND district IN ('Petaling','Petaling Jaya') AND premise_type='Pasar Raya / Supermarket'").fetchall()
    check(set(r[3] for r in rows)==review.keys(),'Observed outlet set changed')
    check(Counter(r[3] for r in rows)==Counter({c:r['target_rows'] for c,r in source_outlets.items()}),'Outlet observation totals changed')
    output={}
    for name,accepted in [('supported_evidence',{'supported'}),('including_secondary_evidence',{'supported','secondary'})]:
        mapping={c:r['banner_id'] for c,r in review.items() if r['status'] in accepted}
        result=assess(rows,mapping); sample=run_checks(rows,result,mapping)
        for market in identity['markets']:
            sub=[r for r in result if r[1]==market['district']]
            check(len(sub)==market['target_rows'] and sum(r[5]>=3 for r in sub)==market['ge_3'],'Prior pilot coverage changed')
        scopes={'all_pilot_items':result,'shortlisted_30':[r for r in result if r[2] in products],'specified_category_candidates':[r for r in result if r[2] in focused]}
        output[name]={'mapped_outlets':len(mapping),'distinct_mapped_banners':len(set(mapping.values())),'independent_sample_checks':sample,
            'scopes':{scope:{'overall':summarize(rr),'by_market':{market:summarize([r for r in rr if r[1]==market]) for market in ('Petaling','Petaling Jaya')}} for scope,rr in scopes.items()},
            'focused_product_by_market':[{'item_code':code,'district':market,**summarize([r for r in result if r[1]==market and r[2]==code])} for code in sorted(focused) for market in ('Petaling','Petaling Jaya')]}
        print(name,output[name]['scopes']['specified_category_candidates']['overall'])
    report={'phase':'pilot banner-exclusion feasibility','month':manifest['month'],'generated_at_utc':datetime.now(timezone.utc).isoformat(),'elapsed_seconds':round(time.perf_counter()-start,3),'config_sha256':sha(config_path),'identity_audit_sha256':sha(paths['identity_audit_candidates.json']),'script_sha256':sha(Path(__file__)),'fixture':tests,'reconciliation_passed':True,'sources':sources,'limitations':['Banner group is a proxy, not legal ownership or verified historical affiliation.','Unknown targets and peers excluded from external counts but kept in all-target denominator.','All matched groups use same date, recorded district, state, format and exact item code.','Specified product category is not verified SKU equivalence.','Repeated eligible dates are not persistent price gaps.','No benchmark price or commercial outcome calculated.'],'results':output}
    target=out/'banner_feasibility.json'; temp=target.with_suffix('.json.part'); temp.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8'); os.replace(temp,target)
    print('PASS: all reconciliation and independent samples; saved',target.relative_to(root))

if __name__=='__main__':
    try:
        if '--fixture-only' in sys.argv: print(fixture())
        else: main()
    except Exception as exc:
        print(f'FAILED: {exc}. Do not upload stale output.',file=sys.stderr); raise
