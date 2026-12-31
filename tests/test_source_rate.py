"""Sampling contract: fixed window origin, API capability checks, sparse rates."""
import json
from contextlib import contextmanager
from unittest.mock import Mock
import pandas as pd
import pytest

from camera_page_fixtures import selection, ref, page, manifest_and_files, zip_page, STAMP
from src.core.camera_context import camera_request, camera_options
from src.core.camera_pages import parse_camera_page, CameraPageSequence
from src.core.camera_stream import CameraFrameReader
from src.core.pipeline_result import OperationError
from src.core.rosbag_backend_client import RosbagBackendClient

RATE = dict(count=2,unit='min')


def test_request_replaces_speed_with_rate_and_keeps_fixed_origin():
    cfg=dict(camera=dict(topics=['/custom/camera'],mode='stream',source_rate=RATE,playback_rate=16),
        paths=dict(rosbag_dir='/bags/run'),time_window=dict(start_utc=selection()['start_utc'],stop_utc=selection()['end_utc']))
    request=camera_request(cfg)
    assert request['source_rate']==RATE and request['sampling_origin_utc']==request['start_utc']
    assert 'playback_rate' not in request and 'playback_rate' not in camera_options(cfg)


def test_reader_keeps_original_sampling_grid_over_several_windows():
    q=selection(source_rate=RATE)
    q['end_utc']=pd.Timestamp(STAMP+40_000_000_000,unit='ns',tz='UTC').isoformat()
    calls=[]
    def get(request):
        calls.append(request)
        rows=[ref()] if len(calls)==1 else []
        return page(request,rows,missing=[] if rows else request['topics'])
    @contextmanager
    def factory():
        yield Mock(get_camera_page=get)
    reader=CameraFrameReader(factory,q,window_seconds=19)
    reader.start()
    try:
        while True:
            kind,value,_=reader.events.get(timeout=2)
            if kind=='error':
                raise value
            if kind=='done':
                break
    finally:
        reader.close()
    assert len(calls)==3
    assert all(r['source_rate']==RATE and r['sampling_origin_utc']==q['start_utc'] for r in calls)


def test_camera_refuses_unconfirmed_rate_and_duplicate_bins_across_pages():
    q=selection(source_rate=RATE)
    manifest,files=manifest_and_files(q,[ref()])
    manifest['selection'].pop('source_rate')
    with pytest.raises(OperationError,match='source rate'):
        parse_camera_page(zip_page(manifest,files),q)
    sequence=CameraPageSequence()
    first=page(q,[ref()],complete=False,cursor='next')
    sequence.commit(first,sequence.check(first))
    with pytest.raises(OperationError,match='sampled interval'):
        sequence.check(page(dict(q,cursor='next'),[ref(stamp=STAMP+1)]))


def test_index_refuses_old_api_or_wrong_sampling_acknowledgment():
    start=pd.Timestamp(STAMP,unit='ns',tz='UTC').isoformat()
    frame=pd.DataFrame(dict(timestamp_ns=[STAMP],topic=['/lidar/a'],directory=['/bags/run']))
    with pytest.raises(OperationError,match='update API'):
        RosbagBackendClient._check_source_rate(frame,RATE,start)
    frame.attrs.update(rosbag_source_rate=json.dumps(RATE),rosbag_sampling_origin_ns=str(STAMP))
    RosbagBackendClient._check_source_rate(frame,RATE,start)
    duplicate=pd.concat([frame,frame],ignore_index=True)
    duplicate.attrs=frame.attrs
    with pytest.raises(OperationError,match='sampled interval'):
        RosbagBackendClient._check_source_rate(duplicate,RATE,start)


@pytest.mark.parametrize('rate', [dict(count=3, unit='min'), None])
@pytest.mark.parametrize('overlay', [False, True])
def test_lidar_rate_reaches_index_request_and_empty_remains_unfiltered(tmp_path, monkeypatch, rate, overlay):
    cfg = dict(backend=dict(base_url='http://offline.invalid'),
               paths=dict(cache_dir=str(tmp_path / 'cache'), rosbag_dir='/bags/run'),
               lidar=dict(point_topics=['/lidar/a'], source_rate=rate), camera=dict(lidar_overlay=overlay))
    start = pd.Timestamp(STAMP, unit='ns', tz='UTC').isoformat()
    stop = pd.Timestamp(STAMP + 60_000_000_000, unit='ns', tz='UTC').isoformat()
    frame = pd.DataFrame(dict(directory=['/bags/run'], split=['part.mcap'], topic=['/lidar/a'],
                              timestamp_ns=[STAMP], timestamp_ordinal=[0], message_id=[None]))
    if rate is not None:
        frame.attrs.update(rosbag_source_rate=json.dumps(rate), rosbag_sampling_origin_ns=str(STAMP))
    calls = []
    def receive(endpoint, *, params, timeout):
        calls.append((endpoint, params))
        yield 'lidar__a__index.parquet', frame
    with RosbagBackendClient(cfg) as client:
        monkeypatch.setattr(client, '_iter_parquet_frames', receive)
        result = client.get_lidar_timestamps(start, stop)
    assert len(result) == 1 and calls[0][0] == '/topic_index'
    params = calls[0][1]
    assert params.get('include_header_stamp') == ('true' if overlay else None)
    if rate is not None:
        assert params['source_rate_count'] == 3 and params['source_rate_unit'] == 'min'
    else:
        assert 'source_rate_count' not in params and 'source_rate_unit' not in params
