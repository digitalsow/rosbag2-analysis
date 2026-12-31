"""Headless adapter for the shared pipeline; no ROS, Tk or Open3D imports.

The caller supplies a private working directory and an already constrained config.
Results are immutable files with a manifest, not pickled objects sent to browsers.
"""
from hashlib import sha256
from pathlib import Path
from queue import Empty
from types import SimpleNamespace
import json
import math
import mimetypes
import os
import gzip
from io import TextIOWrapper


class _BoundedBinaryWriter:
    def __init__(self, stream, remaining, code):
        self.stream, self.remaining, self.code = stream, remaining, code

    def write(self, data):
        size = len(data)
        if size > self.remaining:
            from src.core.pipeline_result import OperationError
            raise OperationError(self.code, 'Disk budget reached during table export; reduce the time window or source rate')
        self.remaining -= size
        return self.stream.write(data)

    def flush(self):
        return self.stream.flush()

    def tell(self):
        return self.stream.tell()


def json_value(value):
    import numpy as np
    if isinstance(value, dict):
        return {str(k): str(v) if k in ('timestamp_ns', 'message_id') and v is not None else json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    if isinstance(value, np.ndarray):
        return json_value(value.tolist())
    if isinstance(value, np.generic):
        return json_value(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, int) and abs(value) > 2**53-1:
        return str(value)
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return value


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(json_value(value), ensure_ascii=False, allow_nan=False), encoding='utf-8')
    for attempt in range(8):
        try:
            os.replace(temporary, path)
            break
        except PermissionError:
            if os.name != 'nt' or attempt == 7:
                raise
            from time import sleep
            sleep(.01 * (attempt+1))


