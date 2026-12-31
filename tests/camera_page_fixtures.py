"""In-memory API 1.0 ZIP fixtures, not a published example dataset."""
import io
import json
import zipfile

import cv2
import numpy as np
import pandas as pd

STAMP = 1788947553698727040


def selection(topics=('/custom/camera',), mode='stream', **changes):
    request = dict(bag_directory='/bags/run', topics=list(topics), mode=mode,
                start_utc=pd.Timestamp(STAMP, unit='ns', tz='UTC').isoformat(),
                end_utc=pd.Timestamp(STAMP+100, unit='ns', tz='UTC').isoformat(),
                max_frames=128, max_bytes=16777216)
    request.update(changes)
    return request


def ref(topic='/custom/camera', stamp=STAMP, split='run_0.mcap', ordinal=0, mid=None):
    return dict(directory='/bags/run', topic=topic, split=split, timestamp_ns=stamp,
                timestamp_ordinal=ordinal, message_id=mid,
                storage_id='sqlite3' if split.endswith('.db3') else 'mcap')


def manifest_and_files(request, refs=(), *, complete=True, cursor=None, missing=(), splits=None):
    frames, files = [], {}
    for i, reference in enumerate(refs):
        wire = dict(reference, timestamp_ns=str(reference['timestamp_ns']),
                    message_id=None if reference['message_id'] is None else str(reference['message_id']))
        pixels = np.full((2, 3, 3), reference['timestamp_ordinal'], dtype=np.uint8)
        ok, data = cv2.imencode('.png', pixels)
        assert ok
        name = f'frames/{i+1:016d}.png'
        files[name] = data.tobytes()
        frames.append(dict(file=name, topic=reference['topic'], ros_type='sensor_msgs/msg/CompressedImage',
            recording_timestamp_ns=str(reference['timestamp_ns']), reference=wire, bytes=len(files[name]),
            metadata=dict(format='png', media_type='image/png', compressed_format='rgb8; png compressed bgr8',
                encoding=None, width=3, height=2, step=None, is_bigendian=None, frame_id='camera_optical',
                header_timestamp_ns=str(reference['timestamp_ns']-1))))
    manifest = dict(schema_version='1.0', mode=request['mode'], page_complete=True, complete=complete,
        next_cursor=cursor, source=dict(bag_directory=request['bag_directory'], signature='a'*64,
            signature_algorithm='stat-v1', splits=[dict(file=split, size=1024, mtime_ns=str(STAMP))
            for split in (splits or ['run_0.mcap'])]),
        selection={key: request[key] for key in ('topics', 'start_utc', 'end_utc')},
        limits={key: request[key] for key in ('max_frames', 'max_bytes')}, topics_without_frames=list(missing),
        returned_frames=len(frames), payload_bytes=sum(map(len, files.values())), frames=frames)
    if request.get('source_rate') is not None:
        manifest['selection'].update(source_rate=request['source_rate'],
            sampling_origin_utc=request.get('sampling_origin_utc',request['start_utc']))
    return manifest, files


def zip_page(manifest, files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_STORED) as archive:
        archive.writestr('manifest.json', json.dumps(manifest))
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def page(request, refs=(), **kwargs):
    from src.core.camera_pages import parse_camera_page
    return parse_camera_page(zip_page(*manifest_and_files(request, refs, **kwargs)), request)
