"""Cross-check topic counts, storage identities and recorded robot descriptions."""
from collections import Counter
import hashlib
from pathlib import Path
import json
from zipfile import ZipFile
from io import BytesIO
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from src.core.survey_metrics import time_stats, gnss, header_ns


STERN = '/gnss_heck/nav_sat_fix'


def stamp(ns):
    if ns is not None:
        return pd.Timestamp(ns, unit='ns', tz='UTC').isoformat()


def catalog_counts(meta):
    counts, types = Counter(), {}
    for item in meta['topics_with_message_count']:
        name = item['topic_metadata']['name']
        kind = item['topic_metadata']['type']
        if types.setdefault(name, kind) != kind:
            raise ValueError(f'Inconsistent topic type {name}')
        n = item['message_count']
        if not isinstance(n, int) or n < 0:
            raise ValueError(f'Bad topic count {name}')
        counts[name] += n
    return dict(counts), types


def read_config(work, name, key, meta):
    path = work/(name+'.json')
    if not path.exists():
        return {}, {}, [], []
    cfg = json.loads(path.read_bytes())
    if cfg['bag']['directory'] != key or cfg.get('override') is not None:
        raise ValueError(f'Wrong bag or user override in {path}')
    sizes = {Path(s['path']).name: s['size'] for s in cfg['bag']['source_signature']
             if s['path'].endswith(('.mcap', '.db3'))}
    if set(sizes) != set(meta['relative_file_paths']):
        raise ValueError(f'Conflicting file lists in {path}')
    models = []
    for event in cfg['configuration_events']:
        if event['kind'] != 'urdf':
            continue
        xml = event['urdf']
        digest = hashlib.sha256(xml.encode()).hexdigest()
        if event['sha256'] != digest:
            raise ValueError('URDF hash differs')
        msg, robot, links, joints, root = None, None, None, None, None
        try:
            if '<!DOCTYPE' in xml.upper():
                raise ValueError('DOCTYPE')
            tree = ET.fromstring(xml)
            robot = tree.attrib.get('name')
            ls, js = tree.findall('link'), tree.findall('joint')
            links, joints = len(ls), len(js)
            root = ', '.join(sorted({n.get('name','') for n in ls} -
                                    {c.attrib['link'] for c in tree.findall('joint/child')}))
        except (ET.ParseError, ValueError) as error:
            msg = str(error)
        ref = event['reference']
        models.append(dict(split=ref['split'], topic=ref['topic'], time=stamp(event['timestamp_ns']),
                           sha=digest, model=robot, links=links, joints=joints, root=root,
                           xml='Fehler' if msg else 'lesbar', error=msg or event.get('error')))
    frames = []
    for topic in cfg['pointcloud_topics']:
        for obs in topic['frame_observations']:
            states = sorted({r['status'] for r in obs['resolution']})
            codes = sorted({r['code'] for r in obs['resolution'] if r.get('code')})
            frames.append([topic['topic'], obs['frame_id'], obs['messages_in_window'],
                           ', '.join(states), ', '.join(codes)])
    return cfg, sizes, models, frames


