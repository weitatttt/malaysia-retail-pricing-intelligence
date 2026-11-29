r"""Phase 1.2: PriceCatcher discovery quality and coverage. No source mutation.
Run from the project root: .venv\Scripts\python.exe scripts\profile_data_quality.py
Uses the exact content-addressed source snapshots named by source_manifest.json.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import math
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs' / 'discovery'

SCHEMAS = {
    'raw_prices': {'date': 'DATE', 'premise_code': 'BIGINT', 'item_code': 'BIGINT', 'price': 'DOUBLE'},
    'raw_items': {'item_code': 'BIGINT', 'item': 'VARCHAR', 'unit': 'VARCHAR', 'item_group': 'VARCHAR', 'item_category': 'VARCHAR'},
    'raw_premises': {'premise_code': 'BIGINT', 'premise': 'VARCHAR', 'address': 'VARCHAR', 'premise_type': 'VARCHAR', 'state': 'VARCHAR', 'district': 'VARCHAR'},
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def query(con, sql, params=None):
    cur = con.execute(sql, params or [])
    columns = [x[0] for x in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def one(con, sql, params=None):
    return query(con, sql, params)[0]


def qi(name):
    return '"' + name.replace('"', '""') + '"'


def lit(value):
    return "'" + str(value).replace("'", "''") + "'"


def sha256_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def verify_and_load(con, manifest):
    month = manifest['month']
    files = {f'pricecatcher_{month}.parquet': 'raw_prices', 'lookup_item.parquet': 'raw_items', 'lookup_premise.parquet': 'raw_premises'}
    require(len(manifest['sources']) == 3, 'Expected three source entries')
    seen = set()
    result = {}
    for src in manifest['sources']:
        path = (ROOT / src['relative_path']).resolve()
        require(path.is_relative_to((ROOT / 'data' / 'raw').resolve()), 'Source outside raw data directory')
        table = files.get(path.name)
        require(table and table not in seen, f'Unexpected or repeated input: {path.name}')
        seen.add(table)
        require(path.is_file(), f'Missing file: {path}')
        require(path.stat().st_size == src['bytes'], f'Size mismatch: {path.name}')
        require(sha256_file(path) == src['sha256'], f'SHA-256 mismatch: {path.name}')
        con.execute(f'CREATE VIEW {table} AS SELECT * FROM read_parquet({lit(path.as_posix())})')
        schema = {r[0]: r[1] for r in con.execute(f'DESCRIBE {table}').fetchall()}
        require(schema == SCHEMAS[table] == src['schema'], f'Schema mismatch: {table}; review before proceeding')
        n = con.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        require(n == src['rows'], f'Row count mismatch: {table}')
        result[table] = {'rows': n, 'bytes': src['bytes'], 'sha256': src['sha256'], 'schema': schema,
                         'source_url': src['source_url'], 'last_modified': src.get('http_headers', {}).get('Last-Modified'),
                         'relative_path': src['relative_path']}
    require(seen == set(SCHEMAS), 'Missing a required source')
    return result


def lookup_summary(con, table, key):
    return {
        'key_counts': one(con, f'''SELECT count(*) AS n_rows, count(DISTINCT {key}) AS distinct_nonnull_codes,
            count(*) FILTER (WHERE {key} IS NULL) AS null_code_rows,
            count(*) FILTER (WHERE {key} = -1) AS documented_unknown_code_rows,
            count(*) FILTER (WHERE {key} <= 0 AND {key} <> -1) AS other_nonpositive_code_rows FROM {table}'''),
        'duplicate_keys': one(con, f'''SELECT count(*) AS n_keys, coalesce(sum(n),0)::BIGINT AS affected_rows,
            coalesce(sum(n-1),0)::BIGINT AS extra_rows FROM
            (SELECT {key}, count(*) n FROM {table} WHERE {key} IS NOT NULL GROUP BY {key} HAVING count(*)>1)'''),
        'duplicate_key_examples': query(con, f'''SELECT {key}, count(*) AS n_rows FROM {table}
            WHERE {key} IS NOT NULL GROUP BY {key} HAVING count(*)>1 ORDER BY n_rows DESC, {key} LIMIT 20'''),
        'nonpositive_code_values': query(con, f'SELECT {key} AS code, count(*) AS n_rows FROM {table} WHERE {key} <= 0 GROUP BY {key} ORDER BY {key}'),
    }


def build_quality_tables(con, month):
    # All raw observations are grouped by the hypothesised grain, even when the key is null.
    con.execute('''CREATE TEMP TABLE exact_groups AS
        SELECT date, premise_code, item_code, price, count(*) AS n
        FROM raw_prices GROUP BY date, premise_code, item_code, price''')
    con.execute('''CREATE TEMP TABLE grain AS
        SELECT date, premise_code, item_code, sum(n)::BIGINT AS raw_n,
            count(*) AS exact_groups_n, count(DISTINCT price) AS distinct_nonnull_prices,
            bool_or(price IS NULL OR NOT isfinite(price) OR price <= 0) AS has_invalid_price,
            min(price) AS candidate_price
        FROM exact_groups GROUP BY date, premise_code, item_code''')
    for table, key, attrs, name in [
        ('raw_items', 'item_code', ['item','unit','item_group','item_category'], 'item_keys'),
        ('raw_premises','premise_code',['premise','address','premise_type','state','district'], 'premise_keys'),
    ]:
        attrs_sql = ', '.join(f'any_value({qi(a)}) AS {qi(a)}' for a in attrs)
        con.execute(f'CREATE TEMP TABLE {name} AS SELECT {key}, count(*) AS lookup_n, {attrs_sql} FROM {table} WHERE {key} IS NOT NULL GROUP BY {key}')
    item_bad = ' OR '.join(f"(i.{qi(c)} IS NULL OR trim(i.{qi(c)}) = '' OR lower(trim(i.{qi(c)})) IN ('unknown', 'tidak diketahui'))" for c in ['item','unit'])
    premise_bad = ' OR '.join(f"(p.{qi(c)} IS NULL OR trim(p.{qi(c)}) = '' OR lower(trim(p.{qi(c)})) IN ('unknown', 'unknown premise', 'tidak diketahui'))" for c in ['premise','state','district','premise_type'])
    # Any invalid price within a structurally valid key quarantines the whole key.
    # Lookup groups are unique by construction, so joins cannot fan out raw keys.
    con.execute(f'''CREATE TEMP TABLE assessed AS
        SELECT g.*, i.item, i.unit, i.item_group, i.item_category,
            p.premise, p.address, p.premise_type, p.state, p.district,
            i.lookup_n AS item_lookup_n, p.lookup_n AS premise_lookup_n,
            CASE WHEN g.item_code IS NULL THEN 'null_code'
                 WHEN g.item_code = -1 THEN 'documented_unknown_code'
                 WHEN g.item_code <= 0 THEN 'other_nonpositive_code'
                 WHEN i.lookup_n IS NULL THEN 'unmatched'
                 WHEN i.lookup_n <> 1 THEN 'nonunique_lookup'
                 WHEN {item_bad} THEN 'missing_required_metadata'
                 ELSE 'eligible_lookup' END AS item_status,
            CASE WHEN g.premise_code IS NULL THEN 'null_code'
                 WHEN g.premise_code = -1 THEN 'documented_unknown_code'
                 WHEN g.premise_code <= 0 THEN 'other_nonpositive_code'
                 WHEN p.lookup_n IS NULL THEN 'unmatched'
                 WHEN p.lookup_n <> 1 THEN 'nonunique_lookup'
                 WHEN {premise_bad} THEN 'missing_required_metadata'
                 ELSE 'eligible_lookup' END AS premise_status
        FROM grain g LEFT JOIN item_keys i ON g.item_code=i.item_code
        LEFT JOIN premise_keys p ON g.premise_code=p.premise_code''')
    con.execute(f'''CREATE TEMP TABLE classified AS SELECT *, CASE
        WHEN date IS NULL OR strftime(date, '%Y-%m') <> {lit(month)} THEN 'invalid_date'
        WHEN item_code IS NULL OR premise_code IS NULL OR item_code <= 0 OR premise_code <= 0 THEN 'invalid_code'
        WHEN has_invalid_price THEN 'invalid_price_within_key'
        WHEN distinct_nonnull_prices <> 1 THEN 'conflicting_prices'
        WHEN item_status <> 'eligible_lookup' THEN 'item_lookup_ineligible'
        WHEN premise_status <> 'eligible_lookup' THEN 'premise_lookup_ineligible'
        ELSE 'retained' END AS disposition FROM assessed''')
    con.execute('''CREATE TEMP TABLE valid_prices AS SELECT date, premise_code, item_code,
        candidate_price AS price, item, unit, item_group, item_category, premise,
        address, trim(premise_type) AS premise_type, trim(state) AS state, trim(district) AS district
        FROM classified WHERE disposition='retained' ''')


def reconciliation(con, month):
    raw_n = con.execute('SELECT count(*) FROM raw_prices').fetchone()[0]
    stage = one(con, '''SELECT count(*) AS grouped_keys, coalesce(sum(raw_n),0)::BIGINT AS reconstructed_raw_rows,
        count(*) FILTER (WHERE disposition='retained') AS retained_keys,
        coalesce(sum(raw_n-1) FILTER (WHERE disposition='retained'),0)::BIGINT AS duplicates_removed,
        coalesce(sum(raw_n) FILTER (WHERE disposition<>'retained'),0)::BIGINT AS quarantined_rows FROM classified''')
    stage['source_rows'] = raw_n
    stage['grain_keys_before_lookup_join'] = con.execute('SELECT count(*) FROM grain').fetchone()[0]
    stage['keys_after_lookup_join'] = con.execute('SELECT count(*) FROM assessed').fetchone()[0]
    stage['valid_table_rows'] = con.execute('SELECT count(*) FROM valid_prices').fetchone()[0]
    stage['valid_distinct_keys'] = con.execute('SELECT count(*) FROM (SELECT DISTINCT date, premise_code, item_code FROM valid_prices)').fetchone()[0]
    require(stage['reconstructed_raw_rows'] == raw_n, 'Raw count reconciliation failed')
    require(stage['retained_keys'] + stage['duplicates_removed'] + stage['quarantined_rows'] == raw_n, 'Disposition reconciliation failed')
    require(stage['grain_keys_before_lookup_join'] == stage['keys_after_lookup_join'] == stage['grouped_keys'], 'Lookup join fanout')
    require(stage['valid_table_rows'] == stage['valid_distinct_keys'] == stage['retained_keys'], 'Valid table grain mismatch')
    # Independent route: directly join raw records to unique, usable lookup rows, then group.
    # Do not reuse classified/grain/valid_prices for this calculation.
    independent = one(con, '''WITH usable_items AS (
        SELECT item_code FROM raw_items WHERE item_code > 0 GROUP BY item_code
        HAVING count(*)=1 AND count(*) FILTER (WHERE item IS NOT NULL AND trim(item) <> ''
          AND lower(trim(item)) NOT IN ('unknown','tidak diketahui') AND unit IS NOT NULL AND trim(unit) <> ''
          AND lower(trim(unit)) NOT IN ('unknown','tidak diketahui'))=1
      ), usable_premises AS (
        SELECT premise_code FROM raw_premises WHERE premise_code>0 GROUP BY premise_code
        HAVING count(*)=1 AND count(*) FILTER (WHERE premise IS NOT NULL AND trim(premise)<>''
          AND lower(trim(premise)) NOT IN ('unknown','unknown premise','tidak diketahui')
          AND state IS NOT NULL AND trim(state)<>'' AND lower(trim(state)) NOT IN ('unknown','unknown premise','tidak diketahui')
          AND district IS NOT NULL AND trim(district)<>'' AND lower(trim(district)) NOT IN ('unknown','unknown premise','tidak diketahui')
          AND premise_type IS NOT NULL AND trim(premise_type)<>'' AND lower(trim(premise_type)) NOT IN ('unknown','unknown premise','tidak diketahui'))=1
      ), accepted AS (
        SELECT r.date,r.premise_code,r.item_code, count(*) AS n, min(price) AS price
        FROM raw_prices r JOIN usable_items i USING(item_code) JOIN usable_premises p USING(premise_code)
        WHERE r.date IS NOT NULL AND strftime(r.date,'%Y-%m')=?
        GROUP BY r.date,r.premise_code,r.item_code
        HAVING count(*) FILTER (WHERE price IS NULL OR NOT isfinite(price) OR price<=0)=0 AND count(DISTINCT price)=1
      ) SELECT count(*) AS retained_keys, coalesce(sum(n-1),0)::BIGINT AS duplicates_removed,
        sum(price) AS sum_retained_prices FROM accepted''', [month])
    require(independent['retained_keys'] == stage['retained_keys'] and independent['duplicates_removed'] == stage['duplicates_removed'], 'Independent retained/duplicate reconciliation failed')
    direct_sum = con.execute('SELECT sum(price) FROM valid_prices').fetchone()[0]
    require((direct_sum is None and independent['sum_retained_prices'] is None) or (direct_sum is not None and independent['sum_retained_prices'] is not None and math.isclose(direct_sum, independent['sum_retained_prices'], rel_tol=1e-10, abs_tol=1e-8)), 'Independent retained price sum mismatch')
    stage['independent_raw_join_check'] = independent
    stage['checks_passed'] = True
    return stage


def profile(con, month):
    results = {}
    for table, schema in SCHEMAS.items():
        fields = []
        for column, dtype in schema.items():
            c = qi(column)
            fields.append(f'count(*) FILTER (WHERE {c} IS NULL) AS {qi(column+"_null")}')
            if dtype == 'VARCHAR':
                fields.append(f"count(*) FILTER (WHERE trim({c})='') AS {qi(column+'_blank')}")
        results[table] = {'null_blank_counts': one(con, 'SELECT '+', '.join(fields)+' FROM '+table),
                          'sample_rows': query(con, f'SELECT * FROM {table} ORDER BY '+', '.join(qi(c) for c in schema)+' LIMIT 5')}
    results['raw_items'].update(lookup_summary(con,'raw_items','item_code'))
    results['raw_premises'].update(lookup_summary(con,'raw_premises','premise_code'))
    results['raw_prices']['price_quality'] = one(con, '''SELECT count(*) FILTER (WHERE price IS NULL) AS null_prices,
        count(*) FILTER (WHERE NOT isfinite(price)) AS nonfinite_prices,
        count(*) FILTER (WHERE isfinite(price) AND price=0) AS zero_prices,
        count(*) FILTER (WHERE isfinite(price) AND price<0) AS negative_prices,
        min(price) FILTER (WHERE isfinite(price) AND price>0) AS min_positive_price,
        quantile_cont(price,[0.01,0.25,0.5,0.75,0.99]) FILTER (WHERE isfinite(price) AND price>0) AS positive_price_quantiles,
        max(price) FILTER (WHERE isfinite(price) AND price>0) AS max_positive_price FROM raw_prices''')
    results['raw_prices']['code_quality'] = one(con, '''SELECT count(*) FILTER (WHERE item_code=-1) AS item_unknown_rows,
        count(*) FILTER (WHERE premise_code=-1) AS premise_unknown_rows,
        count(*) FILTER (WHERE item_code<=0 AND item_code<>-1) AS item_other_nonpositive_rows,
        count(*) FILTER (WHERE premise_code<=0 AND premise_code<>-1) AS premise_other_nonpositive_rows FROM raw_prices''')
    results['grain'] = one(con, '''SELECT count(*) AS grouped_keys_including_nulls,
        count(*) FILTER (WHERE date IS NOT NULL AND premise_code IS NOT NULL AND item_code IS NOT NULL) AS nonnull_keys,
        count(*) FILTER (WHERE raw_n>1) AS repeated_keys,
        coalesce(sum(raw_n) FILTER (WHERE raw_n>1),0)::BIGINT AS rows_in_repeated_keys,
        coalesce(sum(raw_n-exact_groups_n),0)::BIGINT AS exact_duplicate_extra_rows_all_raw,
        count(*) FILTER (WHERE distinct_nonnull_prices>1) AS conflicting_keys,
        coalesce(sum(raw_n) FILTER (WHERE distinct_nonnull_prices>1),0)::BIGINT AS rows_in_conflicting_keys,
        coalesce(sum(raw_n-1) FILTER (WHERE distinct_nonnull_prices>1),0)::BIGINT AS extra_rows_in_conflicting_keys
        FROM grain''')
    results['conflict_examples'] = query(con, '''WITH examples AS (SELECT date,premise_code,item_code,raw_n,distinct_nonnull_prices
        FROM grain WHERE distinct_nonnull_prices>1 ORDER BY raw_n DESC,date,premise_code,item_code LIMIT 10)
        SELECT e.*, g.price, g.n AS copies FROM examples e JOIN exact_groups g ON e.date IS NOT DISTINCT FROM g.date
        AND e.premise_code IS NOT DISTINCT FROM g.premise_code AND e.item_code IS NOT DISTINCT FROM g.item_code
        ORDER BY e.raw_n DESC,e.date,e.premise_code,e.item_code,g.price LIMIT 100''')
    results['lookup_match'] = {}
    for key, status, n in [('item_code','item_status','item_lookup_n'), ('premise_code','premise_status','premise_lookup_n')]:
        results['lookup_match'][key] = {
            'physical_join_coverage': one(con, f'''SELECT sum(raw_n)::BIGINT AS raw_rows,
                coalesce(sum(raw_n) FILTER (WHERE {key} IS NOT NULL AND {n} IS NULL),0)::BIGINT AS unmatched_nonnull_rows,
                count(DISTINCT {key}) FILTER (WHERE {n} IS NULL) AS unmatched_distinct_nonnull_codes,
                coalesce(sum(raw_n) FILTER (WHERE {key} IS NULL),0)::BIGINT AS null_code_rows,
                coalesce(sum(raw_n) FILTER (WHERE {n} IS NOT NULL),0)::BIGINT AS physically_matched_rows FROM assessed'''),
            'eligibility_by_status': query(con, f'''SELECT {status} AS status, sum(raw_n)::BIGINT AS raw_rows,
                count(DISTINCT {key}) AS distinct_nonnull_codes FROM assessed GROUP BY {status} ORDER BY raw_rows DESC,status'''),
            'unmatched_examples': query(con, f'''SELECT {key} AS code, sum(raw_n)::BIGINT AS raw_rows FROM assessed
                WHERE {key} IS NOT NULL AND {n} IS NULL GROUP BY {key} ORDER BY raw_rows DESC,code LIMIT 20'''),
        }
        coverage = results['lookup_match'][key]['physical_join_coverage']
        require(coverage['raw_rows'] == coverage['unmatched_nonnull_rows']+coverage['null_code_rows']+coverage['physically_matched_rows'], 'Physical match reconciliation failed')
        coverage['unmatched_nonnull_row_pct_of_all_raw'] = 100*coverage['unmatched_nonnull_rows']/coverage['raw_rows'] if coverage['raw_rows'] else None
    results['disposition_by_reason'] = query(con, '''SELECT disposition, count(*) AS n_keys, sum(raw_n)::BIGINT AS source_rows FROM classified GROUP BY disposition ORDER BY source_rows DESC,disposition''')
    results['reconciliation'] = reconciliation(con, month)
    results['coverage'] = {
        'raw': one(con, '''SELECT count(*) AS n_rows, count(DISTINCT date) AS observed_days,
            count(DISTINCT item_code) AS distinct_nonnull_item_codes, count(DISTINCT premise_code) AS distinct_nonnull_premise_codes FROM raw_prices'''),
        'valid': one(con, '''SELECT count(*) AS n_rows, count(DISTINCT date) AS observed_days,
            count(DISTINCT item_code) AS distinct_items, count(DISTINCT premise_code) AS distinct_premises,
            count(DISTINCT state) AS distinct_states, count(DISTINCT (state,district)) AS distinct_markets,
            count(DISTINCT premise_type) AS distinct_premise_types, count(DISTINCT item_category) AS distinct_nonnull_categories FROM valid_prices'''),
        'raw_unique_geography_lookup_only': one(con, '''SELECT coalesce(sum(raw_n),0)::BIGINT AS raw_rows, count(DISTINCT trim(state)) AS distinct_states,
            count(DISTINCT (trim(state),trim(district))) AS distinct_markets, count(DISTINCT trim(premise_type)) AS distinct_premise_types
            FROM assessed WHERE premise_status='eligible_lookup' ''')}
    daily_raw = {r['date']:r for r in query(con, '''SELECT date,count(*) AS raw_rows,count(DISTINCT item_code) AS raw_item_codes,
        count(DISTINCT premise_code) AS raw_premise_codes FROM raw_prices WHERE date IS NOT NULL GROUP BY date''')}
    daily_valid = {r['date']:r for r in query(con, '''SELECT date,count(*) AS valid_rows,count(DISTINCT item_code) AS valid_items,
        count(DISTINCT premise_code) AS valid_premises FROM valid_prices GROUP BY date''')}
    year, mon = map(int, month.split('-'))
    dates = [date(year,mon,i) for i in range(1,calendar.monthrange(year,mon)[1]+1)]
    results['daily_coverage'] = []
    for d in dates:
        row = {'date': d, 'raw_rows':0, 'raw_item_codes':0,'raw_premise_codes':0, 'valid_rows':0,'valid_items':0,'valid_premises':0}
        row.update(daily_raw.get(d,{})); row.update(daily_valid.get(d,{}))
        results['daily_coverage'].append(row)
    results['missing_calendar_dates'] = [d for d in dates if d not in daily_raw]
    results['dates_outside_partition'] = [d for d in sorted(daily_raw) if d not in dates]
    results['market_coverage'] = query(con, '''SELECT state,district, count(*) AS valid_rows, count(DISTINCT premise_code) AS premises,
        count(DISTINCT item_code) AS items,count(DISTINCT date) AS observed_days FROM valid_prices GROUP BY state,district ORDER BY valid_rows DESC,state,district''')
    results['premise_type_coverage'] = query(con, '''SELECT premise_type,count(*) AS valid_rows,count(DISTINCT premise_code) AS premises,
        count(DISTINCT item_code) AS items FROM valid_prices GROUP BY premise_type ORDER BY valid_rows DESC,premise_type''')
    results['frequency_distributions'] = {}
    for label, subquery in [
        ('days_per_outlet_item','SELECT count(*) AS n FROM valid_prices GROUP BY premise_code,item_code'),
        ('items_per_outlet','SELECT count(DISTINCT item_code) AS n FROM valid_prices GROUP BY premise_code'),
        ('outlets_per_item','SELECT count(DISTINCT premise_code) AS n FROM valid_prices GROUP BY item_code'),
    ]:
        results['frequency_distributions'][label] = one(con, f'''SELECT count(*) AS groups, min(n) AS minimum,
            quantile_cont(n,[0.25,0.5,0.75,0.9]) AS q25_q50_q75_q90, max(n) AS maximum FROM ({subquery})''')
    results['candidate_metadata_review'] = {
        'most_common_units': query(con, '''SELECT unit,count(*) AS lookup_rows FROM raw_items GROUP BY unit ORDER BY lookup_rows DESC,unit LIMIT 25'''),
        'same_normalized_item_name_multiple_codes': query(con, '''SELECT lower(trim(item)) AS normalized_name,
            count(DISTINCT item_code) AS codes, count(DISTINCT unit) AS distinct_units FROM raw_items
            WHERE item IS NOT NULL AND trim(item)<>'' GROUP BY lower(trim(item)) HAVING count(DISTINCT item_code)>1
            ORDER BY codes DESC,normalized_name LIMIT 25'''),
        'same_normalized_premise_name_multiple_codes': query(con, '''SELECT lower(trim(premise)) AS normalized_name,
            count(DISTINCT premise_code) AS codes,count(DISTINCT state) AS states FROM raw_premises
            WHERE premise IS NOT NULL AND trim(premise)<>'' GROUP BY lower(trim(premise)) HAVING count(DISTINCT premise_code)>1
            ORDER BY codes DESC,normalized_name LIMIT 25'''),
        'observed_premise_name_examples': query(con, '''SELECT premise_code,premise,premise_type,state,district,count(*) AS valid_rows
            FROM valid_prices GROUP BY premise_code,premise,premise_type,state,district ORDER BY valid_rows DESC,premise_code LIMIT 30'''),
    }
    return results


def self_test():
    # Hand-labelled synthetic fixture. Not actual government data.
    with duckdb.connect() as con:
        con.execute('CREATE TABLE raw_prices(date DATE,premise_code BIGINT,item_code BIGINT,price DOUBLE)')
        con.execute('CREATE TABLE raw_items(item_code BIGINT,item VARCHAR,unit VARCHAR,item_group VARCHAR,item_category VARCHAR)')
        con.execute('CREATE TABLE raw_premises(premise_code BIGINT,premise VARCHAR,address VARCHAR,premise_type VARCHAR,state VARCHAR,district VARCHAR)')
        con.execute("INSERT INTO raw_items VALUES (1,'Chicken','1kg','Fresh','Meat'),(2,'A','1kg','Fresh','Meat'),(2,'B','1kg','Fresh','Meat'),(-1,NULL,NULL,NULL,NULL),(3,'Milk','','Dairy','Milk')")
        con.execute("INSERT INTO raw_premises VALUES (1,'Outlet A','A','Supermarket','State','District'),(2,'Outlet B','B','Supermarket','State','District'),(3,'Outlet C','C','Supermarket','State','District'),(-1,'Unknown Premise',NULL,NULL,NULL,NULL),(4,'Outlet D','D','Supermarket','State',NULL)")
        con.execute("""INSERT INTO raw_prices VALUES
            ('2026-10-10',1,1,10),('2026-10-10',1,1,10),
            ('2026-10-10',2,1,11),('2026-10-10',2,1,12),
            ('2026-10-10',3,1,9),('2026-10-10',3,1,NULL),
            ('2026-10-10',1,2,10),('2026-10-10',1,99,10),
            ('2026-10-10',-1,1,10),('2026-10-10',4,1,10),
            ('2026-10-10',1,3,10),('2026-10-11',1,1,11),
            ('2026-10-11',99,1,11),('2026-10-11',2,-1,11),
            ('2026-10-11',NULL,1,11),('2026-10-11',2,1,0),
            ('2026-10-11',3,1,CAST('NaN' AS DOUBLE)),
            (NULL,1,1,10),('2026-09-30',1,1,10)""")
        build_quality_tables(con,'2026-10')
        rec = reconciliation(con, '2026-10')
        require((rec['source_rows'],rec['retained_keys'],rec['duplicates_removed'],rec['quarantined_rows'])==(19,2,1,16),'Hand-labelled fixture reconciliation mismatch')
        actual = con.execute('SELECT date,premise_code,item_code,price FROM valid_prices ORDER BY date').fetchall()
        require(actual == [(date(2026,10,10),1,1,10.0),(date(2026,10,11),1,1,11.0)],'Fixture retained values mismatch')
        stats = profile(con,'2026-10')
        require(stats['grain']['conflicting_keys']==1 and stats['grain']['exact_duplicate_extra_rows_all_raw']==1, 'Fixture grain counts mismatch')
        require(stats['lookup_match']['item_code']['physical_join_coverage']['unmatched_nonnull_rows']==1, 'Fixture unmatched item count mismatch')
        require(stats['lookup_match']['premise_code']['physical_join_coverage']['unmatched_nonnull_rows']==1, 'Fixture unmatched premise count mismatch')
        require(stats['raw_items']['duplicate_keys']['n_keys']==1, 'Fixture duplicate lookup count mismatch')
    return {'passed': True, 'fixture_rows': 19, 'expected_retained': 2, 'expected_duplicates_removed': 1, 'expected_quarantined': 16,
            'checks': ['hand-labelled dispositions and retained prices','grain conflict and exact duplicate counts','unmatched codes','duplicate lookup keys','independent raw-join reconciliation','join cardinality']}


def clean_json(value):
    if isinstance(value, dict): return {k:clean_json(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)): return [clean_json(v) for v in value]
    if isinstance(value,float) and not math.isfinite(value): return str(value)
    if isinstance(value,(date,datetime)): return value.isoformat()
    return value


def main():
    started=time.perf_counter()
    print('Running hand-labelled synthetic fixture...',flush=True)
    tests=self_test()
    print('  PASS',flush=True)
    manifest_path=OUT/'source_manifest.json'
    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    month=manifest['month']
    require(datetime.strptime(month,'%Y-%m').strftime('%Y-%m')==month,'Invalid manifest month')
    with duckdb.connect() as con:
        con.execute("SET threads=2")
        con.execute("SET memory_limit='1GB'")
        print('Verifying source hashes, schemas, counts...',flush=True)
        sources=verify_and_load(con,manifest)
        print('Profiling observation grain and lookups...',flush=True)
        build_quality_tables(con,month)
        print('Measuring quality and coverage; reconciling records...',flush=True)
        results=profile(con,month)
    report={'phase':'1.2 quality and initial coverage (not full feasibility gate)', 'month':month,
            'generated_at_utc':datetime.now(timezone.utc).isoformat(), 'source_manifest_sha256':sha256_file(manifest_path),
            'script_sha256':sha256_file(Path(__file__)), 'python_version':sys.version, 'duckdb_version':duckdb.__version__,
            'elapsed_seconds_including_fixture_and_verification':round(time.perf_counter()-started,3),
            'runtime_settings':{'threads':2,'memory_limit':'1GB (DuckDB setting, not measured peak memory)'},
            'method_notes':[
                'Hypothesised grain: date, premise_code, item_code. Raw exact duplicates count all four columns; conflict means more than one distinct non-null price (includes nonfinite values). Raw duplicate and conflict metrics can overlap.',
                'Official lookup snapshots show -1 unknown codes; other nonpositive codes are conservatively ineligible pending review. Physical match rates use all raw rows, separately from eligibility.',
                'Dispositions are mutually exclusive by precedence: invalid date, invalid code, invalid price anywhere in key, conflicting prices, item lookup ineligible, premise lookup ineligible, retained. Remove exact duplicates only within retained keys; all other raw rows in quarantined keys count as quarantined.',
                'Item eligibility requires unique lookup, item description and unit; premise eligibility requires unique lookup, premise name, premise type, state and district. Address and category metadata are profiled but not mandatory at this stage. Metadata matching does not prove product equivalence or historical correctness.',
                'Geography uses state and district jointly. Trim outer whitespace only; no chain identity inferred. Repeated names are review candidates, not confirmed chains.',
                'No final analytical threshold, pricing recommendation, commercial impact or peer-comparison eligibility established. Single month snapshot only.',
            ], 'sources':sources,'synthetic_checks':tests,'results':results}
    OUT.mkdir(parents=True,exist_ok=True)
    target=OUT/'data_quality_profile.json'
    temporary=target.with_suffix('.json.part')
    temporary.write_text(json.dumps(clean_json(report),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    os.replace(temporary,target)
    rec=results['reconciliation']
    print(f"Source rows: {rec['source_rows']:,} | Retained: {rec['retained_keys']:,} | Duplicates removed: {rec['duplicates_removed']:,} | Quarantined: {rec['quarantined_rows']:,}")
    print(f"Missing calendar dates: {len(results['missing_calendar_dates'])}")
    print('PASS: source and independent count reconciliation; lookup join cardinality.')
    print(f'Profile saved: {target.relative_to(ROOT)}')
    print('Next: review profile before matched-market feasibility testing.')


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(f'PROFILE FAILED: {type(exc).__name__}: {exc}',file=sys.stderr)
        print('No new completed profile published. Send the error; do not use any previous profile as a fresh result.',file=sys.stderr)
        raise
