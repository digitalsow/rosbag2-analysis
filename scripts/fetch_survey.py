"""Read the project API sequentially. Keep raw material in a private, ignored work directory."""
import argparse
import json
import time
from pathlib import Path
from pandas import Timestamp
from urllib.parse import urlparse
import zipfile

import requests

from src.core.recording_profiles import load_profiles, resolve_profile


def select(catalog, year):
    profiles = load_profiles()
    result = {}
    for key, meta in catalog[0].items():
        start = Timestamp(meta['time_range'][0])
        if start.tz_convert('UTC').year != year:
            continue
        profile = resolve_profile(meta, bag=key, profiles=profiles)
        if profile.get('id') == 'boris_kluge':
            name = Path(key).name
            if not name or name in result or name in ('.', '..'):
                raise ValueError(f'Non-unique bag name {name!r}')
            result[name] = (key, meta)
    return dict(sorted(result.items(), key=lambda item: item[1][1]['time_range'][0]))


def get(url, path, params, out):
    if out.exists():
        return
    for attempt in range(4):
        r = requests.get(url.rstrip('/')+'/'+path, params=params, timeout=(15, 3600),
                         stream=True, allow_redirects=False)
        with r:
            if r.status_code == 429:
                time.sleep(20 * (attempt + 1))
                continue
            if r.status_code != 200:
                raise ValueError(f'HTTP {r.status_code}')
            tmp = out.with_suffix(out.suffix+'.part')
            with tmp.open('wb') as f:
                for block in r.iter_content(2**19):
                    f.write(block)
            if out.suffix == '.json':
                json.loads(tmp.read_bytes())
            elif not zipfile.is_zipfile(tmp):
                raise ValueError('Invalid ZIP')
            tmp.replace(out)
            return
    raise ValueError('API busy')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('url')
    parser.add_argument('--year', default=2026, type=int)
    parser.add_argument('--part', choices=['config', 'index', 'fix'], required=True)
    parser.add_argument('--bag', action='append', help='Limit to these exact catalog names')
    args = parser.parse_args()
    base = args.work
    base.mkdir(exist_ok=True, parents=True)
    if urlparse(args.url).scheme not in ('http', 'https') or urlparse(args.url).username:
        parser.error('Expected HTTP(S) endpoint without credentials')
    catalog = base/'metadata.json'
    get(args.url, 'metadata', {}, catalog)
    bags = select(json.loads(catalog.read_bytes()), args.year)
    if args.bag:
        missing = set(args.bag).difference(bags)
        if missing:
            parser.error('Unknown profile or bag: ' + ', '.join(sorted(missing)))
        bags = {name: bags[name] for name in args.bag}
    failures = 0
    for name, (key, meta) in sorted(bags.items(), key=lambda pair: pair[1][1]['message_count']):
        t0 = time.time()
        params = dict(bag_directory=key)
        if args.part == 'config':
            path = 'sensor_configuration'
            out = base/(name+'.json')
        else:
            path = 'topic_index' if args.part == 'index' else 'download_topic_data'
            topics = [t['topic_metadata']['name'] for t in meta['topics_with_message_count']
                      if t['message_count'] > 0]
            if args.part == 'fix':
                topics = [t for t in topics if t == '/gnss_heck/nav_sat_fix']
            else:
                params['include_header_stamp'] = 'true'
            if not topics:
                continue
            params.update(start_date=meta['time_range'][0], end_date=meta['time_range'][1], topics=','.join(topics))
            out = base/(name+'.'+args.part+'.zip')
        if out.exists():
            continue
        try:
            get(args.url, path, params, out)
            print(name, out.stat().st_size, round(time.time()-t0, 1), flush=True)
        except (ValueError, requests.RequestException) as exc:
            failures += 1
            print(name, type(exc).__name__, str(exc) if isinstance(exc, ValueError) else '', flush=True)
    if failures:
        raise SystemExit(f'{failures} requests failed. Saved successful results are reusable.')


if __name__ == '__main__':
    main()
