"""Time diagnostics for an individual bag/topic. Keep the two clocks separate."""
import numpy as np
import pandas as pd
from pyproj import Transformer


def time_stats(times):
    """Excess occurrences include non-adjacent repeats. Deltas never straddle nulls."""
    series = pd.Series(times, copy=False)
    if not pd.api.types.is_integer_dtype(series.dtype):
        raise ValueError('Expected integer nanoseconds')
    ok = series.notna().to_numpy()
    a = series.to_numpy(dtype=np.int64, na_value=0)
    dt = np.diff(a)[ok[1:] & ok[:-1]]
    pos = dt[dt > 0]
    unique = pd.Index(a[ok]).nunique()
    stats = dict(stamps=int(ok.sum()), repeats=int(ok.sum()-unique), equal=int((dt == 0).sum()),
                 backwards=int((dt < 0).sum()), nulls=int((~ok).sum()))
    if dt.size:
        stats['min_delta_ns'] = int(dt.min())
    if ok.any():
        stats.update(first=int(a[ok].min()), last=int(a[ok].max()))
    if pos.size:
        median = np.median(pos)
        stats.update(median_ms=median/1e6, p99_ms=np.percentile(pos, 99)/1e6,
                     longest_s=pos.max()/1e9, pauses=int((pos > max(5*median, 1e9)).sum()))
    return stats


def header_ns(df):
    sec, ns = (df['header.stamp.' + field] for field in ('sec', 'nanosec'))
    for col in (sec, ns):
        if not pd.api.types.is_integer_dtype(col):
            raise ValueError('Header fields must be integers')
    good = sec.between(0, 2147483647) & ns.between(0, 999999999) & ((sec != 0) | (ns != 0))
    return (sec.astype('Int64') * 10**9 + ns.astype('Int64')).where(good)


def gnss(df, split=None):
    """Return one stern trace, validity counts and two-clock, same-pair speed diagnostics."""
    recorded = df.bag_timestamp_ns
    header = header_ns(df)
    rec, hdr = time_stats(recorded), time_stats(header)
    if rec['nulls'] or rec['backwards']:
        raise ValueError('Recorded time is missing or out of sequence')
    lon, lat = df.longitude.to_numpy(float), df.latitude.to_numpy(float)
    valid = ((df['status.status'].to_numpy(float) >= 0) & (np.abs(lat) <= 90) &
             (np.abs(lon) <= 180) & ((lon != 0) | (lat != 0)))
    t = recorded.to_numpy(dtype=np.int64)
    h = header.to_numpy(dtype=np.int64, na_value=0)
    rdt, hdt = np.diff(t), np.diff(h)
    consecutive = valid[:-1] & valid[1:]
    if split is not None:
        consecutive &= split[1:] == split[:-1]
    hd = (h[:-1] > 0) & (h[1:] > 0)
    common = consecutive & hd & (hdt > 0) & (rdt > 0)
    x, y = Transformer.from_crs(4326, 32633, always_xy=True).transform(lon, lat)
    d = np.hypot(np.diff(x), np.diff(y))
    if not np.isfinite(d[consecutive]).all():
        raise ValueError('Non-finite step in UTM projection')
    # Treat a gap or a split as a break. No interpolation or speed gate.
    run = consecutive & (rdt > 0) & (rdt <= 10**9)
    starts = np.flatnonzero(valid & ~np.r_[False, run])
    ends = np.flatnonzero(valid & ~np.r_[run, False])
    trace = []
    for i, j in zip(starts, ends):
        # One first sample per occupied UTC second, retaining both endpoints.
        keep = np.r_[i, np.flatnonzero(np.diff(t[i:j+1] // 10**9)) + i + 1, j]
        keep = np.unique(keep)
        trace.append((x[keep], y[keep]))
    route = dict(n=len(t), valid=int(valid.sum()), invalid=int((~valid).sum()), runs=len(starts),
                 gaps=int((rdt > 10**9).sum()), common=int(common.sum()),
                 repeated_valid=int((consecutive & hd & (hdt == 0)).sum()),
                 different=int((consecutive & hd & (hdt == 0) & (d > 0)).sum()),
                 rec=rec, hdr=hdr)
    if valid.any():
        first, last = starts[0], ends[-1]
        route.update(start_lat=lat[first], start_lon=lon[first], end_lat=lat[last], end_lon=lon[last],
                     south=lat[valid].min(), west=lon[valid].min(), north=lat[valid].max(),
                     east=lon[valid].max(), extent=np.hypot(np.ptp(x[valid]), np.ptp(y[valid])))
    if run.any():
        route.update(seconds=rdt[run].sum()/1e9, raw_m=d[run].sum(),
                     sample_m=sum(np.hypot(np.diff(a), np.diff(b)).sum() for a, b in trace))
    if common.any():
        vr = d[common]/(rdt[common]/1e9)
        vh = d[common]/(hdt[common]/1e9)
        for tag, velocity in [('rec', vr), ('hdr', vh)]:
            route[tag].update(speed10=int((velocity >= 10).sum()), speed100=int((velocity >= 100).sum()),
                              vmax=velocity.max(), v99=np.percentile(velocity, 99))
        route.update(both=int(((vr >= 10) & (vh >= 10)).sum()))
        # Keep the original row numbers and the two exact observations behind each maximum.
        peaks = []
        for source, speed in [('Bag', vr), ('Header', vh)]:
            k = int(np.argmax(speed))
            i = int(np.flatnonzero(common)[k])
            peaks.append([source, i+1, i+2, d[i], int(rdt[i]), int(hdt[i]), vr[k], vh[k],
                          *['ns '+str(int(ts)) for ts in (t[i],t[i+1],h[i],h[i+1])]])
        route['peaks'] = peaks
    return route, trace
