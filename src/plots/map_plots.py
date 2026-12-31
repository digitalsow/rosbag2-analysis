"""Build route maps from validated GNSS fixes and optional odometry traces."""
from __future__ import annotations

import logging
from typing import Optional, Dict, Any, List, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.colors import qualitative as qual
from pyproj import CRS, Transformer
from src.core.pipeline_result import OperationError

from src.plots.route_traces import TraceSpec as TraceSpec, route_traces

logger = logging.getLogger(__name__)


# ----------------------------
# Time helpers
# ----------------------------

def _ensure_datetime_utc(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, utc=True, errors="coerce")


def _ros_stamp_to_datetime(df: pd.DataFrame, sec_col: str, nsec_col: str) -> pd.Series:
    sec = pd.to_numeric(df.get(sec_col), errors="coerce")
    nsec = pd.to_numeric(df.get(nsec_col), errors="coerce")
    ok = sec.notna() & nsec.notna()
    out = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns, UTC]")
    if ok.any():
        ns = (sec[ok].astype("int64") * 1_000_000_000) + nsec[ok].astype("int64")
        out.loc[ok] = pd.to_datetime(ns, utc=True)
    return out


def infer_time_series(df: pd.DataFrame) -> pd.Series:
    """
    Try common columns in this order:
      1) 'time' / 'timestamp'
      2) ROS stamp split: 'header.stamp.sec' + 'header.stamp.nanosec'
      3) stamp split: 'stamp.sec' + 'stamp.nanosec'
    Returns datetime64[ns, UTC] series (may contain NaT).
    """
    if 'bag_timestamp_ns' in df or 'bag_timestamp' in df:
        from src.core.recording_time import recording_timestamps
        return recording_timestamps(df)
    for name in ["time", "timestamp", "t"]:
        if name in df.columns:
            return _ensure_datetime_utc(df[name])

    if "header.stamp.sec" in df.columns and "header.stamp.nanosec" in df.columns:
        return _ros_stamp_to_datetime(df, "header.stamp.sec", "header.stamp.nanosec")

    if "stamp.sec" in df.columns and "stamp.nanosec" in df.columns:
        return _ros_stamp_to_datetime(df, "stamp.sec", "stamp.nanosec")

    # fallback: all NaT
    return pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns, UTC]")


def nearest_index_by_time(df: pd.DataFrame, t_series: pd.Series, t: pd.Timestamp) -> int:
    df2 = df.loc[t_series.notna()].copy()
    ts2 = t_series.loc[t_series.notna()]
    if df2.empty:
        raise ValueError("No valid timestamps to match.")
    i = int((ts2 - t).abs().to_numpy().argmin())
    return df2.index[i]


# ----------------------------
# Lat/Lon cleaning
# ----------------------------

def has_latlon(df: pd.DataFrame) -> bool:
    return isinstance(df, pd.DataFrame) and ("latitude" in df.columns) and ("longitude" in df.columns)


def clean_latlon_df(df: pd.DataFrame) -> pd.DataFrame:
    if not has_latlon(df):
        raise OperationError("no_data", "GNSS data needs latitude and longitude columns")
    rows_before = len(df)
    df = df.copy()
    for column in ("latitude", "longitude"):
        df[column] = pd.to_numeric(df[column], errors="coerce")
    mask = (
        df["latitude"].between(-90, 90)
        & df["longitude"].between(-180, 180)
        & df["latitude"].notna()
        & df["longitude"].notna()
    )
    # ROS NavSatStatus: -1 means no fix. If status was not supplied, coordinate
    # validity is all we can check. (0, 0) itself is a valid geographic location.
    status_column = next((name for name in ("status.status", "status") if name in df), None)
    if status_column is not None:
        mask &= pd.to_numeric(df[status_column], errors="coerce").ge(0)
    # Keep contiguous acquisition segments when invalid fixes are removed.
    # Downsampling must not draw an invented line across a GNSS outage.
    df['_route_segment'] = (~mask).cumsum().to_numpy()
    out = df.loc[mask].copy()
    dropped = rows_before - len(out)
    if dropped:
        logger.warning("Map data: rejected %d/%d rows with invalid coordinates or no GNSS fix", dropped, rows_before)
    return out


def downsample_df(df: pd.DataFrame, max_points: int) -> pd.DataFrame:
    if max_points is None or max_points <= 0 or len(df) <= max_points:
        return df
    # A fixed stride could exceed the limit and lose the route's last point.
    indices = np.linspace(0, len(df) - 1, num=max_points, dtype=int)
    return df.iloc[indices].copy()


