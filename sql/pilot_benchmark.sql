-- Input: pilot_prices, scenario_mapping. All target rows survive, even unmapped.
CREATE TEMP TABLE targets AS
SELECT s.scenario, p.*, m.banner_id AS target_banner
FROM pilot_prices p
CROSS JOIN (SELECT DISTINCT scenario FROM scenario_mapping) s
LEFT JOIN scenario_mapping m ON m.scenario=s.scenario AND m.premise_code=p.premise_code;

CREATE TEMP TABLE peer_evidence AS
SELECT t.scenario,t.date,t.state,t.district,t.premise_type,t.item_code,
       t.premise_code AS target_premise_code,t.target_banner,
       p.premise_code AS peer_premise_code,p.target_banner AS peer_banner,p.price AS peer_price
FROM targets t JOIN targets p
  ON t.scenario=p.scenario AND t.date=p.date AND t.state=p.state
 AND t.district=p.district AND t.premise_type=p.premise_type AND t.item_code=p.item_code
 AND t.premise_code<>p.premise_code AND t.target_banner<>p.target_banner;

-- Each external banner receives equal weight regardless of outlet count.
CREATE TEMP TABLE banner_evidence AS
SELECT scenario,date,state,district,premise_type,item_code,target_premise_code,target_banner,peer_banner,
       count(*) AS n_outlets,median(peer_price) AS banner_median
FROM peer_evidence GROUP BY ALL;

CREATE TEMP TABLE daily_benchmark AS
WITH agg AS (
 SELECT scenario,date,item_code,target_premise_code AS premise_code,
        count(*) AS n_external_banners,sum(n_outlets)::BIGINT AS n_external_outlets,
        median(banner_median) AS candidate_benchmark,
        min(banner_median) AS min_banner_median,max(banner_median) AS max_banner_median
 FROM banner_evidence GROUP BY ALL
), base AS (
 SELECT t.*, coalesce(a.n_external_banners,0) AS n_external_banners,
        coalesce(a.n_external_outlets,0) AS n_external_outlets,
        CASE WHEN t.target_banner IS NULL THEN 'unmapped_target'
             WHEN coalesce(a.n_external_banners,0)<3 THEN 'insufficient_external_banners'
             ELSE 'eligible' END AS evidence_status,
        CASE WHEN a.n_external_banners>=3 THEN a.candidate_benchmark END AS benchmark_price,
        CASE WHEN a.n_external_banners>=3 THEN a.min_banner_median END AS min_banner_median,
        CASE WHEN a.n_external_banners>=3 THEN a.max_banner_median END AS max_banner_median
 FROM targets t LEFT JOIN agg a USING(scenario,date,item_code,premise_code)
)
SELECT *, price-benchmark_price AS gap_rm,
       100.0*(price-benchmark_price)/benchmark_price AS gap_pct
FROM base;
