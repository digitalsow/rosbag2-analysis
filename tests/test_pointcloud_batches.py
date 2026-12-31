"""Exercise real Requests consumption and the ZIP/raw-layout client contract."""
from copy import deepcopy
import io
import json
from unittest.mock import Mock
import zipfile

import numpy as np
import pytest

from lidar_fixtures import reference, STAMP
from src.core.pointcloud_batches import parse_batch, wire
from src.core.rosbag_backend_client import RosbagBackendClient
from src.core.pipeline_result import OperationError
from test_rosbag_backend_client import response, zip_bytes


def payload(refs, mutate=lambda manifest: None):
    frames, files = [], {}
    for n, ref in enumerate(refs):
        name = f'frames/{n:06d}.bin'
        files[name] = np.array([[n, 2, 3]], dtype='>f4').tobytes() + bytes(4)
        meta = dict(frame_id='sensor', header_timestamp_ns=str(STAMP-1), height=1, width=1,
            point_step=12, row_step=16, is_dense=True, is_bigendian=True, empty=False,
            fields=[dict(name=k, offset=i*4, datatype=7, count=1) for i,k in enumerate('xyz')])
        frames.append(dict(file=name, reference=dict(wire(ref), directory=ref['directory']),
                           ros_type='sensor_msgs/msg/PointCloud2', metadata=meta, bytes=16))
    manifest = dict(schema_version='1.0', complete=True, bag_directory=refs[0]['directory'],
                    source_signature='a'*64, frames=frames)
    mutate(manifest)
    files['manifest.json'] = json.dumps(manifest).encode()
    return zip_bytes(files)


def test_batch_http_uses_exact_references_and_closes_response(tmp_path):
    refs = [reference('/lidar/cloud', STAMP), reference('/lidar/other', STAMP)]
    # Fixture helper uses MCAP by default: give SQLite references IDs explicitly.
    refs[0].update(split='run_0.db3', message_id=2**53+1)
    with RosbagBackendClient(dict(backend=dict(base_url='http://offline.invalid'), paths=dict(cache_dir=str(tmp_path)))) as client:
        reply = response(payload(refs), headers={'Content-Type': 'application/zip'})
        client.session.request = Mock(return_value=reply)
        batch = client.get_pointcloud_batch(refs)
        sent = client.session.request.call_args.kwargs['json']
        assert sent['items'][0]['message_id'] == str(2**53+1)
        assert sent['items'][0]['timestamp_ns'] == str(STAMP)
        assert client.session.request.call_args.args[:2] == ('POST', 'http://offline.invalid/pointcloud_frames')
        assert reply.close.called
        xyz, meta = batch.decode(refs[0])
        np.testing.assert_array_equal(xyz, [[0, 2, 3]])
        assert meta['reference']['timestamp_ns'] == STAMP
        assert meta['reference']['message_id'] == 2**53+1


@pytest.mark.parametrize('mutate', [
    lambda m: m.update(complete=False),
    lambda m: m.update(schema_version='2.0'),
    lambda m: m['frames'][0]['reference'].update(timestamp_ns=str(STAMP+1)),
    lambda m: m['frames'][0].update(bytes=99),
    lambda m: m['frames'][0].update(file='../cloud.bin'),
    lambda m: m['frames'][0]['metadata'].update(is_bigendian='false'),
])
def test_manifest_mismatch_fails(mutate):
    refs = [reference('/lidar/cloud', STAMP)]
    with pytest.raises(OperationError):
        parse_batch(payload(refs, mutate), refs, 1<<20)


def test_byte_limit_source_change_and_corrupt_zip_fail():
    refs = [reference('/lidar/cloud', STAMP)]
    data = payload(refs)
    for bad, limit, signature in [(data, 100, None), (data, 1<<20, 'b'*64), (data[:-20], 1<<20, None)]:
        with pytest.raises(OperationError):
            parse_batch(bad, refs, limit, signature)


def test_oversized_http_response_is_closed(tmp_path):
    refs = [reference('/lidar/cloud', STAMP)]
    with RosbagBackendClient(dict(backend=dict(base_url='http://offline.invalid'), paths=dict(cache_dir=str(tmp_path)))) as client:
        reply = response(b'x'*4097, headers={'Content-Type':'application/zip'})
        client.session.request = Mock(return_value=reply)
        with pytest.raises(OperationError, match='exceeds max_bytes'):
            client.get_pointcloud_batch(refs, max_bytes=4096)
        assert reply.close.called