def _trace_mode(df: pd.DataFrame, cfg: dict) -> str:
    lines = cfg.get("display_route_line", True)
    markers = cfg.get("display_gnss_markers", True)
    if not lines and not markers:
        raise OperationError("invalid_config", "Map requires route lines or GNSS markers")
    # A line through one location has no visible extent, even with many samples.
    if not markers and len(df[["latitude", "longitude"]].drop_duplicates()) <= 1:
        markers = True
    return "lines+markers" if lines and markers else "lines" if lines else "markers"


def _map_view(dfs: List[pd.DataFrame], cfg: dict) -> dict:
    """Fit all displayed tracks; allow an explicit zoom override in the subconfig.

    Use the smallest longitude arc so a crossing of the date line still fits.
    Mercator latitude fractions and a conservative viewport leave room for UI.
    """
    points = pd.concat([df for df in dfs if not df.empty], ignore_index=True)
    latitudes = np.clip(points.latitude.to_numpy(dtype=float), -85.051129, 85.051129)
    ys = np.log(np.tan(np.pi / 4 + np.radians(latitudes) / 2)) / (2 * np.pi)
    y_min, y_max = float(ys.min()), float(ys.max())
    center_lat = float(np.degrees(2 * np.arctan(np.exp((y_min + y_max) * np.pi)) - np.pi / 2))
    longitudes = np.sort(points.longitude.to_numpy(dtype=float) % 360)
    gaps = np.diff(np.append(longitudes, longitudes[0] + 360))
    gap_index = int(np.argmax(gaps))
    span = 360 - float(gaps[gap_index])
    start = longitudes[(gap_index + 1) % len(longitudes)]
    center_lon = float((start + span / 2 + 180) % 360 - 180)
    extent = max(span / 360, (y_max - y_min) * 800 / 450, 1e-9)
    zoom = min(15.0, max(0.0, float(np.log2(600 / (512 * extent)))))
    return dict(center=dict(lat=center_lat, lon=center_lon), zoom=float(cfg.get("zoom", zoom)))


def _map_trace(**kwargs):
    # Plotly >=5.24 offers MapLibre; Plotly 7 removed the old Mapbox API.
    # Keep older standalone installations usable while preferring the new API.
    trace = go.Scattermap if hasattr(go, "Scattermap") else go.Scattermapbox
    return trace(**kwargs)


def _map_layout(dfs, cfg, token):
    view = dict(style=_mapbox_raster(token) if _public_mapbox_token(token) else "open-street-map", bearing=0, pitch=0, **_map_view(dfs, cfg))
    if hasattr(go, "Scattermap"):
        return {"map": view}
    return {"mapbox": dict(accesstoken=token, **view)}


def _public_mapbox_token(token):
    return isinstance(token, str) and token.startswith('pk.')


def _mapbox_raster(token):
    from urllib.parse import quote
    return dict(version=8, sources={'mapbox-streets': dict(type='raster', tileSize=256,
        tiles=['https://api.mapbox.com/styles/v1/mapbox/streets-v12/tiles/256/{z}/{x}/{y}?access_token='+quote(token,safe='')],
        attribution='© Mapbox © OpenStreetMap contributors')},
        layers=[dict(id='mapbox-streets', type='raster', source='mapbox-streets')])


def _route_coordinates(frame):
    lat, lon = [], []
    previous = None
    for latitude, longitude, segment in zip(frame.latitude, frame.longitude,
            frame.get('_route_segment', pd.Series(0, index=frame.index))):
        if previous is not None and previous != segment:
            lat.append(None)
            lon.append(None)
        lat.append(latitude)
        lon.append(longitude)
        previous = segment
    return lat, lon


def _background_controls(figure, token=None):
    target = 'map' if hasattr(go, 'Scattermap') else 'mapbox'
    buttons=[dict(label='OpenStreetMap', method='relayout', args=[{target+'.style': 'open-street-map'}]),
             dict(label='Ohne Hintergrund', method='relayout', args=[{target+'.style': 'white-bg'}])]
    if _public_mapbox_token(token):
        buttons.insert(0,dict(label='Mapbox',method='relayout',args=[{target+'.style':_mapbox_raster(token)}]))
    figure.update_layout(margin=dict(l=4,r=4,t=44,b=4,autoexpand=False),
        updatemenus=[dict(type='buttons', direction='right', x=0, y=1.01,
            xanchor='left',yanchor='bottom',pad=dict(l=0,r=0,t=0,b=2),font=dict(size=12),buttons=buttons)])


# ----------------------------
# ENU projection helpers (RL-like datum)
# ----------------------------