def read_index(path, key, meta):
    """Validate identities before reducing the received per-topic indices."""
    topics = {}
    files = {f: dict(rows=0, topics=0) for f in meta['relative_file_paths']}
    stern = None
    if not path.exists():
        return {}, {}, None
    with ZipFile(path) as archive:
        for member in archive.namelist():
            if not member.endswith('.parquet'):
                continue
            table = pq.ParquetFile(BytesIO(archive.read(member)))
            columns = ('directory', 'topic', 'split', 'timestamp_ns', 'header_stamp_ns', 'header_timestamp_ns')
            df = table.read(columns=[c for c in columns if c in table.schema_arrow.names]).to_pandas(
                types_mapper=lambda t: pd.Int64Dtype() if str(t)=='int64' else None)
            if df.empty:
                continue
            if (df.directory.isna().any() or not (df.directory == key).all() or df.topic.isna().any()
                    or df.split.isna().any() or df.timestamp_ns.isna().any()):
                raise ValueError(f'Unresolved index identity {member}')
            if df.topic.nunique() != 1 or df.topic.iloc[0] in topics:
                raise ValueError(f'Unexpected index partition {member}')
            topic = df.topic.iloc[0]
            a, b = [pd.Timestamp(t).value for t in meta['time_range']]
            if not df.timestamp_ns.between(a,b).all():
                raise ValueError(f'Out-of-window index {member}')
            item = time_stats(df.timestamp_ns)
            for column in ('header_stamp_ns','header_timestamp_ns'):
                if column in df:
                    item['header'] = time_stats(df[column].where(df[column] > 0))
            topics[topic] = item
            if topic == STERN:
                stern = df[['timestamp_ns','split']].copy()
            for f, sub in df.groupby('split', sort=False):
                row = files[f]
                row['rows'] += len(sub)
                row['topics'] += 1
                lo, hi = int(sub.timestamp_ns.min()), int(sub.timestamp_ns.max())
                row['first'] = min(row.get('first', lo), lo)
                row['last'] = max(row.get('last', hi), hi)
    return topics, files, stern


def load_stern(work, name, key, meta, expected, index, archive):
    if not expected:
        return {}, [], 'kein Heck-Fix im Katalog'
    p = work/(name+'.parquet')
    origin = 'Studio'
    if p.exists():
        df = pd.read_parquet(p)
    elif archive and (archive/p.name).exists():
        p = archive/p.name
        manifest = json.loads((archive/'manifest.json').read_bytes().decode('utf-8-sig'))[name]
        if (manifest['topic'] != STERN or manifest['sha256'] != hashlib.sha256(p.read_bytes()).hexdigest()
                or manifest['range_utc'] != meta['time_range']):
            raise ValueError(f'Wrong archive identity {name}')
        df = pd.read_parquet(p)
        origin = 'Archiv'
    elif (work/(name+'.fix.zip')).exists():
        with ZipFile(work/(name+'.fix.zip')) as z:
            parts = [f for f in z.namelist() if 'gnss_heck' in f and 'nav_sat_fix' in f and f.endswith('.parquet')]
            if len(parts) != 1:
                return {}, [], 'GNSS-Datei prüfen'
            df = pd.read_parquet(BytesIO(z.read(parts[0])))
        origin = 'API'
    else:
        return {}, [], 'Rohdaten offen'
    a, b = [pd.Timestamp(t).value for t in meta['time_range']]
    if len(df) != expected or not df.bag_timestamp_ns.between(a,b).all():
        return {}, [], 'Umfang prüfen'
    splits = None
    if index is not None and np.array_equal(index.timestamp_ns.to_numpy(dtype=np.int64),
                                             df.bag_timestamp_ns.to_numpy()):
        splits = index.split.to_numpy()
        origin += ' + Index'
    elif index is not None:
        return {}, [], 'Index abweichend'
    elif len(meta['relative_file_paths']) > 1:
        # Never connect unidentified files. Preserve time counts from an exact, matched export.
        return dict(n=len(df), rec=time_stats(df.bag_timestamp_ns), hdr=time_stats(header_ns(df))), [], 'Split offen'
    stats, trace = gnss(df, splits)
    stats['frame'] = ', '.join(sorted(set(df['header.frame_id'].dropna()))) if 'header.frame_id' in df else None
    stats['by_file'] = {}
    if splits is None:
        splits = np.repeat(meta['relative_file_paths'][0], len(df))
    for f in pd.unique(splits):
        part = df.loc[splits == f]
        if len(part) == len(df):
            detail = stats
        else:
            detail, _ = gnss(part)
        stats['by_file'][f] = [detail['n'], detail['valid'], detail['hdr']['repeats'],
                               detail.get('sample_m'), detail['gaps']]
    return stats, trace, origin
