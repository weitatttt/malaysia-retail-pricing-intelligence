"""Discovery-only source acquisition; no pricing methodology or transformations."""
import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://storage.data.gov.my/pricecatcher/'


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def fetch_and_inspect(con, name, required, month, raw_dir):
    url = BASE + name
    print(f'Downloading {url}', flush=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(suffix='.part', dir=raw_dir)
    temp = Path(tmp_name)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, 'wb') as dest:
            with urlopen(Request(url, headers={'User-Agent': 'PriceCatcher-Portfolio/0.1'}), timeout=90) as response:
                headers = dict(response.headers.items())
                expected = response.headers.get('Content-Length')
                status = response.status
                final_url = response.geturl()
                if status != 200:
                    raise ValueError(f'Expected HTTP 200, received {status}')
                while chunk := response.read(1024 * 1024):
                    dest.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
        if expected is not None and size != int(expected):
            raise ValueError(f'Incomplete download: {size} of {expected} bytes')
        # DuckDB inspects Parquet regardless of filename extension.
        description = con.execute('DESCRIBE SELECT * FROM read_parquet(?)', [str(temp)]).fetchall()
        schema = {row[0]: row[1] for row in description}
        missing = required - schema.keys()
        if missing:
            raise ValueError(f'Missing expected columns: {sorted(missing)}')
        rows = con.execute('SELECT count(*) FROM read_parquet(?)', [str(temp)]).fetchone()[0]
        if rows == 0:
            raise ValueError('Empty source file')
        date_range = None
        if month:
            lo, hi, outside = con.execute('''SELECT min(CAST(date AS DATE)), max(CAST(date AS DATE)),
                count(*) FILTER (WHERE strftime(CAST(date AS DATE), '%Y-%m') <> ?)
                FROM read_parquet(?)''', [month, str(temp)]).fetchone()
            if outside or lo is None or hi is None:
                raise ValueError(f'Unexpected or absent observation dates: {lo} to {hi}, outside={outside}')
            date_range = [str(lo), str(hi)]
        sha = digest.hexdigest()
        snapshot = raw_dir / sha / name
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        if snapshot.exists():
            existing = hashlib.sha256()
            with snapshot.open('rb') as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b''):
                    existing.update(chunk)
            if existing.hexdigest() != sha:
                raise ValueError(f'Existing snapshot corrupted: {snapshot}')
        else:
            os.replace(temp, snapshot)
        result = {'source_url': url, 'final_url': final_url, 'fetched_at_utc': utc_now(),
                  'http_status': status, 'http_headers': headers, 'bytes': size, 'sha256': sha,
                  'relative_path': snapshot.relative_to(ROOT).as_posix(), 'rows': rows,
                  'schema': schema, 'observed_date_range': date_range}
        print(f'  OK: {rows:,} rows | {size:,} bytes | date range: {date_range}', flush=True)
        return result
    finally:
        temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--month', default='2026-10', help='Explicit source partition YYYY-MM')
    args = parser.parse_args()
    try:
        month = datetime.strptime(args.month, '%Y-%m').strftime('%Y-%m')
        if month != args.month:
            raise ValueError('Month must be YYYY-MM')
        import duckdb
        inputs = [
            (f'pricecatcher_{month}.parquet', {'date', 'premise_code', 'item_code', 'price'}, month),
            ('lookup_item.parquet', {'item_code', 'item', 'unit'}, None),
            ('lookup_premise.parquet', {'premise_code', 'premise', 'premise_type', 'state', 'district'}, None),
        ]
        with duckdb.connect() as con:
            results = [fetch_and_inspect(con, name, required, partition, ROOT / 'data' / 'raw')
                       for name, required, partition in inputs]
        out = ROOT / 'outputs' / 'discovery' / 'source_manifest.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        manifest = {'month': month, 'created_at_utc': utc_now(), 'python_version': sys.version,
                    'duckdb_version': duckdb.__version__, 'sources': results}
        temporary_manifest = out.with_suffix('.json.part')
        temporary_manifest.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        os.replace(temporary_manifest, out)
        print(f'Acquisition complete: {out.relative_to(ROOT)}')
        print('Discovery NOT complete: detailed quality and feasibility profiling remains pending.')
        return 0
    except Exception as exc:
        print(f'ACQUISITION FAILED: {type(exc).__name__}: {exc}', file=sys.stderr)
        print('No new manifest published. Report this error; do not silently change months.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