def make_local_enu_transformers(lat0: float, lon0: float):
    """
    Local tangent plane using Azimuthal Equidistant projection centered at (lat0, lon0).
    Good enough for small areas (boat runs).
    """
    aeqd = CRS.from_proj4(f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m +no_defs")
    wgs84 = CRS.from_epsg(4326)
    to_enu = Transformer.from_crs(wgs84, aeqd, always_xy=True)   # lon,lat -> x,y
    to_ll  = Transformer.from_crs(aeqd, wgs84, always_xy=True)   # x,y -> lon,lat
    return to_enu, to_ll


def odom_xy_to_latlon_rl_style(
    odom_df: pd.DataFrame,
    gnss_fix_df: pd.DataFrame,
    *,
    x_col: str,
    y_col: str,
    max_points: int = 8000,
) -> pd.DataFrame:
    """
    Convert odom x/y (meters) into lat/lon for plotting without best-fit:
      - anchor time: first odom sample time
      - GNSS anchor: nearest GNSS fix time
      - anchor position: odom(0) mapped to GNSS(anchor) in ENU
      - NO rotation, NO fitting

    Assumes odom x/y follow REP-105 style ENU (x=East, y=North).
    """
    if odom_df is None or odom_df.empty or gnss_fix_df is None or gnss_fix_df.empty:
        return pd.DataFrame(columns=["latitude", "longitude"])

    if x_col not in odom_df.columns or y_col not in odom_df.columns:
        raise KeyError(f"Missing x/y columns '{x_col}', '{y_col}'. Available: {list(odom_df.columns)}")

    gnss = clean_latlon_df(gnss_fix_df)
    if gnss.empty:
        return pd.DataFrame(columns=["latitude", "longitude"])

    # timestamps
    t_odom = infer_time_series(odom_df)
    t_gnss = infer_time_series(gnss)

    # Drop rows without finite x/y
    x = pd.to_numeric(odom_df[x_col], errors="coerce")
    y = pd.to_numeric(odom_df[y_col], errors="coerce")
    ok = np.isfinite(x.to_numpy()) & np.isfinite(y.to_numpy())
    odom = odom_df.loc[ok].copy()
    t_odom_ok = t_odom.loc[ok]

    if odom.empty:
        return pd.DataFrame(columns=["latitude", "longitude"])

    # Downsample (performance only)
    if max_points and len(odom) > max_points:
        indices = np.linspace(0, len(odom) - 1, num=max_points, dtype=int)
        odom = odom.iloc[indices].copy()
        t_odom_ok = t_odom_ok.iloc[indices]

    # Anchor time: first odom timestamp if available, else fallback to first GNSS time
    if not t_odom_ok.notna().any() or not t_gnss.notna().any():
        raise OperationError('missing_time', 'Odometry map needs timestamps for both odometry and GNSS anchoring')
    # Position and time must belong to the same first retained odometry row.
    valid_time = t_odom_ok.notna()
    odom, t_odom_ok = odom.loc[valid_time], t_odom_ok.loc[valid_time]
    t_anchor = t_odom_ok.iloc[0]

    # GNSS anchor by nearest time
    if t_gnss.notna().any():
        gi = nearest_index_by_time(gnss, t_gnss, t_anchor)
    else:
        gi = int(gnss.index[0])

    lat0 = float(gnss.loc[gi, "latitude"])
    lon0 = float(gnss.loc[gi, "longitude"])
    _, to_ll = make_local_enu_transformers(lat0, lon0)

    # Origin shift only
    x0 = float(pd.to_numeric(odom[x_col].iloc[0], errors="coerce"))
    y0 = float(pd.to_numeric(odom[y_col].iloc[0], errors="coerce"))
    enu_x = pd.to_numeric(odom[x_col], errors="coerce").to_numpy(dtype=float) - x0
    enu_y = pd.to_numeric(odom[y_col], errors="coerce").to_numpy(dtype=float) - y0

    out_lon, out_lat = to_ll.transform(enu_x, enu_y)
    return pd.DataFrame({"latitude": out_lat, "longitude": out_lon})


# ----------------------------
# Plot structures
# ----------------------------

def bbox_from_latlon(dfs: List[pd.DataFrame]) -> Optional[Tuple[float, float, float, float]]:
    lat_min = lon_min = float("inf")
    lat_max = lon_max = float("-inf")
    any_points = False
    for df in dfs:
        if df is None or df.empty or not has_latlon(df):
            continue
        any_points = True
        lat_min = min(lat_min, float(df["latitude"].min()))
        lon_min = min(lon_min, float(df["longitude"].min()))
        lat_max = max(lat_max, float(df["latitude"].max()))
        lon_max = max(lon_max, float(df["longitude"].max()))
    return (lat_min, lon_min, lat_max, lon_max) if any_points else None

def plot_route_map(
    *,
    mapbox_token: str,
    gnss_fix_df: pd.DataFrame,
    plot_cfg: Optional[Dict[str, Any]] = None,
) -> go.Figure:
    """
    Plots the GNSS route on a Mapbox/OpenStreetMap background.

    Simple route-map variant:
    - only GNSS/NavSatFix latitude/longitude
    - no odometry sources
    - no xy→lat/lon conversion
    - no alignment/anchoring logic
    """
    plot_cfg = plot_cfg or {}

    gnss_fix = clean_latlon_df(gnss_fix_df)
    if gnss_fix.empty:
        raise OperationError("no_data", "No valid GNSS fixes; map was not opened")

    max_points = int(plot_cfg.get("gnss_max_points", 8000))
    gnss_plot = downsample_df(gnss_fix, max_points)

    fig = go.Figure()

    fig.add_trace(_map_trace(
        lat=_route_coordinates(gnss_plot)[0],
        lon=_route_coordinates(gnss_plot)[1],
        connectgaps=False,
        mode=_trace_mode(gnss_plot, plot_cfg),
        marker=dict(size=int(plot_cfg.get("gnss_marker_size", 5))),
        name="GNSS fix (NavSatFix)",
    ))

    fig.update_layout(
        autosize=True,
        hovermode="closest",
        **_map_layout([gnss_fix], plot_cfg, mapbox_token),
        # margin=dict(l=10, r=10, t=10, b=10),
        legend=dict(orientation="h"),
    )

    fig.update_layout(meta=dict(input_samples=len(gnss_fix_df), valid_samples=len(gnss_fix),
                                displayed_samples=len(gnss_plot), dropped_samples=len(gnss_fix_df) - len(gnss_fix)))
    logger.info("Route map: %d valid GNSS samples, %d displayed", len(gnss_fix), len(gnss_plot))
    _background_controls(fig, mapbox_token)
    fig.show()
    return fig


def plot_route_map_all_odom(
    *,
    mapbox_token: str,
    # Base GNSS fix (lat/lon)
    gnss_fix_df: pd.DataFrame,
    # Optional: already lat/lon topics
    gps_filtered_heck_df: Optional[pd.DataFrame] = None,
    # Odom topics (x/y in meters)
    kiss_odom_df: Optional[pd.DataFrame] = None,
    odom_local_df: Optional[pd.DataFrame] = None,
    odom_global_df: Optional[pd.DataFrame] = None,
    odom_gps_heck_df: Optional[pd.DataFrame] = None,
    # Column mapping (override if your parsed DF uses other names)
    cols: Optional[Dict[str, Dict[str, str]]] = None,
    plot_cfg: Optional[Dict[str, Any]] = None,
) -> go.Figure:
    """Overlay odometry using time-anchored origins and optional per-source x/y columns."""
    plot_cfg = plot_cfg or {}
    gnss_fix = clean_latlon_df(gnss_fix_df)
    if gnss_fix.empty:
        raise OperationError("no_data", "No valid GNSS fixes; map was not opened")

    odometry = {
        "kiss": kiss_odom_df,
        "odom_local": odom_local_df,
        "odom_gps_heck": odom_gps_heck_df,
        "odom_global": odom_global_df,
    }
    traces = route_traces(
        gnss_fix, gps_filtered_heck_df, odometry, cols or {}, plot_cfg,
        clean=clean_latlon_df, downsample=downsample_df, project=odom_xy_to_latlon_rl_style,
    )

    fig = go.Figure()
    palette = qual.Plotly
    color_idx = 0

    for trace in traces:
        df = trace.df
        if df is None or df.empty:
            continue
        color = palette[color_idx % len(palette)]
        color_idx += 1
        mode = _trace_mode(df, plot_cfg)

        latitude, longitude = _route_coordinates(df)
        fig.add_trace(_map_trace(
            lat=latitude,
            lon=longitude,
            connectgaps=False,
            mode=mode,
            name=trace.name,
            line=dict(color=color) if "lines" in mode else None,
            marker=dict(size=int(plot_cfg.get("gnss_marker_size", plot_cfg.get("marker_size", 5))), color=color) if "markers" in mode else None,
        ))

    # Layout
    fig.update_layout(
        autosize=True,
        hovermode="closest",
        **_map_layout([trace.df for trace in traces], plot_cfg, mapbox_token),
        margin=dict(l=10, r=10, t=10, b=10),
        legend=dict(orientation="h"),
    )
    fig.update_layout(meta=dict(input_samples=len(gnss_fix_df), valid_samples=len(gnss_fix),
                                displayed_samples=len(traces[0].df), dropped_samples=len(gnss_fix_df) - len(gnss_fix)))
    logger.info("Route map with odometry: %d valid GNSS samples, %d traces", len(gnss_fix), len(fig.data))
    _background_controls(fig, mapbox_token)
    fig.show()
    return fig
