"""Regression tests for the bag-level survey, independent of recorded data."""
from zipfile import ZipFile
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from scripts.fetch_survey import select
from src.core.survey_inputs import STERN, read_config, read_index, catalog_counts
from src.core.survey_metrics import time_stats, gnss


def fixes():
    return pd.DataFrame({'bag_timestamp_ns': 1_800_000_000_000_000_000 + np.arange(6)*20_000_000,
                         'header.stamp.sec': [1]*6,
                         'header.stamp.nanosec': [0,20_000_000,20_000_000,60_000_000,80_000_000,100_000_000],
                         'longitude': [13.31,13.310001,13.310001,13.32,13.33,13.330001],
                         'latitude': [52.5]*6, 'status.status':[1,1,1,-1,1,1]})


def metadata():
    return dict(time_range=['2026-03-13T10:00:00.000000001Z','2026-03-13T10:00:01.000000002Z'],
                storage_identifier='mcap',relative_file_paths=['a.mcap','b.mcap'],
                topics_with_message_count=[dict(message_count=3,topic_metadata=dict(name=STERN,type='sensor_msgs/msg/NavSatFix'))])


def test_precision_and_non_adjacent_duplicates():
    t = 1_800_000_000_000_000_000
    s=time_stats(pd.Series([t,t+1,t,t,None,t],dtype='Int64'))
    assert (s['repeats'], s['equal'], s['backwards'], s['nulls'])==(3,1,1,1)
    assert s['median_ms']==1e-6
    with pytest.raises(ValueError):
        time_stats([float(t)])


def test_same_pairs_and_fix_breaks():
    s,traces=gnss(fixes())
    assert len(traces)==2 and s['invalid']==1 and s['common']==2
    assert s['repeated_valid']==1 and s['different']==0
    assert s['raw_m']<1 and s['sample_m']==pytest.approx(s['raw_m'])
    assert s['rec']['vmax']==pytest.approx(s['hdr']['vmax'])


def test_missing_header_and_file_boundary():
    df=fixes()
    df.loc[0,'header.stamp.sec']=0
    df.loc[2,'longitude']+=.01
    s,_=gnss(df,np.array(['a','a','a','a','a','b']))
    assert s['hdr']['nulls']==1 and s['different']==1 and s['common']==0
    assert 'speed10' not in s['rec']


def test_invalid_fix_is_not_a_zero_route():
    df=fixes()
    df['status.status']=-1
    s,traces=gnss(df)
    assert 'raw_m' not in s and not traces and s['valid']==0


def test_gap_and_unordered_time():
    df=fixes()
    df.loc[1:,'bag_timestamp_ns']+=2_000_000_000
    s,_=gnss(df)
    assert s['gaps']==1 and s['runs']==3
    with pytest.raises(ValueError):
        gnss(df.iloc[::-1])


def test_profile_uses_type_year_and_positive_count():
    meta=metadata()
    wrong=metadata()
    wrong['topics_with_message_count'][0]['message_count']=0
    old=metadata()
    old['time_range'][0]='2025-12-31T23:59:59Z'
    assert list(select([{'/data/other_bags':meta,'/data/old':old,'/data/rosbag_2026':wrong}],2026))==['other_bags']
    assert catalog_counts(wrong)[0][STERN]==0
    with pytest.raises(ValueError):
        select([{'/a/bag':meta,'/b/bag':meta}],2026)


def test_index_checks_directory_and_keeps_split_identity(tmp_path):
    meta=metadata()
    zip_path=tmp_path/'i.zip'
    t=pd.Timestamp(meta['time_range'][0]).value
    df=pd.DataFrame(dict(topic=[STERN]*3,directory=['/a']*3,split=['a.mcap','b.mcap','b.mcap'],
                         timestamp_ns=[t,t,t+1]))
    with ZipFile(zip_path,'w') as archive:
        archive.writestr('index.parquet',df.to_parquet(index=False))
    topics,files,stern=read_index(zip_path,'/a',meta)
    assert topics[STERN]['repeats']==1 and files['b.mcap']['rows']==2
    assert stern.split.tolist()==['a.mcap','b.mcap','b.mcap']
    with pytest.raises(ValueError):
        read_index(zip_path,'/wrong',meta)


def test_bad_xml_remains_in_evidence(tmp_path):
    xml='<robot><!-- -- --></robot>'
    cfg=dict(bag=dict(directory='/a',source_signature=[dict(path=k,size=42) for k in ['a.mcap','b.mcap']]),
             configuration_events=[dict(kind='urdf',urdf=xml,sha256=hashlib.sha256(xml.encode()).hexdigest(),
                                        timestamp_ns=1,reference=dict(topic='/robot_description',split='a.mcap'))],
             pointcloud_topics=[])
    (tmp_path/'a.json').write_text(json.dumps(cfg))
    models=read_config(tmp_path,'a','/a',metadata())[2]
    assert models[0]['xml']=='Fehler' and models[0]['links'] is None


def test_split_positions_cannot_be_bridged(tmp_path):
    from src.core.survey_inputs import load_stern
    df = fixes()
    df['status.status'] = 1
    df.to_parquet(tmp_path/'bag.parquet')
    meta = metadata()
    meta['time_range'] = [pd.Timestamp(int(t),tz='UTC').isoformat() for t in df.bag_timestamp_ns.iloc[[0,-1]]]
    index = pd.DataFrame(dict(timestamp_ns=df.bag_timestamp_ns, split=['a.mcap']*3+['b.mcap']*3))
    result, traces, _ = load_stern(tmp_path,'bag','/bag',meta,6,index,None)
    assert len(traces)==2 and result['common']==3
    assert sum(r[0] for r in result['by_file'].values())==6
    assert sum(r[3] for r in result['by_file'].values())==pytest.approx(result['sample_m'])
    index.loc[0,'timestamp_ns']+=1
    assert not load_stern(tmp_path,'bag','/bag',meta,6,index,None)[0]
    assert 'sample_m' not in load_stern(tmp_path,'bag','/bag',meta,6,None,None)[0]


def test_empty_clock_stays_unknown():
    stats=time_stats(pd.Series([None,None],dtype='Int64'))
    assert stats['stamps']==0 and 'median_ms' not in stats
