"""GNSS selection and explicit position thinning before cache/calculation/export."""
from src.core.pipeline_result import OperationError

POSITION_PLOTS = frozenset({'plot_route_map', 'plot_route_map_all_odom',
    'plot_nav_sat_fix_over_time', 'plot_gnss_velocity_over_time', 'plot_gnss_acceleration_over_time'})


def gnss_options(cfg):
    value = cfg.get('gnss', {})
    if not isinstance(value, dict) or set(value) - {'mode', 'sample_every'}:
        raise OperationError('invalid_config', 'gnss accepts mode and sample_every only')
    mode, every = value.get('mode', 'auto'), value.get('sample_every', 1)
    if not isinstance(mode, str) or mode not in {'auto', 'positions', 'full'}:
        raise OperationError('invalid_config', 'gnss.mode must be auto, positions or full')
    if type(every) is not int or every not in (1, 2, 5, 10):
        raise OperationError('invalid_config', 'gnss.sample_every must be 1, 2, 5 or 10')
    return dict(mode=mode, sample_every=every)


def thin_positions(root, options, *, position_only):
    """Keep exact source rows and retain invalid samples/gap boundaries.

    Thinning is client-side: topic selection reduces the HTTP fetch; this step
    reduces the subsequently cached/exported positions. Never interpolate time.
    """
    import numpy as np
    import pandas as pd
    from src.core.recording_time import recording_timestamps
    for sensor in ('gnss_heck', 'gnss_bug'):
        namespace = getattr(root, sensor, None)
        frame = getattr(namespace, 'nav_sat_fix', None)
        if not isinstance(frame, pd.DataFrame):
            continue
        count, every = len(frame), options['sample_every']
        keep = np.ones(count, dtype=bool)
        if every > 1 and count and {'latitude', 'longitude'} <= set(frame.columns):
            lat, lon = (pd.to_numeric(frame[key], errors='coerce').to_numpy(dtype=float, na_value=np.nan) for key in ('latitude', 'longitude'))
            stamps = recording_timestamps(frame)
            invalid = ~np.isfinite(lat) | ~np.isfinite(lon) | (np.abs(lat)>90) | (np.abs(lon)>180) | stamps.isna().to_numpy()
            status = next((name for name in ('status.status', 'status') if name in frame), None)
            if status is not None:
                invalid |= ~pd.to_numeric(frame[status], errors='coerce').ge(0).fillna(False).to_numpy(dtype=bool)
            # Retain bad times and their neighbours so thinning cannot hide an
            # invalid clock or join valid segments across a rejected fix.
            invalid |= stamps.diff().le(pd.Timedelta(0)).to_numpy()
            from src.core.gnss_motion import HEADER, header_ns
            if any(name in frame for name in HEADER):
                header, usable = header_ns(frame)
                invalid |= ~usable
                invalid[1:] |= np.diff(header) <= 0
            keep = invalid.copy()
            keep[::every] = True
            keep[0] = keep[-1] = True
            keep[1:] |= invalid[:-1]
            keep[:-1] |= invalid[1:]
        result = frame.iloc[np.flatnonzero(keep)].copy() if every > 1 else frame
        result.attrs['gnss_fetch'] = dict(mode=options['mode'], position_only=position_only,
            sample_every=every, rows_fetched=count, rows_kept=len(result), rows_omitted=count-len(result),
            sampling_stage='client_before_cache', preserves_invalid_samples=True)
        if 'position_input_rows' in frame.attrs:
            fetched = frame.attrs['position_input_rows']
            result.attrs['gnss_fetch'].update(rows_fetched=fetched, rows_rejected=fetched-count)
        if 'position_error' in frame.attrs:
            result.attrs['gnss_fetch']['position_error'] = frame.attrs['position_error']
        namespace.nav_sat_fix = result
    return root