class WebExporter:
    def __init__(self, output, *, max_frames=1000, max_points=2000000, max_bytes=1073741824, work_dir=None):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.max_frames, self.max_points, self.max_bytes = max_frames, max_points, max_bytes
        self.work_dir = Path(work_dir) if work_dir is not None else self.output
        self.budget_code = 'storage_limit' if work_dir is not None else 'result_limit'
        # Leave space for the final report, manifest and host state updates.
        self.reserve = min(8 * 1024 * 1024, max_bytes // 10)
        self.table_stats = dict(compression='gzip', files_written=0, rows_written=0, bytes_written=0)

    def budget(self):
        from src.core.pipeline_result import OperationError
        files = [p for p in self.output.rglob('*') if p.is_file()]
        if len(files) > 8192:
            raise OperationError('result_limit', 'Artifact count limit exceeded; select a smaller interval/source rate')
        used = 0
        for path in self.work_dir.rglob('*'):
            try:
                if path.is_file() and not path.is_symlink():
                    used += path.stat().st_size
            except FileNotFoundError:
                continue
        remaining = self.max_bytes - self.reserve - used
        if remaining < 0:
            raise OperationError(self.budget_code, 'Disk budget includes results, cache and intermediate data; reduce the time window or source rate')
        return remaining

    def camera(self, cfg, client, extracted):
        import cv2
        from src.core.camera_context import camera_options
        from src.core.camera_stream import CameraFrameReader
        from src.core.pipeline_result import OperationError, StepValue
        options = camera_options(cfg)
        selection = extracted.image_timestamps
        reader = CameraFrameReader(client.camera_reader, selection,
            window_seconds=options['window_seconds'], prefetch_pages=options['prefetch_pages'],
            overlay_options=options if options['lidar_overlay'] else None,
            detection_options=options['detection'],
            pointcloud_timestamps=getattr(extracted, 'pointcloud_timestamps', None))
        records, summary, truncated = [], {}, False
        index_options = {}
        if options['source_rate'] and options['mode'] == 'stream' and not options['overlay_matches_only']:
            from src.core.camera_pages import validate_request
            origin, _ = validate_request(selection)
            index_options['sampling'] = dict(origin_ns=str(origin), **options['source_rate'])
        folder = self.output / 'camera'
        folder.mkdir(exist_ok=True)
        reader.start()
        try:
            while True:
                try:
                    kind, value, pixels = reader.events.get(timeout=.2)
                except Empty:
                    continue
                if kind == 'error':
                    raise value
                if kind == 'done':
                    summary = value
                    break
                if kind != 'frame':
                    continue
                if len(records) >= self.max_frames:
                    truncated = True
                    break
                filename = f'camera/{len(records):06d}.png'
                encoded = (pixels if pixels.ndim == 2 else cv2.cvtColor(pixels, cv2.COLOR_RGBA2BGRA if pixels.shape[2] == 4 else cv2.COLOR_RGB2BGR))
                if not cv2.imwrite(str(self.output / filename), encoded):
                    raise OperationError('write_error', 'Could not save camera frame')
                records.append(dict(reference=json_value(value), file=filename))
                # Avoid rewriting a growing index for every single frame on long surveys.
                if len(records) <= 8 or len(records) % 8 == 0:
                    atomic_json(folder / 'index.json', dict(frames=records, complete=False, **index_options))
                self.budget()
        finally:
            reader.close()
        summary = {**summary, 'frames_written': len(records)}
        if truncated:
            exported_topics = {item['reference']['topic'] for item in records}
            summary.update(truncated=True, stop_reason='frame_limit', frame_limit=self.max_frames,
                           topics_without_exported_frames=[topic for topic in selection['topics'] if topic not in exported_topics])
        atomic_json(folder / 'index.json', dict(frames=records, complete=not truncated, quality=summary, **index_options))
        return StepValue(quality=summary, partial=truncated or bool(summary.get('topics_without_frames')))

    def cloud(self, client, extracted, cfg=None):
        import numpy as np
        from src.core.api_formats import pointcloud_reference
        from src.core.lidar_context import transform_for_frame
        from src.core.pipeline_result import OperationError, StepValue
        index = extracted.pointcloud_timestamps
        configuration = client.lidar_configuration_for_index(index)
        geographic=dict(status='unavailable',reason='Für Kartenbezug eine Auswertung mit GNSS/KISS-Georeferenzierung neu erstellen.')
        if cfg and hasattr(client,'get_cloud_georeference'):
            targets={r['target_frame'] for t in configuration['pointcloud_topics'] for f in t['frame_observations']
                     for r in f['resolution'] if r.get('status')=='resolved'}
            if len(targets)==1:
                try:geographic=client.get_cloud_georeference(cfg,index.timestamp_ns.tolist()[:self.max_frames],targets.pop())
                except Exception as error:
                    from src.core.rosbag_backend_client import RosbagApiError
                    if not isinstance(error,(RosbagApiError,OperationError)):raise
                    geographic=dict(status='unavailable',reason='Georeferenzierung nicht verfügbar; API aktualisieren und KISS-/GNSS-Quellen prüfen.')
        map_context,placements=None,{}
        if geographic.get('status')=='estimated':
            from pyproj import Transformer
            to_mercator=Transformer.from_crs(geographic['epsg'],'EPSG:3857',always_xy=True)
            to_wgs=Transformer.from_crs(geographic['epsg'],'EPSG:4326',always_xy=True)
            placements={int(f['timestamp_ns']):f for f in geographic['frames'] if f.get('status')=='estimated'}
            if placements:
                origin=np.asarray(next(iter(placements.values()))['matrix'],dtype=float)[:3,3]
                lon,lat=to_wgs.transform(origin[0],origin[1]);mx,my=to_mercator.transform(origin[0],origin[1])
                map_context=dict(status='estimated',origin_mercator=[mx,my],ground_scale=float(np.cos(np.radians(lat))),
                    origin_height=float(origin[2]),epsg=geographic['epsg'],method=geographic['method'],
                    rms_m=geographic['rms_m'],note=geographic['note'],navsat_topic=geographic['navsat_topic'],
                    trajectory_topic=geographic['trajectory_topic'])
                for key in ('quality_label','source_topics','lever_arm_applied','roll_pitch_observed','configuration_revision'):
                    if key in geographic:map_context[key]=geographic[key]
                token=(cfg or {}).get('map',{}).get('mapbox_token')
                if isinstance(token,str) and token.startswith('pk.'):
                    from urllib.parse import quote
                    map_context['mapbox_template']='https://api.mapbox.com/styles/v1/mapbox/streets-v12/tiles/256/{z}/{x}/{y}?access_token='+quote(token,safe='')
            else:
                geographic=dict(status='unavailable',reason='Keine zeitlich passende geografische Pose für die ausgewählten Punktwolken.')
        map_info=map_context or {k:v for k,v in geographic.items() if k in ('status','reason')}
        records, total, target, rejected = [], 0, None, 0
        folder = self.output / 'cloud'
        folder.mkdir(exist_ok=True)
        references = (pointcloud_reference(dict(zip(index.columns, row))) for row in index.itertuples(index=False, name=None))
        stream = client.iter_pointcloud_frames(references)
        try:
            for ref, points, meta in stream:
                if ref['directory'] != configuration['bag']['directory']:
                    raise OperationError('missing_identity', 'Cloud and configuration belong to different bags')
                if len(records) >= self.max_frames:
                    raise OperationError('result_limit', 'Cloud frame limit exceeded; reduce source rate or interval')
                input_count = len(points)
                points = points[np.isfinite(points).all(axis=1)]
                rejected += input_count-len(points)
                if len(points):
                    matrix, frame = transform_for_frame(configuration, ref['topic'], meta.get('frame_id'), ref['timestamp_ns'])
                    if target is not None and target != frame:
                        raise OperationError('target_frame_required', 'Sensors resolve to different frames')
                    target = frame
                    points = points @ matrix[:3, :3].T + matrix[:3, 3]
                total += len(points)
                if total > self.max_points:
                    raise OperationError('result_limit', 'Point limit exceeded; reduce source rate or interval')
                # Small independent chunks, raw XYZ float32 little endian. No lossy timestamp cast.
                chunks = []
                map_chunks=[]
                placement=placements.get(int(ref['timestamp_ns']))
                geographic_points=None
                if map_context and placement:
                    matrix=np.asarray(placement['matrix'],dtype=float)
                    if matrix.shape!=(4,4) or not np.isfinite(matrix).all():
                        raise OperationError('invalid_response','Invalid geographic transform')
                    world=points@matrix[:3,:3].T+matrix[:3,3]
                    gx,gy=to_mercator.transform(world[:,0],world[:,1])
                    geographic_points=np.column_stack(((gx-map_context['origin_mercator'][0])*map_context['ground_scale'],
                        (gy-map_context['origin_mercator'][1])*map_context['ground_scale'],world[:,2]-map_context['origin_height']))
                for first in range(0, len(points), 100000):
                    filename = f'cloud/{len(records):06d}-{first//100000:04d}.xyz'
                    np.asarray(points[first:first+100000], dtype='<f4').tofile(self.output / filename)
                    chunks.append(filename)
                    if geographic_points is not None:
                        filename=f'cloud/map-{len(records):06d}-{first//100000:04d}.xyz'
                        np.asarray(geographic_points[first:first+100000],dtype='<f4').tofile(self.output/filename)
                        map_chunks.append(filename)
                records.append(dict(reference=json_value(ref), frame_id=meta.get('frame_id'), target_frame=target,
                                    points=len(points), input_points=input_count, rejected_points=input_count-len(points), chunks=chunks,
                                    map_chunks=map_chunks,geographic_status='estimated' if placement else 'unavailable'))
                atomic_json(folder / 'index.json', dict(frames=records, complete=False,map=map_info))
                self.budget()
        finally:
            stream.close()
        topics = index.attrs.get('selected_point_topics', [])
        missing = [t for t in topics if not any(r['reference']['topic'] == t for r in records)]
        quality = dict(frames_read=len(records), points=total, rejected_points=rejected, topics_without_frames=missing, target_frame=target)
        atomic_json(folder / 'index.json', dict(frames=records, complete=True, quality=quality,map=map_info))
        return StepValue(quality=quality, partial=bool(missing or rejected))

    def plots(self, cfg, client, extracted, vectors, topics):
        name = next(k for k, v in cfg['plots'].items() if v)
        if name == 'show_camera_viewer':
            return self.camera(cfg, client, extracted)
        if name == 'show_lidar_viewer':
            return self.cloud(client, extracted, cfg)
        import matplotlib
        matplotlib.use('Agg', force=True)
        import matplotlib.pyplot as plt
        from plotly.basedatatypes import BaseFigure
        from unittest.mock import patch
        if getattr(client, 'recording_profile', None) and client.recording_profile['plot_adapter'] == 'model_ship':
            from addons.local_model_ship.plotting import run_plots
        else:
            from src.core.run_plots import run_plots
        folder = self.output / 'plots'
        folder.mkdir(exist_ok=True)
        seen = set()
        def capture(*args, **kwargs):
            for number in plt.get_fignums():
                figure = plt.figure(number)
                filename = folder / f'{name}-{number}.png'
                figure.savefig(filename, dpi=140, bbox_inches='tight')
                seen.add(number)
        def html(figure, *args, **kwargs):
            from src.core.map_html import export_html
            export_html(figure, folder / f'{name}.html')
        try:
            with patch.object(plt, 'show', capture), patch.object(BaseFigure, 'show', html):
                result = run_plots(cfg, client, extracted, vectors, topics)
                capture()
            if not seen and not (folder / f'{name}.html').exists():
                from src.core.pipeline_result import OperationError
                raise OperationError('render_unavailable', 'Selected renderer produced no headless figure')
            self.budget()
            return result
        finally:
            plt.close('all')

    def tables(self, value, prefix='data'):
        import pandas as pd
        if isinstance(value, pd.DataFrame):
            folder = self.output / 'tables'
            folder.mkdir(exist_ok=True)
            # CSV retains integer nanoseconds, and permits independently downloaded segments.
            for first in range(0, len(value), 5000):
                remaining = self.budget()
                target = folder / f'{prefix}-{first//5000:05d}.csv.gz'
                temporary = target.with_suffix('.gz.tmp')
                try:
                    with temporary.open('wb') as stream:
                        bounded = _BoundedBinaryWriter(stream, remaining, self.budget_code)
                        with gzip.GzipFile(filename='', mode='wb', fileobj=bounded, compresslevel=6, mtime=0) as compressed:
                            with TextIOWrapper(compressed, encoding='utf-8', newline='') as writer:
                                value.iloc[first:first+5000].to_csv(writer, index=False)
                    os.replace(temporary, target)
                    self.table_stats['files_written'] += 1
                    self.table_stats['rows_written'] += len(value.iloc[first:first+5000])
                    self.table_stats['bytes_written'] += target.stat().st_size
                    self.budget()
                finally:
                    temporary.unlink(missing_ok=True)
        elif isinstance(value, (SimpleNamespace, dict)):
            for key, child in (vars(value) if isinstance(value, SimpleNamespace) else value).items():
                safe = ''.join(c if c.isalnum() or c in '-_' else '_' for c in str(key))[:80]
                self.tables(child, prefix + '-' + safe)


def run_web_analysis(cfg, output, *, limits=None, event=None, client=None, work_dir=None):
    from src.core.pipeline import run_pipeline
    from src.core.pipeline_result import step_listener, execute_step, StepValue
    from src.core.web_progress import WebProgress
    output = Path(output)
    exporter = WebExporter(output, work_dir=work_dir, **(limits or {}))
    progress = WebProgress(cfg, event)
    with step_listener(progress):
        # Studio places a fresh template in the job output. Never extend a
        # standalone workbook or an operator-provided path outside that job.
        excel = cfg.get('paths', {}).get('excel_path')
        private_workbook = bool(excel and Path(excel).resolve() == output.resolve() / 'results.xlsx')
        result = run_pipeline(cfg, client=client, plot_runner=exporter.plots, private_workbook=private_workbook)
        def export_tables():
            exporter.budget()
            exporter.tables(result.extracted_data)
            exporter.tables(result.vectors, 'calculated')
            exporter.budget()
            return StepValue(quality={'table_export': dict(exporter.table_stats)})
        from src.core.pipeline_result import OperationCancelled
        try:
            execute_step(result, 'web.export', export_tables)
        except (KeyboardInterrupt, OperationCancelled):
            # The step records cancellation; publish only completed atomic files.
            result.cancelled = True
    progress(dict(step='web.finalize', status='running'))
    images = Path(cfg['paths']['cache_dir']).parent / 'images'
    if images.is_dir() and images.resolve() != (output / 'images').resolve():
        import shutil
        shutil.move(str(images), str(output / 'images'))
    # Paths are useful in the private report; the HTTP layer only exposes manifest IDs.
    atomic_json(output / 'result.json', result.to_dict())
    artifacts = []
    for path in sorted(output.rglob('*')):
        if path.is_symlink() or not path.is_file() or path.name.endswith('.tmp') or path.name == 'manifest.json':
            continue
        relative = path.relative_to(output).as_posix()
        digest = sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024*1024), b''):
                digest.update(chunk)
        artifacts.append(dict(id=sha256(relative.encode()).hexdigest()[:24], path=relative,
            size=path.stat().st_size, sha256=digest.hexdigest(), media_type=mimetypes.guess_type(path.name)[0] or 'application/octet-stream'))
    manifest = dict(schema='vrx_analysis_manifest_v1', status=result.status,
        client_version=result.to_dict()['client_version'], artifacts=artifacts)
    if any(step.code == 'storage_limit' for step in result.steps):
        manifest['failure_code'] = 'storage_limit'
    atomic_json(output / 'manifest.json', manifest)
    progress(dict(step='web.finalize', status='succeeded'))
    return result
