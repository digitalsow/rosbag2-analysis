"""Clock, uncertainty and reported velocity checks for the Boris Kluge survey."""
import numpy as np
import pandas as pd
from pyproj import Geod, Transformer

from src.core.survey_metrics import header_ns


GEOD = Geod(ellps="WGS84")
UTM = Transformer.from_crs(4326, 32633, always_xy=True)
TOLERANCES_MS = (0.25, 0.5, 1, 2, 5, 10)


def timestamps(index):
    time = index.timestamp_ns
    if (not pd.api.types.is_integer_dtype(time) or time.isna().any()
            or index.split.isna().any() or index.split.eq("").any()):
        raise ValueError("Missing split or integer timestamp")
    return time.to_numpy(np.int64)


def _nearest(a, b):
    """For sorted arrays, reject ties including repeated nearest timestamps."""
    k = b.searchsorted(a)
    left, right = np.maximum(0, k - 1), np.minimum(k, len(b) - 1)
    dl, dr = abs(a - b[left]), abs(a - b[right])
    j = np.where(dl < dr, left, right)
    unique = ~pd.Index(b).duplicated(keep=False)
    return np.where(((left == right) | (dl != dr)) & unique[j], j, -1)


def match_index(fix_index, channel_index):
    """Return original row numbers and signed lags in ns. Never match across files."""
    a, b = timestamps(fix_index), timestamps(channel_index)
    dest = np.full(len(a), -1, dtype=np.int64)
    for split, ii in fix_index.groupby("split", sort=False).indices.items():
        jj = np.flatnonzero(channel_index.split.to_numpy() == split)
        if not len(jj):
            continue
        x, y = a[ii], b[jj]
        if (np.diff(x) < 0).any() or (np.diff(y) < 0).any():
            raise ValueError("Unsorted channel within split")
        to_y, to_x = _nearest(x, y), _nearest(y, x)
        ok = (to_y >= 0) & (to_x[to_y] == np.arange(len(ii)))
        dest[ii[ok]] = jj[to_y[ok]]
    lag = np.full(len(a), np.nan)
    ok = dest >= 0
    lag[ok] = b[dest[ok]] - a[ok]
    return dest, lag


def _horizontal_scale(fix):
    """ENU covariance diagonal, treated as a reported scale, never ground truth."""
    scale = np.full(len(fix), np.nan)
    if not {"position_covariance", "position_covariance_type"} <= set(fix):
        return scale
    known = np.flatnonzero(fix.position_covariance_type.fillna(0).to_numpy() >= 2)
    for row in known:
        raw = fix.position_covariance.iat[row]
        if isinstance(raw, str):
            raw = raw.strip("[] ").replace(",", " ").split()
        if raw is None or np.isscalar(raw) or len(raw) != 9:
            continue
        east, north = float(raw[0]), float(raw[4])
        if east > 0 and north > 0 and np.isfinite(east + north):
            scale[row] = np.sqrt(east + north)
    return scale


def position_pairs(fix, index):
    """Use the survey projection for screening and geodesic EN for vector comparisons."""
    time = timestamps(index)
    if (not pd.api.types.is_integer_dtype(fix.bag_timestamp_ns)
            or not np.array_equal(time, fix.bag_timestamp_ns.to_numpy())):
        raise ValueError("Position timestamps differ from survey index")
    head = header_ns(fix).to_numpy(np.int64, na_value=0)
    lon, lat = fix.longitude.to_numpy(float), fix.latitude.to_numpy(float)
    valid = ((fix["status.status"].to_numpy(float) >= 0) & (abs(lat) <= 90)
             & (abs(lon) <= 180) & ((lon != 0) | (lat != 0)) & (head > 0))
    dr, dh = np.diff(time), np.diff(head)
    split = index.split.to_numpy()
    i = np.flatnonzero(valid[1:] & valid[:-1] & (split[1:] == split[:-1]) & (dr > 0) & (dh > 0))
    j = i + 1
    x, y = UTM.transform(lon, lat)
    distance = np.hypot(x[j] - x[i], y[j] - y[i])
    if not np.isfinite(distance).all():
        raise ValueError("Invalid projected distance")
    az, _, length = GEOD.inv(lon[i], lat[i], lon[j], lat[j])
    east, north = length * np.sin(np.deg2rad(az)), length * np.cos(np.deg2rad(az))
    vr, vh = distance / (dr[i] / 1e9), distance / (dh[i] / 1e9)
    group = np.array(["keine", "R", "H", "beide"])[(vr >= 10).astype(int) + 2 * (vh >= 10)]
    s = _horizontal_scale(fix)
    status = fix["status.status"].to_numpy()
    return pd.DataFrame(dict(row=j, group=group, r_ms=dr[i] / 1e6, h_ms=dh[i] / 1e6,
                             d_m=distance, vr=vr, vh=vh, de_m=east, dn_m=north,
                             st0=status[i], st1=status[j], s0_m=s[i], s1_m=s[j]))


def associate(pairs, fix_index, channel_index, payload):
    """Match the full index first. Accept payload only at its verified index positions."""
    dest, lag = match_index(fix_index, channel_index)
    slots = np.full(len(channel_index), -1, dtype=np.int64)
    if not payload.index.is_unique or not pd.api.types.is_integer_dtype(payload.index):
        raise ValueError("Non-unique or non-integer payload index")
    supplied = payload.index.to_numpy()
    if (supplied < 0).any() or (supplied >= len(slots)).any() or not np.array_equal(
            timestamps(channel_index)[supplied], payload.bag_timestamp_ns.to_numpy()):
        raise ValueError("Payload does not match index")
    slots[supplied] = np.arange(len(payload))
    local = np.full(len(dest), -1, dtype=np.int64)
    found = dest >= 0
    local[found] = slots[dest[found]]
    j = pairs.row.to_numpy()
    start, stop = local[j - 1], local[j]
    ok = (start >= 0) & (stop > start)
    selected = pairs.loc[ok].copy()
    selected["lag_max_ms"] = np.maximum(abs(lag[j - 1]), abs(lag[j]))[ok] / 1e6
    selected["first"] = start[ok]
    selected["last"] = stop[ok]
    return selected


def velocity_comparison(pairs, twist):
    """ANPP 20 in the surveyed driver publishes x=north, y=east. Average vectors first."""
    en = twist[["linear.y", "linear.x"]].to_numpy(float)
    if not np.isfinite(en).all():
        raise ValueError("Invalid Twist vector")
    start, end = en[pairs["first"]], en[pairs["last"]]
    mean = (start + end) / 2
    measured = pairs[["de_m", "dn_m"]].to_numpy() / (pairs.h_ms.to_numpy()[:, None] / 1000)
    return pairs.assign(ve_device=mean[:, 0], vn_device=mean[:, 1],
                        v_device=np.linalg.norm(mean, axis=1),
                        v_device0=np.linalg.norm(start, axis=1), v_device1=np.linalg.norm(end, axis=1),
                        error_EN=np.linalg.norm(measured - mean, axis=1))


def displacement(fix, fix_index, twist, twist_index, anchor, steps, *, alignment=None):
    """Integrate only complete contiguous intervals, preserving actual Twist time."""
    i, j = anchor - 1, anchor - 1 + steps
    if i < 0 or steps < 1 or j >= len(fix):
        return None
    part = fix.iloc[i:j + 1]
    sub_index = fix_index.iloc[i:j + 1]
    if sub_index.split.nunique() != 1:
        return None
    # A repeated header has no speed quotient. It does not interrupt an integral
    # on the other clock if all repeated position reports are identical.
    h = header_ns(part).to_numpy(np.int64, na_value=0)
    dh = np.diff(h)
    dr = np.diff(timestamps(sub_index))
    if (h <= 0).any() or (dh < 0).any() or (dr <= 0).any() or (dr >= 100_000_000).any():
        return None
    repeated = np.flatnonzero(dh == 0)
    if len(repeated):
        fields = part.drop(columns=["bag_timestamp", "bag_timestamp_ns"], errors="ignore")
        if not fields.iloc[repeated].reset_index(drop=True).equals(
                fields.iloc[repeated + 1].reset_index(drop=True)):
            return None
    if len(position_pairs(part, sub_index)) + len(repeated) != steps:
        return None
    # An entire run of identical reports must still have a valid position.
    if not (dh > 0).any():
        return None
    dest, lag = match_index(fix_index, twist_index) if alignment is None else alignment
    l, u = dest[i], dest[j]
    if l < 0 or u <= l or max(abs(lag[i]), abs(lag[j])) > 2_000_000:
        return None
    subset = twist.loc[l:u]
    if (len(subset) != u - l + 1 or twist_index.split.iloc[l:u + 1].nunique() != 1
            or not np.array_equal(subset.bag_timestamp_ns, timestamps(twist_index)[l:u + 1])):
        return None
    dt = np.diff(subset.bag_timestamp_ns.to_numpy(np.int64)) / 1e9
    if (dt <= 0).any() or (dt >= .1).any() or (dh >= 100_000_000).any():
        return None
    en = subset[["linear.y", "linear.x"]].to_numpy(float)
    if not np.isfinite(en).all():
        raise ValueError("Invalid Twist vector")
    integrated = ((en[1:] + en[:-1]) * dt[:, None]).sum(axis=0) / 2
    az, _, length = GEOD.inv(fix.longitude.iat[i], fix.latitude.iat[i],
                             fix.longitude.iat[j], fix.latitude.iat[j])
    net = length * np.array([np.sin(np.deg2rad(az)), np.cos(np.deg2rad(az))])
    return dict(anchor=anchor, nsteps=steps, repeated_headers=len(repeated), row0=i, row1=j, header_ms=(h[-1] - h[0]) / 1e6,
                twist_ms=dt.sum() * 1000, max_gap_ms=dt.max() * 1000,
                pos_E=net[0], pos_N=net[1], pos_net_m=length,
                twist_E=integrated[0], twist_N=integrated[1], twist_net_m=np.linalg.norm(integrated),
                residual_m=np.linalg.norm(net - integrated))
